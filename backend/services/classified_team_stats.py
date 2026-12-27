"""Read corrected team aggregates without changing retained historical tables."""

from __future__ import annotations

from datetime import date

from sqlalchemy import text

from backend.services.match_classification import classification_available, official_match_clause
from backend.utils.validation import format_scope_clause


COUNT_FIELDS = ("matches", "wins", "losses", "ties", "no_results")
AVERAGE_FIELDS = (
    "avg_first_innings_score", "avg_second_innings_score", "avg_powerplay_score",
    "avg_middle_overs_score", "avg_death_overs_score", "avg_total_score", "avg_economy",
    "chasing_win_pct", "defending_win_pct", "batting_strength_score",
    "bowling_strength_score", "overall_strength_score",
)
SOURCE_FIELDS = ("team_id", "format", "period", *COUNT_FIELDS, "win_rate", *AVERAGE_FIELDS)
RECOMPUTED_SOURCE = "official_catalog_recomputed"
SCOPE_NOTE = (
    "Official catalog matches only; reviewed unofficial fixtures are excluded. "
    "Historical strength and phase statistics are unavailable."
)


def _rounded(expression: str) -> str:
    # PostgreSQL requires NUMERIC for the two-argument ROUND; SQLite accepts it.
    return f"ROUND(CAST(({expression}) AS NUMERIC), 2)"


