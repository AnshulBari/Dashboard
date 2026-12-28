"""Import completed Cricsheet scorecards into the serving catalog."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import time
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from psycopg2 import DataError as PostgresDataError, IntegrityError as PostgresIntegrityError

from backend.utils.validation import FULL_MEMBER_TEAMS
from data_pipeline.ingestion.scorecard_totals import (
    initialize_career_totals,
    match_players,
    refresh_career_totals,
)
from data_pipeline.ingestion.import_tracking import record_review, resolve_review, review_due
from data_pipeline.ingestion.scorecard_scope import identity_holds as _identity_holds
from data_pipeline.pipeline.competition_names import canonical_competition_name
from data_pipeline.pipeline.player_identity import canonical_player_name
from data_pipeline.pipeline.reader import normalize_result_type
from data_pipeline.pipeline.scorecards import (
    compute_innings_totals,
    compute_scorecard_from_json,
)


IPL = "Indian Premier League"
IPL_TEAM_ALIASES = {
    "Kings XI Punjab": "Punjab Kings",
    "Royal Challengers Bengaluru": "Royal Challengers Bangalore",
    "Delhi Daredevils": "Delhi Capitals",
    "Rising Pune Supergiant": "Rising Pune Supergiants",
}


class ReviewRequired(ValueError):
    """The source cannot be linked or published with confidence."""


def _one(db, sql, params, label):
    rows = db.execute(sql, params).fetchmany(2)
    if len(rows) > 1:
        raise ReviewRequired(f"ambiguous {label}")
    return rows[0][0] if rows else None


def _insert(db, table, **values):
    values = {"id": str(uuid4()), **values}
    columns = ", ".join(values)
    placeholders = ", ".join(f":{column}" for column in values)
    db.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", values)
    return values["id"]


def _update(db, table, row_id, values):
    assignments = ", ".join(f"{column} = :{column}" for column in values)
    db.execute(f"UPDATE {table} SET {assignments} WHERE id = :id", {**values, "id": row_id})


def _player_id(db, name, registry, team_id=None, identity_holds=None):
    identity_holds = _identity_holds(db) if identity_holds is None else identity_holds
    source_id = registry.get(name)
    if not source_id:
        raise ReviewRequired(f"missing Cricsheet player ID for {name}")

    player_id = _one(
        db, "SELECT player_id FROM scorecard_player_ids WHERE source_id = ?",
        (source_id,), name,
    )
    if player_id:
        if str(player_id) in identity_holds:
            raise ReviewRequired(f"{name} resolves to an identity under review")
        return player_id

    player_id = _one(
        db, "SELECT DISTINCT player_id FROM player_name_mappings "
        "WHERE source = 'cricsheet' AND (source_id = ? OR (source_id IS NULL AND name_variant = ?))",
        (source_id, name), name,
    )
    canonical = canonical_player_name(name)
    if player_id is None:
        player_id = _one(
            db, "SELECT id FROM players WHERE canonical_name = ?", (canonical,), canonical,
        )
        if canonical != name:
            source_profile = _one(
                db, "SELECT id FROM players WHERE canonical_name = ?", (name,), name,
            )
            if player_id and source_profile:
                # The curated alias can supersede a placeholder. A second career
                # history needs explicit reconciliation before either is updated.
                populated = db.execute(
                    "SELECT 1 FROM player_batting_stats WHERE player_id = ? AND period = 'career' AND matches > 0 "
                    "UNION ALL SELECT 1 FROM player_bowling_stats WHERE player_id = ? "
                    "AND period = 'career' AND matches > 0 LIMIT 1",
                    (source_profile, source_profile),
                ).fetchone()
                if populated:
                    raise ReviewRequired(f"both {canonical} and {name} have catalog records with career stats")
            elif source_profile:
                player_id = source_profile
    if player_id is None:
        player_id = _insert(db, "players", canonical_name=canonical, team_id=team_id)
    if str(player_id) in identity_holds:
        raise ReviewRequired(f"{name} resolves to an identity under review")

    known_id = _one(
        db, "SELECT source_id FROM scorecard_player_ids WHERE player_id = ? "
        "UNION SELECT source_id FROM player_name_mappings "
        "WHERE player_id = ? AND source = 'cricsheet' AND source_id IS NOT NULL",
        (player_id, player_id), name,
    )
    if known_id and known_id != source_id:
        raise ReviewRequired(f"{name} conflicts with an established player ID")
    db.execute("INSERT INTO scorecard_player_ids VALUES (?, ?)", (source_id, player_id))
    return player_id


def _scope(info):
    teams = info["teams"]
    if len(teams) != 2 or len(set(teams)) != 2:
        raise ReviewRequired("expected two distinct teams")
    event = info.get("event", {}).get("name") or info.get("competition")
    event = canonical_competition_name(event)
    if info.get("gender") != "male":
        return None, event
    match_type = info.get("match_type")
    if info.get("team_type") == "international" and set(teams).intersection(FULL_MEMBER_TEAMS):
        return {"T20": "T20I", "T20I": "T20I", "ODI": "ODI", "Test": "Test"}.get(match_type), event
    if event == IPL and info.get("team_type") == "club" and match_type == "T20":
        return "T20", event
    return None, event


def _competition(db, name, match_format, season):
    if not name:
        return None, None
    competition_id = _one(
        db, "SELECT id FROM competitions WHERE name = ? AND format = ?", (name, match_format), name,
    )
    if competition_id is None:
        competition_id = _insert(db, "competitions", name=name, format=match_format)
    season_id = _one(
        db, "SELECT id FROM seasons WHERE competition_id = ? AND name = ?",
        (competition_id, season), f"{name} {season}",
    )
    if season_id is None:
        season_id = _insert(db, "seasons", competition_id=competition_id, name=season)
    return competition_id, season_id


def _innings_extras(innings):
    extras = Counter()
    for over in innings.get("overs", []):
        for ball in over["deliveries"]:
            runs = ball["runs"]
            delivery_extras = ball.get("extras", {})
            if (
                any(value < 0 for value in (*runs.values(), *delivery_extras.values()))
                or runs["total"] != runs["batter"] + runs["extras"]
                or runs["extras"] != sum(delivery_extras.values())
                or not all(ball.get(key) for key in ("batter", "non_striker", "bowler"))
            ):
                raise ReviewRequired("invalid delivery totals or missing participants")
            extras.update(delivery_extras)
    extras["penalty"] += sum(innings.get("penalty_runs", {}).values())
    return extras


def _write_scorecard(db, match_id, innings, teams, players, totals, batting, bowling):
    db.execute("DELETE FROM match_batting_summary WHERE match_id = ?", (match_id,))
    db.execute("DELETE FROM match_bowling_summary WHERE match_id = ?", (match_id,))
    innings_ids = {}
    for idx, (source, total) in enumerate(zip(innings, totals)):
        number = idx + 1
        batting_team = source["team"]
        extras = _innings_extras(source)
        row = {
            **total,
            "total_runs": total["total_runs"],
            "batting_team_id": teams[batting_team],
            "bowling_team_id": next(team_id for name, team_id in teams.items() if name != batting_team),
            "total_extras": sum(extras.values()),
            **{f"extras_{kind}": extras[kind] for kind in ("wides", "noballs", "byes", "legbyes", "penalty")},
        }
        batting_runs = sum(item["runs"] for (index, _), item in batting.items() if index == idx)
        if batting_runs + row["total_extras"] != row["total_runs"]:
            raise ReviewRequired(f"batting runs and extras do not reconcile in innings {number}")
        dismissed = sum(not item["is_not_out"] for (index, _), item in batting.items() if index == idx)
        credited_wickets = sum(item["wickets"] for (index, _), item in bowling.items() if index == idx)
        bowler_runs = sum(item["runs"] for (index, _), item in bowling.items() if index == idx)
        if dismissed != row["total_wickets"] or not 0 <= credited_wickets <= dismissed <= 10:
            raise ReviewRequired(f"dismissals do not reconcile in innings {number}")
        if bowler_runs + extras["byes"] + extras["legbyes"] + extras["penalty"] != row["total_runs"]:
            raise ReviewRequired(f"bowling runs and extras do not reconcile in innings {number}")
        legal_balls = sum(item["balls"] for (index, _), item in bowling.items() if index == idx)
        row["run_rate"] = round(row["total_runs"] * 6 / legal_balls, 2) if legal_balls else None
        innings_id = _one(
            db, "SELECT id FROM innings WHERE match_id = ? AND innings_number = ?",
            (match_id, number), f"innings {number}",
        )
        if innings_id:
            _update(db, "innings", innings_id, row)
        else:
            innings_id = _insert(db, "innings", match_id=match_id, **row)
        innings_ids[idx] = innings_id, row["batting_team_id"], row["bowling_team_id"]
    db.execute("DELETE FROM innings WHERE match_id = ? AND innings_number > ?", (match_id, len(totals)))

    positions = Counter()
    for (idx, name), row in batting.items():
        innings_id, team_id, _ = innings_ids[idx]
        positions[idx] += 1
        _insert(
            db, "match_batting_summary", match_id=match_id, innings_id=innings_id,
            player_id=players[name], batting_team_id=team_id,
            runs=row["runs"], balls=row["balls"], fours=row["fours"], sixes=row["sixes"],
            strike_rate=round(100 * row["runs"] / row["balls"], 2) if row["balls"] else 0,
            is_not_out=row["is_not_out"], dismissal_type=row["dismissal_type"],
            bowler_id=players.get(row["dismissal_bowler"]), fielder_id=players.get(row["fielder"]),
            batting_position=positions[idx],
        )
    positions.clear()
    for (idx, name), row in bowling.items():
        innings_id, _, team_id = innings_ids[idx]
        positions[idx] += 1
        overs, balls = divmod(row["balls"], 6)
        _insert(
            db, "match_bowling_summary", match_id=match_id, innings_id=innings_id,
            player_id=players[name], bowling_team_id=team_id, overs=overs + balls / 10,
            balls_bowled=row["balls"], runs_conceded=row["runs"], wickets=row["wickets"],
            maidens=row["maidens"], wides=row["wides"], noballs=row["noballs"],
            economy=round(6 * row["runs"] / row["balls"], 2) if row["balls"] else 0,
            bowling_position=positions[idx],
        )


def import_match(db, external_id, raw):
    data = json.loads(raw)
    info = data["info"]
    match_format, event = _scope(info)
    if match_format is None:
        return "out_of_scope"

    revision = int(data["meta"]["revision"])
    if revision < 1:
        raise ReviewRequired("invalid source revision")
    fingerprint = sha256(raw).hexdigest()
    recorded = db.execute(
        "SELECT revision, fingerprint FROM scorecard_imports WHERE external_id = ?", (external_id,),
    ).fetchone()
    if recorded:
        if revision < recorded[0]:
            return "older_revision"
        if fingerprint == recorded[1]:
            return "unchanged"
        if revision == recorded[0]:
            raise ReviewRequired("different content for an already imported revision")

    match_id = _one(db, "SELECT id FROM matches WHERE external_id = ?", (external_id,), external_id)
    if match_id and not recorded:
        return "existing_catalog"
    previous_players = set()
    previous_match = None
    if match_id:
        previous_players = match_players(db, match_id)
        previous_match = db.execute(
            "SELECT format, team_a_id, team_b_id FROM matches WHERE id = ?", (match_id,),
        ).fetchone()

    outcome = info.get("outcome", {})
    innings = data.get("innings", [])
    if not outcome.get("winner") and outcome.get("result") not in {"tie", "draw", "no result", "abandoned"}:
        raise ReviewRequired("missing final outcome")
    if not innings and normalize_result_type(outcome) not in {"abandoned", "no_result"}:
        raise ReviewRequired("missing innings for a completed match")
    if info.get("balls_per_over") != 6:
        raise ReviewRequired("pilot requires six-ball overs")

    match_date = date.fromisoformat(info["dates"][0]).isoformat()
    if date.fromisoformat(info["dates"][-1]) > date.today():
        raise ReviewRequired("match dates extend into the future")
    team_ids = {}
    for name in info["teams"]:
        canonical = IPL_TEAM_ALIASES.get(name, name) if event == IPL else name
        team_id = _one(db, "SELECT id FROM teams WHERE canonical_name = ?", (canonical,), name)
        if not team_id:
            raise ReviewRequired(f"team is absent from the catalog: {name}")
        team_ids[name] = team_id
    if len(set(team_ids.values())) != 2:
        raise ReviewRequired("both teams resolve to the same catalog identity")
    if not match_id:
        duplicate = db.execute(
            "SELECT external_id FROM matches WHERE match_date = ? AND format = ? "
            "AND team_a_id IN (?, ?) AND team_b_id IN (?, ?) LIMIT 1",
            (match_date, match_format, *team_ids.values(), *team_ids.values()),
        ).fetchone()
        if duplicate:
            raise ReviewRequired(f"same-day fixture already exists ({duplicate[0]})")

    batting, bowling = compute_scorecard_from_json(data)
    totals = compute_innings_totals(data)
    registry = info.get("registry", {}).get("people", {})
    rosters = info.get("players", {})
    roster_teams = {name: team_ids[team] for team in rosters for name in rosters[team]}
    needed = dict.fromkeys(roster_teams)
    needed.update(dict.fromkeys(name for _, name in (*batting, *bowling)))
    awards = info.get("player_of_match", [])
    needed.update(dict.fromkeys(awards[:1]))
    identity_holds = _identity_holds(db)
    players = {
        name: _player_id(db, name, registry, roster_teams.get(name) if match_format != "T20" else None,
                         identity_holds=identity_holds)
        for name in needed
    }
    for rows in (batting, bowling):
        if len({(idx, players[name]) for idx, name in rows}) != len(rows):
            raise ReviewRequired("multiple players in an innings resolve to the same identity")
    for row in batting.values():
        fielder = row["fielder"]
        if fielder in registry and fielder not in players:
            players[fielder] = _player_id(db, fielder, registry, identity_holds=identity_holds)

    venue = info.get("venue")
    venue_id = None
    if venue:
        city = info.get("city")
        venue_id = _one(
            db, "SELECT id FROM venues WHERE name = ? AND (city = ? OR ? IS NULL)",
            (venue, city, city), venue,
        )
        if venue_id is None:
            venue_id = _one(db, "SELECT id FROM venues WHERE name = ?", (venue,), venue)
        if venue_id is None:
            venue_id = _insert(db, "venues", name=venue, city=city)
    competition_id, season_id = _competition(db, event, match_format, match_date[:4])
    toss = info.get("toss", {})
    by = outcome.get("by", {})
    win_type = next((key for key in ("innings", "runs", "wickets") if key in by), None)
    # The existing result API formats a single win margin.
    win_margin = by.get(win_type) if win_type else None
    team_a, team_b = team_ids.values()
    values = {
        "match_date": match_date,
        "format": match_format,
        "team_a_id": team_a,
        "team_b_id": team_b,
        "venue_id": venue_id,
        "competition_id": competition_id,
        "season_id": season_id,
        "toss_winner_id": team_ids[toss["winner"]] if toss.get("winner") else None,
        "toss_decision": toss.get("decision"),
        "winner_id": team_ids[outcome["winner"]] if outcome.get("winner") else None,
        "result_type": normalize_result_type(outcome),
        "win_type": win_type,
        "win_margin": win_margin,
        "player_of_match_id": players[awards[0]] if awards else None,
        "total_innings": len(innings),
        "total_deliveries": sum(len(over["deliveries"]) for item in innings for over in item.get("overs", [])),
        "is_live": False,
    }
    if match_id:
        _update(db, "matches", match_id, values)
    else:
        match_id = _insert(db, "matches", external_id=external_id, **values)
    _write_scorecard(db, match_id, innings, team_ids, players, totals, batting, bowling)
    db.execute("DELETE FROM scorecard_lineups WHERE match_id = ?", (match_id,))
    db.executemany(
        "INSERT INTO scorecard_lineups (match_id, player_id, team_id) VALUES (?, ?, ?)",
        ((match_id, players[name], team_id) for name, team_id in roster_teams.items()),
    )
    db.execute(
        "INSERT INTO scorecard_imports (external_id, revision, fingerprint) VALUES (?, ?, ?) "
        "ON CONFLICT (external_id) DO UPDATE SET revision = excluded.revision, "
        "fingerprint = excluded.fingerprint",
        (external_id, revision, fingerprint),
    )
    affected_players = match_players(db, match_id)
    affected_teams = set(team_ids.values())
    if previous_match and previous_match[0] != match_format:
        refresh_career_totals(db, previous_match[0], previous_players, set(previous_match[1:]))
    elif previous_match:
        affected_players.update(previous_players)
        affected_teams.update(previous_match[1:])
    refresh_career_totals(db, match_format, affected_players, affected_teams)
    return "corrected" if recorded else "added"


def _source_matches(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                member = Path(name)
                if member.suffix == ".json" and member.stem.isascii() and member.stem.isdigit():
                    yield member.stem, archive.read(name)
    elif path.suffix.lower() == ".json" and path.stem.isascii() and path.stem.isdigit():
        yield path.stem, path.read_bytes()
    else:
        raise ValueError(f"expected a Cricsheet ZIP or numeric match JSON filename: {path}")


def import_sources(
    db, sources, *, since=None, start_after=None, limit=None,
    eligible_only=False, track_reviews=False, max_seconds=None, refresh_analytics=False,
    refresh_scopes=(), until=None, defer_new_analytics=False,
):
    counts = Counter()
    attempted = 0
    last_id = start_after
    started = time.monotonic()
    found_files = False
    changed_matches = set()
    previous_scopes = set(refresh_scopes)

    def finalize():
        if changed_matches or previous_scopes:
            from data_pipeline.ingestion.scorecard_analytics import ANALYTICS_VERSION, refresh_derived_analytics
            refresh_derived_analytics(db, changed_matches, previous_scopes=previous_scopes)
            db.executemany(
                "UPDATE scorecard_imports SET analytics_version = ? "
                "WHERE external_id = (SELECT external_id FROM matches WHERE id = ?)",
                ((ANALYTICS_VERSION, match_id) for match_id in sorted(changed_matches)),
            )
            if refresh_scopes:
                counts['daily_analytics_refreshed'] = 1
    for source in sources:
        for external_id, raw in _source_matches(source):
            found_files = True
            if start_after and external_id <= start_after:
                continue
            # Bound scans as well as imports: annual archives contain many
            # out-of-scope domestic and associate-only fixtures.
            if max_seconds is not None and time.monotonic() - started >= max_seconds:
                finalize()
                return {**counts, "next_after": last_id or "0"}
            if since or until or eligible_only:
                try:
                    info = json.loads(raw)["info"]
                    if since and info["dates"][0] < since:
                        last_id = external_id
                        continue
                    if until and info["dates"][0] > until:
                        last_id = external_id
                        continue
                    if _scope(info)[0] is None:
                        last_id = external_id
                        continue
                except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                    pass  # Let the per-match savepoint quarantine malformed input.
            if (limit and attempted >= limit) or (
                max_seconds is not None and attempted and time.monotonic() - started >= max_seconds
            ):
                finalize()
                return {**counts, "next_after": last_id}
            attempted += 1
            last_id = external_id
            if track_reviews and not review_due(db, external_id, raw):
                counts["review_deferred"] += 1
                continue
            before = None
            if refresh_analytics:
                before = db.execute(
                    "SELECT id, format, venue_id, season_id FROM matches WHERE external_id = ?",
                    (external_id,),
                ).fetchone()
            db.execute("SAVEPOINT scorecard")
            try:
                status = import_match(db, external_id, raw)
            except (
                ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError,
                sqlite3.IntegrityError, sqlite3.DataError, PostgresIntegrityError, PostgresDataError,
            ) as exc:
                db.execute("ROLLBACK TO scorecard")
                status = "review"
                if track_reviews:
                    record_review(db, external_id, raw, exc)
                print(f"{external_id}: {exc}", file=sys.stderr)
            else:
                if track_reviews:
                    resolve_review(db, external_id)
            db.execute("RELEASE scorecard")
            if refresh_analytics and status in {"added", "corrected", "unchanged", "older_revision"}:
                current = db.execute(
                    "SELECT m.id, src.analytics_version FROM matches m JOIN scorecard_imports src "
                    "ON src.external_id = m.external_id WHERE m.external_id = ?", (external_id,),
                ).fetchone()
                from data_pipeline.ingestion.scorecard_analytics import ANALYTICS_VERSION
                needs_refresh = status == "corrected" or (
                    not defer_new_analytics and (status == "added" or (current and current[1] < ANALYTICS_VERSION))
                )
                if current and needs_refresh:
                    changed_matches.add(current[0])
                    if before:
                        previous_scopes.add(tuple(before[1:]))
                    if status in {"unchanged", "older_revision"}:
                        status = "analytics_refreshed"
            counts[status] += 1
    if not found_files:
        raise ValueError("no numbered Cricsheet match files found")
    finalize()
    return counts


def run(database, sources, *, apply=False):
    db = sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=rw", uri=True)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS scorecard_imports ("
            "external_id TEXT PRIMARY KEY REFERENCES matches(external_id), "
            "revision INTEGER NOT NULL, fingerprint TEXT NOT NULL, "
            "analytics_version INTEGER NOT NULL DEFAULT 0)"
        )
        if 'analytics_version' not in {row[1] for row in db.execute('PRAGMA table_info(scorecard_imports)')}:
            db.execute('ALTER TABLE scorecard_imports ADD COLUMN analytics_version INTEGER NOT NULL DEFAULT 0')
        db.execute(
            "CREATE TABLE IF NOT EXISTS scorecard_player_ids ("
            "source_id TEXT PRIMARY KEY, player_id TEXT NOT NULL UNIQUE REFERENCES players(id))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS scorecard_lineups ("
            "match_id TEXT NOT NULL REFERENCES matches(id), "
            "player_id TEXT NOT NULL REFERENCES players(id), team_id TEXT NOT NULL REFERENCES teams(id), "
            "PRIMARY KEY (match_id, player_id))"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS scorecard_lineups_player_idx "
            "ON scorecard_lineups(player_id, match_id)"
        )
        initialize_career_totals(db)
        counts = import_sources(db, sources, refresh_analytics=True)
        if apply:
            db.commit()
    finally:
        db.close()
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="Existing local SQLite catalog")
    parser.add_argument("--apply", action="store_true", help="Commit changes to the local database")
    parser.add_argument("sources", type=Path, nargs="+", help="Cricsheet ZIPs or individual match JSON files")
    args = parser.parse_args()
    try:
        counts = run(args.database, args.sources, apply=args.apply)
    except (OSError, ValueError, sqlite3.Error, BadZipFile) as exc:
        parser.exit(1, f"Import failed: {exc}\n")
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", **counts}, sort_keys=True))
    return 2 if counts["review"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
