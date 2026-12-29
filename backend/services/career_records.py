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
            FROM information_schema.columns WHERE (table_schema = current_schema()
            AND table_name IN ('player_career_records', 'player_batting_stats', 'player_bowling_stats', 'player_profile_records', 'player_identity_reviews', 'player_identity_links', 'player_identity_splits', 'match_classification_reviews'))
            OR (table_schema = 'crease_ingest' AND table_name = 'scorecard_lineups')""")).all()
        exists = any(row.table_name == "player_career_records" for row in schema_rows)
        columns = {skill: {row.column_name for row in schema_rows if row.table_name == f"player_{skill}_stats"}
                   for skill in ("batting", "bowling")} if exists else {}
        columns["career"] = {row.column_name for row in schema_rows if row.table_name == "player_career_records"}
        columns["profile"] = {row.column_name for row in schema_rows if row.table_name == "player_profile_records"}
        columns["review"] = {row.column_name for row in schema_rows if row.table_name == "player_identity_reviews"}
        columns["identity_links"] = {row.column_name for row in schema_rows if row.table_name == "player_identity_links"}
        columns["identity_splits"] = {row.column_name for row in schema_rows if row.table_name == "player_identity_splits"}
        columns["match_classification"] = {row.column_name for row in schema_rows if row.table_name == "match_classification_reviews"}
        columns['lineups'] = {row.column_name for row in schema_rows if row.table_name=='scorecard_lineups'}
    else:
        inspector = inspect(connection)
        exists = inspector.has_table("player_career_records")
        columns = ({skill: {column["name"] for column in inspector.get_columns(f"player_{skill}_stats")}
                    for skill in ("batting", "bowling")} if exists else {})
        columns["career"] = {column["name"] for column in inspector.get_columns("player_career_records")} if exists else set()
        columns["profile"] = {column["name"] for column in inspector.get_columns("player_profile_records")} if inspector.has_table("player_profile_records") else set()
        columns["review"] = {column["name"] for column in inspector.get_columns("player_identity_reviews")} if inspector.has_table("player_identity_reviews") else set()
        columns["identity_links"] = {column["name"] for column in inspector.get_columns("player_identity_links")} if inspector.has_table("player_identity_links") else set()
        columns["identity_splits"] = {column["name"] for column in inspector.get_columns("player_identity_splits")} if inspector.has_table("player_identity_splits") else set()
        columns["match_classification"] = {column["name"] for column in inspector.get_columns("match_classification_reviews")} if inspector.has_table("match_classification_reviews") else set()
        columns['lineups'] = {column['name'] for column in inspector.get_columns('scorecard_lineups')} if inspector.has_table('scorecard_lineups') else set()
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
    if kind == "identity_links" and column == "player_id":
        column = "alias_player_id"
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


def career_ctes(db, *, player_param: str | None = None) -> str:
    """Portable CTEs with precisely one selected record per player and format.

    Complete summaries supersede an entire catalog row. Unknown advanced metrics
    remain NULL, never a mixture of full-career denominators and partial phases.
    Period-specific tables and original ingestion baselines remain untouched.
    """
    from backend.services.player_identity import identity_ctes
    from backend.services.match_classification import classification_ctes
    identities = identity_ctes(db)
    classified = classification_ctes(db)
    identities += classified
    if player_param is not None and (not player_param.replace("_", "").isalnum() or player_param[0].isdigit()):
        raise ValueError("Expected a trusted player bind name")
    if player_param:
        # Scope profile reads by indexed physical owners before ranking. A
        # COALESCE(canonical_id,id) predicate alone can scan every career row.
        identities += f""", career_selected_player_ids AS (
            SELECT id AS player_id FROM players WHERE id=:{player_param}
            UNION SELECT alias_player_id FROM reviewed_player_links WHERE canonical_player_id=:{player_param}
        )"""
    selected = "player_id IN (SELECT player_id FROM career_selected_player_ids)" if player_param else ""
    available = records_available(db)
    held = metadata_available(db, "review")
    legacy_hold = " AND p.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""
    if classified:
        legacy_hold += """ AND (p.period <> 'career' OR NOT EXISTS (
            SELECT 1 FROM classified_player_formats cf JOIN player_identity_map ci
              ON ci.canonical_player_id=cf.player_id
            WHERE ci.player_id=p.player_id AND cf.format=p.format))"""
    source_hold = " WHERE s.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""
    if selected:
        source_hold += (" AND " if source_hold else " WHERE ") + "s." + selected
    if not available:
        return identities + ", " + ", ".join(f"career_{skill} AS (SELECT p.*, 'catalog' AS record_scope, NULL AS record_source, "
                         "NULL AS source_url, NULL AS source_checked_at, NULL AS last_match_date, NULL AS source_country "
                         f"FROM player_{skill}_stats p WHERE 1=1{legacy_hold}{' AND p.' + selected if selected else ''})" for skill in ("batting", "bowling"))
    result = [identities, f"""career_source_candidates AS (
        SELECT s.*, m.canonical_player_id,
          ROW_NUMBER() OVER (PARTITION BY m.canonical_player_id,s.format ORDER BY
            CASE WHEN s.player_id=m.canonical_player_id THEN 0 ELSE 1 END,
            s.source_checked_at DESC,s.player_id) AS source_position
        FROM player_career_records s JOIN player_identity_map m ON m.player_id=s.player_id{source_hold}
    ), career_selected_sources AS (
        SELECT * FROM career_source_candidates WHERE source_position=1
    )"""]
    for skill, columns in (("batting", BAT_COLUMNS), ("bowling", BOWL_COLUMNS)):
        values = {
            "id": "s.canonical_player_id", "player_id": "s.canonical_player_id", "format": "s.format", "period": "'career'",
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
        legacy = ", ".join("m.canonical_player_id AS player_id" if column == "player_id" else
                           f"p.{column}" if column in present else f"NULL AS {column}" for column in columns)
        legacy_selected = ", ".join(columns)
        result.append(f"""legacy_{skill}_candidates AS (
            SELECT {legacy}, ROW_NUMBER() OVER (
                PARTITION BY m.canonical_player_id,p.format,p.period ORDER BY
                  CASE WHEN p.player_id=m.canonical_player_id THEN 0 ELSE 1 END,p.id
            ) AS legacy_position
            FROM player_{skill}_stats p JOIN player_identity_map m ON m.player_id=p.player_id
            WHERE (p.period <> 'career' OR NOT EXISTS (
              SELECT 1 FROM career_selected_sources s
              WHERE s.canonical_player_id=m.canonical_player_id AND s.format=p.format
            )){legacy_hold}{' AND p.' + selected if selected else ''}
        ), career_{skill} AS (
            SELECT {sourced}, 'full_career' AS record_scope, s.source AS record_source,
              s.source_url, s.source_checked_at, s.last_match_date, s.source_country
            FROM career_selected_sources s
            UNION ALL
            SELECT {legacy_selected}, 'catalog' AS record_scope, NULL AS record_source,
              NULL AS source_url, NULL AS source_checked_at, NULL AS last_match_date, NULL AS source_country
            FROM legacy_{skill}_candidates WHERE legacy_position=1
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