def team_performance_ctes(db, scope=None, *, team_id=None, period="career", today=None, all_formats=False):
    """Return CTEs exposing one safe row per selected team, format and period.

    Unaffected selections keep their stored-table read. A reviewed team/format
    is rebuilt from completed official fixtures and innings; subtracting a
    fixture from a partial historical aggregate cannot establish its totals.
    Only the documented career period has an unbounded reconstruction window.
    Other affected periods explicitly return unknown metrics.
    """
    _, selected_format, params = format_scope_clause("tp.format", scope)
    _, match_format, _ = format_scope_clause("m.format", scope)
    if all_formats:
        selected_format, match_format, params = "1=1", "1=1", {}
    params["team_stats_period"] = period
    selected_team = ""
    affected_team = ""
    if team_id is not None:
        params["team_stats_tid"] = str(team_id)
        selected_team = " AND tp.team_id = :team_stats_tid"
        affected_team = " AND (m.team_a_id = :team_stats_tid OR m.team_b_id = :team_stats_tid)"
    stored_where = f"{selected_format} AND tp.period = :team_stats_period{selected_team}"

    affected_where = f"{match_format}{affected_team}"
    affected = False
    if classification_available(db):
        affected = db.execute(text(f"""SELECT 1 FROM match_classification_reviews mc
            JOIN matches m ON m.id = mc.match_id
            WHERE {affected_where} LIMIT 1"""), params).first() is not None
    if not affected:
        return f"""team_performance_source AS (
            SELECT tp.*, 'stored_team_performance' AS statistics_source,
                   NULL AS scope_note
            FROM team_performance tp WHERE {stored_where}
        )""", params

    # The distinct pairs bound all raw reads to affected teams and formats.
    affected_cte = f"""classified_team_formats AS (
        SELECT m.team_a_id AS team_id, m.format
        FROM match_classification_reviews mc JOIN matches m ON m.id = mc.match_id
        WHERE {affected_where}
        UNION
        SELECT m.team_b_id AS team_id, m.format
        FROM match_classification_reviews mc JOIN matches m ON m.id = mc.match_id
        WHERE {affected_where}
    )"""
    if team_id is not None:
        affected_cte += """, affected_team_formats AS (
            SELECT team_id, format FROM classified_team_formats
            WHERE team_id = :team_stats_tid
        )"""
    else:
        affected_cte += """, affected_team_formats AS (
            SELECT team_id, format FROM classified_team_formats WHERE team_id IS NOT NULL
        )"""

    stored_fields = ", ".join(f"tp.{field}" for field in SOURCE_FIELDS)
    unaffected_source = f"""SELECT {stored_fields},
            'stored_team_performance' AS statistics_source, NULL AS scope_note
        FROM team_performance tp WHERE {stored_where}
          AND NOT EXISTS (SELECT 1 FROM affected_team_formats af
                          WHERE af.team_id = tp.team_id AND af.format = tp.format)"""

    if period != "career":
        unknown = ", ".join(f"NULL AS {field}" for field in (*COUNT_FIELDS, "win_rate", *AVERAGE_FIELDS))
        return affected_cte + f""", team_performance_source AS (
            {unaffected_source}
            UNION ALL
            SELECT af.team_id, af.format, :team_stats_period AS period, {unknown},
                   'unavailable_after_classification' AS statistics_source,
                   'Official statistics for this period require a verified recomputation.' AS scope_note
            FROM affected_team_formats af
            WHERE EXISTS (SELECT 1 FROM team_performance tp
                          WHERE tp.team_id = af.team_id AND tp.format = af.format
                            AND tp.period = :team_stats_period)
        )""", params

    selected_today = today or date.today()
    params["team_stats_today"] = selected_today.isoformat() if hasattr(selected_today, "isoformat") else selected_today
    win_rate = _rounded("100.0 * wins / NULLIF(matches, 0)")
    chase_rate = _rounded("100.0 * chasing_wins / NULLIF(chasing_attempts, 0)")
    defend_rate = _rounded("100.0 * defending_wins / NULLIF(defending_attempts, 0)")
    params["team_stats_scope_note"] = SCOPE_NOTE
    ctes = affected_cte + f""", official_team_matches AS (
        SELECT af.team_id, m.id, m.format, m.winner_id, m.result_type
        FROM affected_team_formats af JOIN matches m
          ON m.format = af.format AND (m.team_a_id = af.team_id OR m.team_b_id = af.team_id)
        WHERE m.match_date <= :team_stats_today
          AND COALESCE(m.is_live, false) = false
          AND m.result_type IN ('win', 'tie', 'draw', 'no_result', 'abandoned')
          AND (m.result_type != 'win' OR m.winner_id IN (m.team_a_id, m.team_b_id))
          {official_match_clause(db)}
    ), official_innings_order AS (
        SELECT m.id AS match_id,
            first_innings.batting_team_id AS first_team,
            second_innings.batting_team_id AS second_team
        FROM (SELECT DISTINCT id FROM official_team_matches) em JOIN matches m ON m.id = em.id
        LEFT JOIN innings first_innings ON first_innings.match_id = m.id
          AND first_innings.innings_number = 1
          AND first_innings.batting_team_id IN (m.team_a_id, m.team_b_id)
        LEFT JOIN innings second_innings ON second_innings.match_id = m.id
          AND second_innings.innings_number = 2
          AND second_innings.batting_team_id IN (m.team_a_id, m.team_b_id)
    ), official_team_results AS (
        SELECT af.team_id, af.format, COUNT(em.id) AS matches,
            SUM(CASE WHEN em.result_type = 'win' AND em.winner_id = af.team_id THEN 1 ELSE 0 END) AS wins,
            SUM(CASE WHEN em.result_type = 'win' AND em.winner_id != af.team_id THEN 1 ELSE 0 END) AS losses,
            SUM(CASE WHEN em.result_type = 'tie' THEN 1 ELSE 0 END) AS ties,
            SUM(CASE WHEN em.result_type IN ('draw', 'no_result', 'abandoned') THEN 1 ELSE 0 END) AS no_results,
            SUM(CASE WHEN em.format != 'Test' AND em.result_type = 'win'
                      AND io.first_team != io.second_team AND io.second_team = af.team_id
                     THEN 1 ELSE 0 END) AS chasing_attempts,
            SUM(CASE WHEN em.format != 'Test' AND em.result_type = 'win'
                      AND io.first_team != io.second_team AND io.second_team = af.team_id
                      AND em.winner_id = af.team_id THEN 1 ELSE 0 END) AS chasing_wins,
            SUM(CASE WHEN em.format != 'Test' AND em.result_type = 'win'
                      AND io.first_team != io.second_team AND io.first_team = af.team_id
                     THEN 1 ELSE 0 END) AS defending_attempts,
            SUM(CASE WHEN em.format != 'Test' AND em.result_type = 'win'
                      AND io.first_team != io.second_team AND io.first_team = af.team_id
                      AND em.winner_id = af.team_id THEN 1 ELSE 0 END) AS defending_wins
        FROM affected_team_formats af LEFT JOIN official_team_matches em
          ON em.team_id = af.team_id AND em.format = af.format
        LEFT JOIN official_innings_order io ON io.match_id = em.id
        GROUP BY af.team_id, af.format
    ), official_team_batting AS (
        SELECT em.team_id, em.format,
            AVG(CASE WHEN i.innings_number = 1 THEN i.total_runs END) AS avg_first_innings_score,
            AVG(CASE WHEN i.innings_number = 2 THEN i.total_runs END) AS avg_second_innings_score,
            AVG(i.total_runs) AS avg_total_score
        FROM official_team_matches em JOIN innings i
          ON i.match_id = em.id AND i.batting_team_id = em.team_id
        WHERE i.innings_number BETWEEN 1 AND CASE WHEN em.format = 'Test' THEN 4 ELSE 2 END
        GROUP BY em.team_id, em.format
    ), corrected_team_performance AS (
        SELECT r.team_id, r.format, :team_stats_period AS period,
            r.matches, r.wins, r.losses, r.ties, r.no_results, {win_rate} AS win_rate,
            b.avg_first_innings_score, b.avg_second_innings_score,
            CAST(NULL AS DOUBLE PRECISION) AS avg_powerplay_score, CAST(NULL AS DOUBLE PRECISION) AS avg_middle_overs_score, CAST(NULL AS DOUBLE PRECISION) AS avg_death_overs_score,
            b.avg_total_score, CAST(NULL AS DOUBLE PRECISION) AS avg_economy,
            {chase_rate} AS chasing_win_pct, {defend_rate} AS defending_win_pct,
            CAST(NULL AS DOUBLE PRECISION) AS batting_strength_score, CAST(NULL AS DOUBLE PRECISION) AS bowling_strength_score, CAST(NULL AS DOUBLE PRECISION) AS overall_strength_score,
            '{RECOMPUTED_SOURCE}' AS statistics_source, :team_stats_scope_note AS scope_note
        FROM official_team_results r LEFT JOIN official_team_batting b
          ON b.team_id = r.team_id AND b.format = r.format
    ), team_performance_source AS (
        {unaffected_source}
        UNION ALL
        SELECT {', '.join(SOURCE_FIELDS)}, statistics_source, scope_note
        FROM corrected_team_performance
    )"""
    return ctes, params


