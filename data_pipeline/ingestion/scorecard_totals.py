"""Refresh career totals for the entities affected by a scorecard import."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from uuid import uuid4

from data_pipeline.ingestion.scorecard_scope import identity_holds, official_match_clause


def _rate(numerator, denominator, multiplier=1):
    return round(numerator * multiplier / denominator, 2) if denominator else None


def _overs(balls):
    overs, remainder = divmod(balls, 6)
    return overs + remainder / 10


def _save(db, table, entity_column, entity_id, match_format, values):
    values = {**values, "calculated_at": datetime.now(timezone.utc).isoformat()}
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    updates = ", ".join(f"{name} = excluded.{name}" for name in values)
    db.execute(
        f"INSERT INTO {table} (id, {entity_column}, format, period, {columns}) "
        f"VALUES (:id, :entity_id, :format, 'career', {placeholders}) "
        f"ON CONFLICT ({entity_column}, format, period) DO UPDATE SET {updates}",
        {**values, "id": str(uuid4()), "entity_id": entity_id, "format": match_format},
    )


def _baseline(db, table, player_id, match_format, fields):
    key = (table, player_id, match_format)
    row = db.execute(
        "SELECT totals FROM scorecard_career_baselines "
        "WHERE stat_table = ? AND player_id = ? AND format = ?", key,
    ).fetchone()
    if row:
        return json.loads(row[0])

    row = db.execute(
        f"SELECT {', '.join(fields)} FROM {table} "
        "WHERE player_id = ? AND format = ? AND period = 'career'",
        (player_id, match_format),
    ).fetchone()
    totals = dict(zip(fields, row)) if row else dict.fromkeys(fields)
    db.execute("INSERT INTO scorecard_career_baselines VALUES (?, ?, ?, ?)", (*key, json.dumps(totals)))
    return totals


def match_players(db, match_id):
    return {row[0] for row in db.execute(
        "SELECT player_id FROM scorecard_lineups WHERE match_id = ? "
        "UNION SELECT player_id FROM match_batting_summary WHERE match_id = ? "
        "UNION SELECT player_id FROM match_bowling_summary WHERE match_id = ?",
        (match_id, match_id, match_id),
    )}


def _player_innings(db, table, player_id, match_format, fields):
    # Limited-overs innings after the regulation pair are tie-breakers.
    return db.execute(
        f"SELECT s.match_id, {fields} FROM {table} s "
        "JOIN innings i ON i.id = s.innings_id JOIN matches m ON m.id = s.match_id "
        "JOIN scorecard_imports src ON m.external_id = src.external_id "
        "WHERE s.player_id = ? AND m.format = ? AND (m.format = 'Test' OR i.innings_number <= 2)"
        + official_match_clause(db),
        (player_id, match_format),
    ).fetchall()


def _refresh_batting(db, player_id, match_format):
    rows = _player_innings(
        db, "match_batting_summary", player_id, match_format,
        "s.runs, s.balls, s.fours, s.sixes, s.is_not_out",
    )
    # Named players who did not bat still count in matches that had play.
    appearances = {row[0] for row in rows}
    appearances.update(row[0] for row in db.execute(
        "SELECT m.id FROM scorecard_lineups l JOIN matches m ON m.id = l.match_id "
        "JOIN scorecard_imports src ON m.external_id = src.external_id "
        "WHERE l.player_id = ? AND m.format = ? AND m.total_deliveries > 0" + official_match_clause(db),
        (player_id, match_format),
    ))
    additions = {
        "matches": len(appearances),
        "innings": len(rows),
        "runs": sum(row[1] for row in rows),
        "balls_faced": sum(row[2] for row in rows),
        "fours": sum(row[3] for row in rows),
        "sixes": sum(row[4] for row in rows),
        "not_outs": sum(row[5] for row in rows),
        "fifties": sum(50 <= row[1] < 100 for row in rows),
        "hundreds": sum(row[1] >= 100 for row in rows),
    }
    table = "player_batting_stats"
    base = _baseline(db, table, player_id, match_format, (*additions, "highest_score"))
    totals = {name: (base[name] or 0) + amount for name, amount in additions.items()}
    if not totals["matches"]:
        db.execute(
            "DELETE FROM player_batting_stats WHERE player_id = ? AND format = ? AND period = 'career'",
            (player_id, match_format),
        )
        return
    scores = [row[1] for row in rows]
    if base["highest_score"] is not None:
        scores.append(base["highest_score"])
    totals.update(
        highest_score=max(scores, default=None),
        batting_average=_rate(totals["runs"], max(totals["innings"] - totals["not_outs"], 0)),
        strike_rate=_rate(totals["runs"], totals["balls_faced"], 100),
        boundary_pct=_rate(totals["fours"] + totals["sixes"], totals["balls_faced"], 100),
    )
    _save(db, table, "player_id", player_id, match_format, totals)


def _refresh_bowling(db, player_id, match_format):
    rows = _player_innings(
        db, "match_bowling_summary", player_id, match_format,
        "s.balls_bowled, s.runs_conceded, s.wickets, s.maidens",
    )
    additions = {
        "matches": len({row[0] for row in rows}),
        "innings": len(rows),
        "balls_bowled": sum(row[1] for row in rows),
        "runs_conceded": sum(row[2] for row in rows),
        "wickets": sum(row[3] for row in rows),
        "maidens": sum(row[4] for row in rows),
        "four_wickets": sum(row[3] == 4 for row in rows),
        "five_wickets": sum(row[3] >= 5 for row in rows),
    }
    table = "player_bowling_stats"
    base = _baseline(db, table, player_id, match_format, (*additions, "best_bowling"))
    totals = {name: (base[name] or 0) + amount for name, amount in additions.items()}
    if not totals["matches"]:
        db.execute(
            "DELETE FROM player_bowling_stats WHERE player_id = ? AND format = ? AND period = 'career'",
            (player_id, match_format),
        )
        return
    figures = [(row[3], row[2]) for row in rows]
    if base["best_bowling"]:
        figures.append(tuple(map(int, base["best_bowling"].split("/"))))
    best = min(figures, key=lambda figure: (-figure[0], figure[1]), default=None)
    totals.update(
        overs=_overs(totals["balls_bowled"]),
        bowling_average=_rate(totals["runs_conceded"], totals["wickets"]),
        strike_rate=_rate(totals["balls_bowled"], totals["wickets"]),
        economy=_rate(totals["runs_conceded"], totals["balls_bowled"], 6),
        best_bowling=f"{best[0]}/{best[1]}" if best else None,
    )
    _save(db, table, "player_id", player_id, match_format, totals)


def _refresh_team(db, team_id, match_format):
    eligible = """
        FROM matches m
        WHERE m.format = :format AND (m.team_a_id = :team OR m.team_b_id = :team)
          AND COALESCE(m.is_live, false) = false AND m.match_date <= CURRENT_DATE
          AND m.result_type IN ('win', 'tie', 'draw', 'no_result', 'abandoned')
    """ + official_match_clause(db)
    params = {"team": team_id, "format": match_format}
    matches, wins, losses, ties, no_results = db.execute(
        f"""
        SELECT COUNT(*),
               COUNT(CASE WHEN winner_id = :team AND result_type = 'win' THEN 1 END),
               COUNT(CASE WHEN winner_id <> :team AND result_type = 'win' THEN 1 END),
               COUNT(CASE WHEN result_type = 'tie' THEN 1 END),
               COUNT(CASE WHEN result_type IN ('draw', 'no_result', 'abandoned') THEN 1 END)
        {eligible}
        """,
        params,
    ).fetchone()
    if not matches:
        db.execute(
            "DELETE FROM team_performance WHERE team_id = ? AND format = ? AND period = 'career'",
            (team_id, match_format),
        )
        return
    first, second, total = db.execute(
        f"""
        WITH regulation AS (
            SELECT i.* FROM innings i JOIN (SELECT id {eligible}) m ON m.id = i.match_id
            WHERE :format = 'Test' OR i.innings_number <= 2
        ), batting_totals AS (
            SELECT SUM(total_runs) AS score FROM regulation
            WHERE batting_team_id = :team GROUP BY match_id
        )
        SELECT ROUND(AVG(CASE WHEN batting_team_id = :team AND innings_number = 1 THEN total_runs END), 2),
               ROUND(AVG(CASE WHEN batting_team_id = :team AND innings_number = 2 THEN total_runs END), 2),
               (SELECT ROUND(AVG(score), 2) FROM batting_totals)
        FROM regulation
        """,
        params,
    ).fetchone()
    _save(db, "team_performance", "team_id", team_id, match_format, {
        "matches": matches, "wins": wins, "losses": losses, "ties": ties,
        "no_results": no_results, "win_rate": _rate(wins, matches, 100),
        "avg_first_innings_score": first, "avg_second_innings_score": second,
        "avg_total_score": total,
    })


def refresh_career_totals(db, match_format, players, teams):
    held = identity_holds(db)
    for player_id in players:
        if str(player_id) in held:
            continue
        _refresh_batting(db, player_id, match_format)
        _refresh_bowling(db, player_id, match_format)
    for team_id in teams:
        _refresh_team(db, team_id, match_format)


def initialize_career_totals(db):
    """Bring scorecard-only imports from the first pilot into career totals."""
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scorecard_career_baselines'"
    ).fetchone()
    if exists:
        return

    db.execute(
        "CREATE TABLE scorecard_career_baselines ("
        "stat_table TEXT NOT NULL, player_id TEXT NOT NULL REFERENCES players(id), "
        "format TEXT NOT NULL, totals TEXT NOT NULL, PRIMARY KEY (stat_table, player_id, format))"
    )
    affected = {}
    for match_id, match_format, team_a, team_b in db.execute(
        "SELECT m.id, m.format, m.team_a_id, m.team_b_id "
        "FROM scorecard_imports src JOIN matches m ON m.external_id = src.external_id"
    ):
        players, teams = affected.setdefault(match_format, (set(), set()))
        players.update(match_players(db, match_id))
        teams.update((team_a, team_b))
    for match_format, (players, teams) in affected.items():
        refresh_career_totals(db, match_format, players, teams)
