"""Bounded, read-only coverage for the rolling player leaderboard.

The retained source index is a denominator for published source fixtures, not an
independent list of every official match. Public requests never open archives,
read deliveries, fetch providers, or run the historical coverage audit.
"""
from __future__ import annotations

import copy
import math
import time
from collections import defaultdict
from datetime import date
from threading import Lock, RLock
from weakref import WeakKeyDictionary, WeakValueDictionary

from sqlalchemy import inspect, text

from backend.services.catalog_revision import REQUEST_CATALOG_REVISION
from backend.services.career_records import metadata_available
from backend.services.player_statistics import window_bounds
from backend.utils.validation import FULL_MEMBER_TEAMS, format_scope_clause

CACHE_SECONDS = 60
_CACHE = {}
_SCHEMA = WeakKeyDictionary()
_LOCK = RLock()
_BUILD_LOCKS = WeakValueDictionary()
_GENERATION = 0
_COUNTS = ("source_indexed_matches", "complete_matches", "complete_scorecard_matches",
           "no_play_matches", "missing_matches", "incomplete_scorecards", "pending_matches",
           "review_matches", "unavailable_matches", "held_identity_matches", "classified_matches")
_CAVEAT = ("The source index may lag played matches. Coverage is checked against indexed source "
           "fixtures; it is not independent verification of every official match.")


def clear_recent_coverage_cache() -> None:
    """Prevent an in-flight older import snapshot from repopulating the cache."""
    global _GENERATION
    with _LOCK:
        _CACHE.clear()
        _SCHEMA.clear()
        _GENERATION += 1


def _manifest_columns(db) -> set[str]:
    bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
    with _LOCK:
        saved = _SCHEMA.get(bind)
        if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
            return saved[1]
    connection = db.connection() if hasattr(db, "get_bind") else db
    if bind.dialect.name == "postgresql":
        columns = set(connection.execute(text("""SELECT column_name FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name='scorecard_source_manifest'""")).scalars())
    else:
        inspector = inspect(connection)
        columns = ({column["name"] for column in inspector.get_columns("scorecard_source_manifest")}
                   if inspector.has_table("scorecard_source_manifest") else set())
    with _LOCK:
        _SCHEMA[bind] = (time.monotonic(), columns)
    return columns


def _manifest_available(db) -> bool:
    return bool(_manifest_columns(db))


def recent_source_revision(db) -> str | None:
    """Cheap source-index revision for the catalog status/cache token."""
    if "updated_at" not in _manifest_columns(db):
        return None
    updated_at = db.execute(text("SELECT MAX(updated_at) FROM scorecard_source_manifest")).scalar()
    return str(updated_at) if updated_at is not None else None


def _empty(scope: str, today: date) -> dict:
    return {"window": window_bounds(today), "format": scope, "scope": "source_indexed",
            "status": "unavailable", "globally_verified": False,
            **dict.fromkeys(_COUNTS, 0), "checked_at": None, "latest_source_match_date": None,
            "sources": [], "formats": [],
            "message": "Coverage unavailable: the recent source index has not been recorded.",
            "caveat": _CAVEAT}


