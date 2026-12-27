"""Rebuild affected venue formats from official scorecards; retain indexed snapshots elsewhere."""

from sqlalchemy import text

from backend.services.match_classification import classification_available, official_match_clause


VENUE_COLUMNS = (
    "id", "venue_id", "format", "total_matches", "avg_first_innings_score", "avg_second_innings_score",
    "highest_total", "lowest_total", "chasing_win_pct", "chasing_wins", "defending_wins", "defending_win_pct",
    "pace_wickets_pct", "spin_wickets_pct", "avg_powerplay_runs", "avg_middle_overs_runs", "avg_death_overs_runs",
    "avg_fours_per_match", "avg_sixes_per_match", "boundary_frequency", "toss_bat_first_win_pct",
    "toss_field_first_win_pct", "calculated_at",
)


def venue_stats_source(db, venue_id: str | None = None) -> tuple[str, str]:
    """Return optional CTEs and a compatible venue_stats source.

    Only reviewed venue/format pairs are rebuilt. No summary is subtracted from
    an older aggregate, and historical phase or bowling-style metrics are left
    unknown. A venue with no affected fixture keeps its original indexed read.
    """
    if not classification_available(db):
        return "", "venue_stats"
    selected = " WHERE m.venue_id=:vid" if venue_id is not None else ""
    present = db.execute(text("""SELECT 1 FROM match_classification_reviews mc
        JOIN matches m ON m.id=mc.match_id""" + selected + " LIMIT 1"),
        {"vid": str(venue_id)} if venue_id is not None else {}).scalar()
    if not present:
        return "", "venue_stats"
    stored = ", ".join(f"v.{column}" for column in VENUE_COLUMNS)
    values = {"id": "a.venue_id", "venue_id": "a.venue_id", "format": "a.format",
              "total_matches": "COUNT(m.id)",
              "avg_first_innings_score": "ROUND(AVG(s.first_runs),2)",
              "avg_second_innings_score": "ROUND(AVG(s.second_runs),2)",
              "highest_total": "MAX(s.highest_total)", "lowest_total": "MIN(s.lowest_total)",
              "calculated_at": "CURRENT_TIMESTAMP"}
    chase = "SUM(CASE WHEN m.result_type='win' AND m.format<>'Test' AND m.winner_id=s.second_team THEN 1 ELSE 0 END)"
    defend = "SUM(CASE WHEN m.result_type='win' AND m.format<>'Test' AND m.winner_id=s.first_team THEN 1 ELSE 0 END)"
    values.update(chasing_wins=chase, defending_wins=defend,
                  chasing_win_pct=f"ROUND(100.0 * {chase} / NULLIF({chase}+{defend},0),2)",
                  defending_win_pct=f"ROUND(100.0 * {defend} / NULLIF({chase}+{defend},0),2)")
    for choice, field in (("bat", "toss_bat_first_win_pct"), ("field", "toss_field_first_win_pct")):
        denominator = f"SUM(CASE WHEN m.result_type='win' AND m.toss_winner_id IS NOT NULL AND m.toss_decision='{choice}' THEN 1 ELSE 0 END)"
        numerator = f"SUM(CASE WHEN m.result_type='win' AND m.toss_decision='{choice}' AND m.toss_winner_id=m.winner_id THEN 1 ELSE 0 END)"
        values[field] = f"ROUND(100.0 * {numerator} / NULLIF({denominator},0),2)"
    rebuilt = ", ".join(f"{values.get(column,'NULL')} AS {column}" for column in VENUE_COLUMNS)
    ctes = f"""classified_venue_formats AS (
        SELECT DISTINCT m.venue_id,m.format FROM match_classification_reviews mc
        JOIN matches m ON m.id=mc.match_id WHERE m.venue_id IS NOT NULL
    ), official_venue_matches AS (
        SELECT m.* FROM matches m JOIN classified_venue_formats a
          ON a.venue_id=m.venue_id AND a.format=m.format
        WHERE m.match_date <= CURRENT_DATE AND COALESCE(m.is_live,false)=false
          AND m.result_type IN ('win','tie','draw','no_result','abandoned')
          AND (m.result_type<>'win' OR m.winner_id IS NOT NULL){official_match_clause(db)}
    ), official_venue_innings AS (
        SELECT m.id AS match_id,
          MAX(CASE WHEN i.innings_number=1 THEN i.total_runs END) AS first_runs,
          MAX(CASE WHEN i.innings_number=2 THEN i.total_runs END) AS second_runs,
          MAX(CASE WHEN i.innings_number=1 THEN CAST(i.batting_team_id AS TEXT) END) AS first_team,
          MAX(CASE WHEN i.innings_number=2 THEN CAST(i.batting_team_id AS TEXT) END) AS second_team,
          MAX(i.total_runs) AS highest_total,MIN(i.total_runs) AS lowest_total
        FROM official_venue_matches m LEFT JOIN innings i ON i.match_id=m.id
          AND i.innings_number <= CASE WHEN m.format='Test' THEN 4 ELSE 2 END
        GROUP BY m.id
    ), classified_venue_stats AS (
        SELECT {stored} FROM venue_stats v WHERE NOT EXISTS (
          SELECT 1 FROM classified_venue_formats a WHERE a.venue_id=v.venue_id AND a.format=v.format)
        UNION ALL
        SELECT {rebuilt} FROM classified_venue_formats a
        LEFT JOIN official_venue_matches m ON m.venue_id=a.venue_id AND m.format=a.format
        LEFT JOIN official_venue_innings s ON s.match_id=m.id
        GROUP BY a.venue_id,a.format
    )"""
    # The innings CTE casts team IDs for portable MAX aggregation. Compare the
    # winner using the same representation on PostgreSQL and SQLite.
    ctes = ctes.replace("m.winner_id=s.second_team", "CAST(m.winner_id AS TEXT)=s.second_team")
    ctes = ctes.replace("m.winner_id=s.first_team", "CAST(m.winner_id AS TEXT)=s.first_team")
    return ctes, "classified_venue_stats"