def aggregate_team_performance_cte(*, fields=AVERAGE_FIELDS) -> str:
    """Aggregate formats while keeping unknown positive-match metrics unknown."""
    values = []
    for field in fields:
        if field not in AVERAGE_FIELDS:
            raise ValueError("Expected a trusted team statistic")
        weighted = _rounded(f"SUM({field} * matches) / NULLIF(SUM(matches), 0)")
        values.append(f"""CASE WHEN SUM(CASE WHEN COALESCE(matches, 0) > 0 AND {field} IS NULL
                                             THEN 1 ELSE 0 END) > 0
                              OR SUM(CASE WHEN matches IS NULL THEN 1 ELSE 0 END) > 0
                         THEN NULL ELSE {weighted} END AS {field}""")
    return f""", tp AS (
        SELECT team_id, {', '.join(f'SUM({field}) AS {field}' for field in COUNT_FIELDS)},
            {_rounded('100.0 * SUM(wins) / NULLIF(SUM(matches), 0)')} AS win_rate,
            {', '.join(values)},
            CASE WHEN MAX(CASE WHEN statistics_source = 'unavailable_after_classification' THEN 1 ELSE 0 END) = 1
                 THEN 'unavailable_after_classification'
                 WHEN MAX(CASE WHEN statistics_source = '{RECOMPUTED_SOURCE}' THEN 1 ELSE 0 END) = 1
                 THEN '{RECOMPUTED_SOURCE}' ELSE 'stored_team_performance' END AS statistics_source,
            MAX(scope_note) AS scope_note
        FROM team_performance_source GROUP BY team_id
    )"""