def _rows(db, scope: str, full_members_only: bool, today: date) -> list[dict]:
    _, predicate, params = format_scope_clause("src.format", scope)
    params.update(cutoff=window_bounds(today)["start"], today=today.isoformat())
    member_filter = ""
    if full_members_only:
        placeholders = ",".join(f":member_{index}" for index in range(len(FULL_MEMBER_TEAMS)))
        params.update({f"member_{index}": team for index, team in enumerate(FULL_MEMBER_TEAMS)})
        # Eligibility follows a Full Member's appearances, including associate
        # opponents. Requiring both teams would hide those published fixtures.
        member_filter = f" AND (src.team_a IN ({placeholders}) OR src.team_b IN ({placeholders}))"
    classified = metadata_available(db, "match_classification", "match_id")
    held = metadata_available(db, "review")
    linked = metadata_available(db, "identity_links", "alias_player_id")
    classified_select = "CASE WHEN mc.match_id IS NULL THEN 0 ELSE 1 END" if classified else "0"
    classified_join = "LEFT JOIN match_classification_reviews mc ON mc.match_id=m.id" if classified else ""
    held_predicate = "EXISTS (SELECT 1 FROM player_identity_reviews h WHERE h.player_id=s.player_id)" if held else "1=0"
    if held and linked:
        held_predicate += (" OR EXISTS (SELECT 1 FROM player_identity_links l "
                           "JOIN player_identity_reviews h ON h.player_id=l.canonical_player_id "
                           "WHERE l.alias_player_id=s.player_id)")
    bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
    # PostgreSQL can otherwise inline these aggregates under nested-loop joins
    # and repeat every identity check for each returned innings.
    materialized = "MATERIALIZED " if bind.dialect.name == "postgresql" else ""
    # Every summary aggregation starts from bounded selected matches. This is a
    # handful of set-based reads regardless of player/page size or catalog age.
    statement = text(f"""WITH indexed AS (
        SELECT src.*, ROW_NUMBER() OVER (PARTITION BY src.external_id
          ORDER BY src.checked_at DESC,src.source) AS source_position
        FROM scorecard_source_manifest src
        WHERE {predicate} AND src.match_date>=:cutoff AND src.match_date<=:today {member_filter}
      ), selected AS (
        SELECT src.source,src.external_id,src.match_date,src.format,src.status AS source_status,
          src.team_a AS expected_team_a,src.team_b AS expected_team_b,
          src.expected_innings,src.source_url,src.checked_at,m.id AS match_id,
          m.match_date AS catalog_date,m.format AS catalog_format,m.total_innings,m.is_live,m.result_type,
          m.team_a_id AS catalog_team_a_id,m.team_b_id AS catalog_team_b_id,
          ta.canonical_name AS catalog_team_a,tb.canonical_name AS catalog_team_b,
          {classified_select} AS classified
        FROM indexed src LEFT JOIN matches m ON m.external_id=src.external_id
        LEFT JOIN teams ta ON ta.id=m.team_a_id LEFT JOIN teams tb ON tb.id=m.team_b_id
        {classified_join} WHERE src.source_position=1
      ), bat AS {materialized}(
        SELECT s.innings_id,COUNT(*) AS bat_count,SUM(s.runs) AS bat_runs,SUM(s.balls) AS bat_balls,
          SUM(CASE WHEN s.is_not_out THEN 0 ELSE 1 END) AS bat_outs,
          SUM(CASE WHEN s.runs IS NULL OR s.runs<0 OR s.balls IS NULL OR s.balls<0
            OR s.is_not_out IS NULL OR s.batting_team_id<>i.batting_team_id THEN 1 ELSE 0 END) AS bat_invalid,
          MAX(CASE WHEN {held_predicate} THEN 1 ELSE 0 END) AS bat_held
        FROM selected x JOIN match_batting_summary s ON s.match_id=x.match_id
        JOIN innings i ON i.id=s.innings_id AND i.match_id=s.match_id
        WHERE i.innings_number<=CASE WHEN x.format='Test' THEN 4 ELSE 2 END
        GROUP BY s.innings_id
      ), bowl AS {materialized}(
        SELECT s.innings_id,COUNT(*) AS bowl_count,SUM(s.runs_conceded) AS bowl_runs,
          SUM(s.balls_bowled) AS bowl_balls,SUM(s.wickets) AS bowl_wickets,
          SUM(CASE WHEN s.runs_conceded IS NULL OR s.runs_conceded<0
            OR s.balls_bowled IS NULL OR s.balls_bowled<0 OR s.wickets IS NULL OR s.wickets<0
            OR s.bowling_team_id<>i.bowling_team_id THEN 1 ELSE 0 END) AS bowl_invalid,
          MAX(CASE WHEN {held_predicate} THEN 1 ELSE 0 END) AS bowl_held
        FROM selected x JOIN match_bowling_summary s ON s.match_id=x.match_id
        JOIN innings i ON i.id=s.innings_id AND i.match_id=s.match_id
        WHERE i.innings_number<=CASE WHEN x.format='Test' THEN 4 ELSE 2 END
        GROUP BY s.innings_id
      ) SELECT x.*,i.id AS innings_id,i.innings_number,i.total_runs,i.total_wickets,i.total_overs,
        i.total_extras,i.extras_wides,i.extras_noballs,i.extras_byes,i.extras_legbyes,i.extras_penalty,
        i.batting_team_id,i.bowling_team_id,bat.bat_count,bat.bat_runs,bat.bat_balls,bat.bat_outs,
        bat.bat_invalid,bat.bat_held,bowl.bowl_count,bowl.bowl_runs,bowl.bowl_balls,
        bowl.bowl_wickets,bowl.bowl_invalid,bowl.bowl_held
      FROM selected x LEFT JOIN innings i ON i.match_id=x.match_id
        AND i.innings_number<=CASE WHEN x.format='Test' THEN 4 ELSE 2 END
      LEFT JOIN bat ON bat.innings_id=i.id LEFT JOIN bowl ON bowl.innings_id=i.id
      ORDER BY x.external_id,i.innings_number""")
    return [dict(row) for row in db.execute(statement, params).mappings().all()]


