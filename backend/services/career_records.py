"""Use sourced full careers without overwriting partial scorecard aggregates."""
from __future__ import annotations

import time
from threading import RLock
from weakref import WeakKeyDictionary

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

_TABLES = WeakKeyDictionary()
_LOCK = RLock()


def records_available(db) -> bool:
    bind = db.get_bind() if hasattr(db, "get_bind") else getattr(db, "engine", None)
    if not isinstance(bind, Engine):
        return False  # Small test/query adapters retain the legacy table contract.
    with _LOCK:
        saved = _TABLES.get(bind)
        if saved and time.monotonic() - saved[0] < 60:
            return saved[1]
    # Inspect on the caller's connection. Opening/closing an Engine connection
    # can roll back an active SQLite StaticPool transaction in local/test use.
    connection = db.connection() if hasattr(db, "get_bind") else db
    if bind.dialect.name == "postgresql":
        # SQLAlchemy's generic inspector resolves domains/enums and columns in
        # several round trips. One small metadata query keeps a cold function
        # from spending seconds discovering this fixed, additive schema.
        schema_rows = connection.execute(text("""SELECT table_name, column_name
            FROM information_schema.columns WHERE table_schema = current_schema()
            AND table_name IN ('player_career_records', 'player_batting_stats', 'player_bowling_stats', 'player_profile_records', 'player_identity_reviews')""")).all()
        exists = any(row.table_name == "player_career_records" for row in schema_rows)
        columns = {skill: {row.column_name for row in schema_rows if row.table_name == f"player_{skill}_stats"}
                   for skill in ("batting", "bowling")} if exists else {}
        columns["career"] = {row.column_name for row in schema_rows if row.table_name == "player_career_records"}
        columns["profile"] = {row.column_name for row in schema_rows if row.table_name == "player_profile_records"}
        columns["review"] = {row.column_name for row in schema_rows if row.table_name == "player_identity_reviews"}
    else:
        inspector = inspect(connection)
        exists = inspector.has_table("player_career_records")
        columns = ({skill: {column["name"] for column in inspector.get_columns(f"player_{skill}_stats")}
                    for skill in ("batting", "bowling")} if exists else {})
        columns["career"] = {column["name"] for column in inspector.get_columns("player_career_records")} if exists else set()
        columns["profile"] = {column["name"] for column in inspector.get_columns("player_profile_records")} if inspector.has_table("player_profile_records") else set()
        columns["review"] = {column["name"] for column in inspector.get_columns("player_identity_reviews")} if inspector.has_table("player_identity_reviews") else set()
    with _LOCK:
        _TABLES[bind] = (time.monotonic(), exists, columns)
    return exists


def clear_schema_cache() -> None:
    with _LOCK:
        _TABLES.clear()


def metadata_available(db, kind="profile", column="player_id") -> bool:
    records_available(db)
    bind = db.get_bind() if hasattr(db, "get_bind") else getattr(db, "engine", None)
    if not isinstance(bind, Engine):
        return False
    with _LOCK:
        saved = _TABLES.get(bind)
        return bool(saved and column in saved[2].get(kind, set()))


BAT_COLUMNS = (
    "id", "player_id", "format", "period", "matches", "innings", "not_outs", "runs",
    "highest_score", "batting_average", "strike_rate", "balls_faced", "fours", "sixes",
    "boundary_pct", "dot_ball_pct", "fifties", "hundreds", "powerplay_runs", "powerplay_strike_rate",
    "middle_runs", "middle_strike_rate", "death_runs", "death_strike_rate", "chasing_runs",
    "chasing_strike_rate", "first_innings_runs", "first_innings_strike_rate", "consistency_score", "calculated_at",
)
BOWL_COLUMNS = (
    "id", "player_id", "format", "period", "matches", "innings", "overs", "balls_bowled", "maidens",
    "wickets", "runs_conceded", "bowling_average", "strike_rate", "economy", "best_bowling", "four_wickets",
    "five_wickets", "dot_ball_pct", "boundary_conceded_pct", "powerplay_overs", "powerplay_wickets",
    "powerplay_economy", "middle_overs", "middle_wickets", "middle_economy", "death_overs", "death_wickets",
    "death_economy", "calculated_at",
)
META_COLUMNS = ("record_scope", "record_source", "source_url", "source_checked_at", "last_match_date", "source_country")