def _complete_innings(row: dict) -> bool:
    """Reconcile compact cards without inventing DNB or abandoned innings."""
    required = ("total_runs", "total_wickets", "total_overs", "total_extras", "extras_wides",
                "extras_noballs", "extras_byes", "extras_legbyes", "extras_penalty", "bat_count",
                "bat_runs", "bat_balls", "bat_outs", "bowl_count", "bowl_runs", "bowl_balls", "bowl_wickets")
    if any(row.get(field) is None or row[field] < 0 for field in required):
        return False
    if not _valid_teams(row):
        return False
    if row.get("bat_invalid") or row.get("bowl_invalid"):
        return False
    # Short chases need few participants; concussion replacements can make more
    # than eleven players appear in one innings. Compact cards do not retain a
    # trustworthy roster ceiling, so completeness follows their accounting.
    if row["bat_count"] < 1 or row["bowl_count"] < 1 or row["total_wickets"] > 10:
        return False
    overs = float(row["total_overs"])
    if not math.isfinite(overs):
        return False
    whole = int(overs)
    fraction = round((overs - whole) * 10)
    if fraction > 5 or abs(overs - (whole + fraction / 10)) > 0.001:
        return False
    legal_balls = whole * 6 + fraction
    extras = sum(row[field] for field in ("extras_wides", "extras_noballs", "extras_byes", "extras_legbyes", "extras_penalty"))
    return (row["total_extras"] == extras
            and row["bat_runs"] + extras == row["total_runs"]
            and row["bat_outs"] == row["total_wickets"]
            and row["bowl_runs"] == row["total_runs"] - row["extras_byes"] - row["extras_legbyes"] - row["extras_penalty"]
            and row["bowl_balls"] == legal_balls
            and legal_balls <= row["bat_balls"] <= legal_balls + row["extras_noballs"]
            and row["bowl_wickets"] <= row["total_wickets"])


def _empty_innings(row: dict) -> bool:
    """A recorded but unstarted abandoned innings does not need player cards."""
    fields = ("total_runs", "total_wickets", "total_overs", "total_extras", "extras_wides",
              "extras_noballs", "extras_byes", "extras_legbyes", "extras_penalty")
    return (_valid_teams(row) and all(row.get(field) == 0 for field in fields)
            and not row.get("bat_count") and not row.get("bowl_count"))


def _valid_teams(row: dict) -> bool:
    batting, bowling = row.get("batting_team_id"), row.get("bowling_team_id")
    return (bool(batting) and bool(bowling) and batting != bowling
            and {batting, bowling} == {row.get("catalog_team_a_id"), row.get("catalog_team_b_id")})


def _build(db, scope: str, full_members_only: bool, today: date) -> dict:
    result = _empty(scope, today)
    if not _manifest_available(db):
        return result
    matches = defaultdict(list)
    for row in _rows(db, scope, full_members_only, today):
        matches[str(row["external_id"])].append(row)
    if not matches:
        result["message"] = "Coverage unavailable: no source fixtures are indexed for this period and format."
        return result
    formats, sources = {}, {}
    for cards in matches.values():
        row = cards[0]
        fmt = formats.setdefault(row["format"], {"format": row["format"], **dict.fromkeys(_COUNTS, 0)})
        def count(field):
            result[field] += 1
            fmt[field] += 1
        if row["classified"]:
            count("classified_matches")
            continue
        count("source_indexed_matches")
        checked = str(row["checked_at"]) if row["checked_at"] else None
        source = sources.setdefault((row["source"], row["source_url"]), {
            "name": row["source"], "url": row["source_url"], "checked_at": checked})
        source["checked_at"] = min(source["checked_at"], checked) if source["checked_at"] and checked else None
        result["latest_source_match_date"] = max(result["latest_source_match_date"] or "", str(row["match_date"])[:10])
        if any(card.get("bat_held") or card.get("bowl_held") for card in cards):
            count("held_identity_matches")
        status = str(row["source_status"] or "available").lower()
        if status in {"pending", "review", "unavailable"}:
            count({"pending": "pending_matches", "review": "review_matches", "unavailable": "unavailable_matches"}[status])
            continue
        if status not in {"available", "source_available", "imported", "complete"}:
            count("unavailable_matches")
            continue
        if not row["match_id"]:
            count("missing_matches")
            continue
        innings = [card for card in cards if card.get("innings_id") is not None]
        maximum = 4 if row["format"] == "Test" else 2
        expected = row["expected_innings"] if row["expected_innings"] is not None else row["total_innings"]
        expected = min(int(expected), maximum) if expected is not None else None
        eligible = (not row["is_live"] and row["result_type"] in {"win", "tie", "draw", "no_result", "abandoned"}
                    and row["catalog_format"] == row["format"]
                    and str(row["catalog_date"])[:10] == str(row["match_date"])[:10]
                    and {row["catalog_team_a"], row["catalog_team_b"]} == {row["expected_team_a"], row["expected_team_b"]})
        unplayed_result = row["result_type"] in {"no_result", "abandoned"}
        no_play = not innings or all(_empty_innings(card) for card in innings)
        correct_count = (expected == 0 and no_play) or (expected is not None and len(innings) == expected)
        if eligible and correct_count and no_play and unplayed_result:
            count("no_play_matches")
            count("complete_matches")
        elif (eligible and expected is not None and expected > 0 and len(innings) == expected
              and {card["innings_number"] for card in innings} == set(range(1, expected + 1))
              and all(_complete_innings(card) or (unplayed_result and _empty_innings(card)) for card in innings)):
            count("complete_scorecard_matches")
            count("complete_matches")
        else:
            count("incomplete_scorecards")
    result["sources"] = sorted(sources.values(), key=lambda item: (item["name"], item["url"] or ""))
    checks = [item["checked_at"] for item in result["sources"]]
    result["checked_at"] = min(checks) if checks and all(checks) else None
    result["formats"] = [formats[fmt] for fmt in ("T20I", "ODI", "Test", "T20") if fmt in formats]
    deficits = [("missing_matches", "missing match", "missing matches"),
                ("incomplete_scorecards", "incomplete scorecard", "incomplete scorecards"),
                ("pending_matches", "pending match", "pending matches"),
                ("review_matches", "match awaiting review", "matches awaiting review"),
                ("unavailable_matches", "unavailable scorecard", "unavailable scorecards"),
                ("held_identity_matches", "match with a held player identity", "matches with held player identities")]
    warnings = []
    for key, singular, plural in deficits:
        value = result[key]
        if value:
            warnings.append(f"{value} {singular if value == 1 else plural}")
    if warnings:
        result["status"] = "partial"
        result["message"] = "Coverage incomplete: " + "; ".join(warnings) + "."
    elif result["source_indexed_matches"]:
        result["status"] = "complete_for_source"
        result["message"] = "All indexed source fixtures in this period have complete compact scorecards or no play."
    else:
        result["message"] = "Coverage unavailable: indexed fixtures in this selection are excluded from official statistics."
    return result


def recent_coverage_snapshot(db, scope: str = "International", full_members_only: bool = False,
                             *, today: date | None = None, use_cache: bool = True,
                             catalog_revision: str | None = None) -> dict:
    """Return one shared, short-lived snapshot for an exact leaderboard scope."""
    today = today or date.today()
    scope, _, _ = format_scope_clause("format", scope)
    if not use_cache:
        return _build(db, scope, full_members_only, today)
    bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
    revision = catalog_revision if catalog_revision is not None else REQUEST_CATALOG_REVISION.get()
    key = (bind, scope, bool(full_members_only), today.isoformat(), revision)
    with _LOCK:
        saved = _CACHE.get(key)
        if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
            return copy.deepcopy(saved[1])
        build_lock = _BUILD_LOCKS.setdefault(key, Lock())
    with build_lock:
        with _LOCK:
            saved = _CACHE.get(key)
            if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
                return copy.deepcopy(saved[1])
            generation = _GENERATION
        result = _build(db, scope, full_members_only, today)
        with _LOCK:
            if generation == _GENERATION:
                if len(_CACHE) > 24:
                    _CACHE.clear()
                _CACHE[key] = (time.monotonic(), result)
        return copy.deepcopy(result)