def career_ctes(db) -> str:
    """Portable CTEs with precisely one selected record per player and format.

    Complete summaries supersede an entire catalog row. Unknown advanced metrics
    remain NULL, never a mixture of full-career denominators and partial phases.
    Period-specific tables and original ingestion baselines remain untouched.
    """
    available = records_available(db)
    held = metadata_available(db, "review")
    legacy_hold = " AND p.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""
    source_hold = " WHERE s.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""
    if not available:
        return ", ".join(f"career_{skill} AS (SELECT p.*, 'catalog' AS record_scope, NULL AS record_source, "
                         "NULL AS source_url, NULL AS source_checked_at, NULL AS last_match_date, NULL AS source_country "
                         f"FROM player_{skill}_stats p WHERE 1=1{legacy_hold})" for skill in ("batting", "bowling"))
    result = []
    for skill, columns in (("batting", BAT_COLUMNS), ("bowling", BOWL_COLUMNS)):
        values = {
            "id": "s.player_id", "player_id": "s.player_id", "format": "s.format", "period": "'career'",
            "matches": "s.matches", "innings": f"s.{skill}_innings", "calculated_at": "s.source_checked_at",
        }
        direct = (("not_outs", "runs", "highest_score", "balls_faced", "fours", "sixes", "fifties", "hundreds")
                  if skill == "batting" else
                  ("balls_bowled", "maidens", "wickets", "runs_conceded", "best_bowling", "four_wickets", "five_wickets"))
        values.update({key: f"s.{key}" for key in direct})
        if skill == "batting":
            values.update(
                batting_average="ROUND(1.0 * s.runs / NULLIF(s.batting_innings - s.not_outs, 0), 2)",
                strike_rate="ROUND(100.0 * s.runs / NULLIF(s.balls_faced, 0), 2)",
                boundary_pct="ROUND(100.0 * (4 * s.fours + 6 * s.sixes) / NULLIF(s.runs, 0), 2)",
            )
        else:
            values.update(
                overs="CAST(s.balls_bowled / 6 AS INTEGER) + (s.balls_bowled % 6) / 10.0",
                bowling_average="ROUND(1.0 * s.runs_conceded / NULLIF(s.wickets, 0), 2)",
                strike_rate="ROUND(1.0 * s.balls_bowled / NULLIF(s.wickets, 0), 2)",
                economy="ROUND(6.0 * s.runs_conceded / NULLIF(s.balls_bowled, 0), 2)",
            )
        sourced = ", ".join(f"{values.get(column, 'NULL')} AS {column}" for column in columns)
        bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
        present = _TABLES[bind][2][skill]
        legacy = ", ".join(f"p.{column}" if column in present else f"NULL AS {column}" for column in columns)
        result.append(f"""career_{skill} AS (
            SELECT {sourced}, 'full_career' AS record_scope, s.source AS record_source,
              s.source_url, s.source_checked_at, s.last_match_date, s.source_country
            FROM player_career_records s{source_hold}
            UNION ALL
            SELECT {legacy}, 'catalog' AS record_scope, NULL AS record_source,
              NULL AS source_url, NULL AS source_checked_at, NULL AS last_match_date, NULL AS source_country
            FROM player_{skill}_stats p
            WHERE (p.period <> 'career' OR NOT EXISTS (
              SELECT 1 FROM player_career_records s WHERE s.player_id = p.player_id AND s.format = p.format
            )){legacy_hold}
        )""")
    return ", ".join(result)


def career_revision(db):
    if not records_available(db):
        return None
    return db.execute(text("SELECT MAX(data_updated_at) FROM player_career_records")).scalar()


def complete_sum(column: str) -> str:
    """A total across formats is unknown if any constituent is unknown."""
    if not column.replace("_", "").isalnum():
        raise ValueError("Expected a trusted aggregate column")
    return f"(CASE WHEN COUNT({column}) = COUNT(*) THEN SUM({column}) ELSE NULL END)"
