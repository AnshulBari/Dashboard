"""
Cricket Analytics Query Layer
==============================

Provides reusable SQL aggregation functions for all analytical dimensions.
All queries operate on the existing serving tables (no deliveries dependency).

Dimensions supported:
- Player: career, format, year, competition, season, opponent, venue
- Team: overall, format, year, competition, season, head-to-head, venue
- Competition: summary, seasons, matches, top performers
- Venue: overall, format, team/player performance
- Match: metadata, scorecards, navigation
- Time-series: player/team statistics by year
"""

import time
import logging
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine
from backend.utils.stat_invariants import sanitize_stat_record
from backend.services.player_statistics import player_population
from backend.services.career_records import career_ctes
from backend.services.player_identity import identity_ctes, resolve_player_data_id
from backend.services.match_classification import official_match_clause, match_classification_review

logger = logging.getLogger(__name__)


def _query(conn, sql: str, params: dict = None) -> list[dict]:
    """Execute a query and return list of dicts."""
    rows = conn.execute(text(sql), params or {}).fetchall()
    return [sanitize_stat_record(dict(r._mapping)) for r in rows]


def _scalar(conn, sql: str, params: dict = None):
    """Execute a query and return scalar result."""
    return conn.execute(text(sql), params or {}).scalar()


def _year_expression(conn, column: str) -> str:
    """Return a year expression for the active supported SQL dialect."""
    if conn.dialect.name == "sqlite":
        return f"CAST(strftime('%Y', {column}) AS INTEGER)"
    return f"CAST(EXTRACT(YEAR FROM {column}) AS INTEGER)"


def _compact_card_ctes(conn, batting: bool, *, selected_player=False,
                       selected_match=False, selected_venue=False) -> str:
    """Map reviewed identities and retain each physical innings exactly once.

    Selecting a player/match/venue before the window operation keeps these
    readers bounded. Match scorecards include super overs; career breakdowns
    count regulation innings only. The original player_id remains available
    for provenance while canonical_player_id identifies the profile target.
    """
    table = "match_batting_summary" if batting else "match_bowling_summary"
    predicates = ["m.id=:mid" if selected_match else "m.format=:fmt"]
    if selected_player:
        predicates.append("im.canonical_player_id=:pid")
    if selected_venue:
        predicates.append("m.venue_id=:vid")
    if not selected_match:
        predicates.append("i.innings_number <= CASE WHEN m.format='Test' THEN 4 ELSE 2 END")
    return f"""{identity_ctes(conn)}, card_candidates AS (
        SELECT b.*,im.canonical_player_id,
          ROW_NUMBER() OVER (PARTITION BY im.canonical_player_id,b.match_id,b.innings_id
            ORDER BY CASE WHEN b.player_id=im.canonical_player_id THEN 0 ELSE 1 END,b.id) AS identity_position
        FROM {table} b JOIN matches m ON m.id=b.match_id
        JOIN innings i ON i.id=b.innings_id
        JOIN player_identity_map im ON im.player_id=b.player_id
        WHERE {' AND '.join(predicates)}{'' if selected_match else official_match_clause(conn)}
    ), player_cards AS (SELECT * FROM card_candidates WHERE identity_position=1)"""


# ============================================================
# PLAYER ANALYTICS
# ============================================================


def player_career(conn, player_id: str) -> dict:
    """Get career statistics across all formats for a player."""
    requested_id = player_id
    player_id = resolve_player_data_id(conn, player_id)
    batting = _query(
        conn,
        f"""WITH {career_ctes(conn, player_param='pid')} SELECT format, matches, innings, not_outs, runs, highest_score,
                  batting_average, strike_rate, balls_faced, fours, sixes,
                  fifties, hundreds
           FROM career_batting
           WHERE player_id = :pid AND period = 'career'
           ORDER BY format""",
        {"pid": player_id},
    )
    bowling = _query(
        conn,
        f"""WITH {career_ctes(conn, player_param='pid')} SELECT format, matches, innings, overs, wickets, runs_conceded,
                  bowling_average, economy, strike_rate,
                  best_bowling, four_wickets, five_wickets
           FROM career_bowling
           WHERE player_id = :pid AND period = 'career'
           ORDER BY format""",
        {"pid": player_id},
    )
    impact = []
    formats = sorted({row["format"] for row in batting + bowling})
    for match_format in formats:
        if match_format not in {"Test", "ODI", "T20I", "T20"}:
            continue
        player = next((
            row for row in player_population(conn, match_format, player_id=str(player_id))
            if str(row["id"]) == str(player_id)
        ), None)
        if player is not None:
            impact.append({
                "format": match_format,
                "impact_score": player.get("impact_score"),
                "impact_context": player.get("impact_context", "career"),
                "impact_details": player.get("impact_details"),
            })
    return {
        "player_id": requested_id,
        "batting": {r["format"]: r for r in batting},
        "bowling": {r["format"]: r for r in bowling},
        "impact": {r["format"]: r for r in impact},
    }


def player_by_year(
    conn, player_id: str, fmt: str, batting: bool = True
) -> list[dict]:
    """Get player statistics grouped by year for a format."""
    player_id = resolve_player_data_id(conn, player_id)
    year = _year_expression(conn, "m.match_date")
    if batting:
        agg = f"""{year} as year,
                 SUM(mbs.runs) as runs, SUM(mbs.balls) as balls,
                 SUM(mbs.fours) as fours, SUM(mbs.sixes) as sixes,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    else:
        agg = f"""{year} as year,
                 SUM(mbs.runs_conceded) as runs_conceded,
                 SUM(mbs.wickets) as wickets,
                 SUM(mbs.balls_bowled) as balls_bowled,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, batting, selected_player=True)} SELECT {agg}
            FROM player_cards mbs
            JOIN matches m ON mbs.match_id = m.id
            JOIN players p ON mbs.canonical_player_id = p.id
            WHERE p.id = :pid AND m.format = :fmt
            GROUP BY year ORDER BY year""",
        {"pid": player_id, "fmt": fmt},
    )


def player_by_competition(
    conn, player_id: str, fmt: str, batting: bool = True
) -> list[dict]:
    """Get player statistics grouped by competition for a format."""
    player_id = resolve_player_data_id(conn, player_id)
    if batting:
        agg = """COALESCE(c.name, 'Unknown') as competition,
                 SUM(mbs.runs) as runs, SUM(mbs.balls) as balls,
                 SUM(mbs.fours) as fours, SUM(mbs.sixes) as sixes,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    else:
        agg = """COALESCE(c.name, 'Unknown') as competition,
                 SUM(mbs.runs_conceded) as runs_conceded,
                 SUM(mbs.wickets) as wickets,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, batting, selected_player=True)} SELECT {agg}
            FROM player_cards mbs
            JOIN matches m ON mbs.match_id = m.id
            JOIN players p ON mbs.canonical_player_id = p.id
            LEFT JOIN competitions c ON m.competition_id = c.id
            WHERE p.id = :pid AND m.format = :fmt
            GROUP BY c.name ORDER BY matches DESC""",
        {"pid": player_id, "fmt": fmt},
    )


def player_by_season(
    conn, player_id: str, fmt: str, batting: bool = True
) -> list[dict]:
    """Get player statistics grouped by season for a format."""
    player_id = resolve_player_data_id(conn, player_id)
    if batting:
        agg = """COALESCE(s.name, 'Unknown') as season,
                 SUM(mbs.runs) as runs, SUM(mbs.balls) as balls,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    else:
        agg = """COALESCE(s.name, 'Unknown') as season,
                 SUM(mbs.runs_conceded) as runs_conceded,
                 SUM(mbs.wickets) as wickets,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, batting, selected_player=True)} SELECT {agg}
            FROM player_cards mbs
            JOIN matches m ON mbs.match_id = m.id
            JOIN players p ON mbs.canonical_player_id = p.id
            LEFT JOIN seasons s ON m.season_id = s.id
            WHERE p.id = :pid AND m.format = :fmt
            GROUP BY s.name ORDER BY matches DESC""",
        {"pid": player_id, "fmt": fmt},
    )


def player_vs_opponent(
    conn, player_id: str, fmt: str, batting: bool = True
) -> list[dict]:
    """Get player statistics vs each opponent team for a format."""
    player_id = resolve_player_data_id(conn, player_id)
    opponent_team_column = "i.bowling_team_id" if batting else "i.batting_team_id"
    if batting:
        agg = """opp.canonical_name as opponent,
                 SUM(mbs.runs) as runs, SUM(mbs.balls) as balls,
                 SUM(mbs.fours) as fours, SUM(mbs.sixes) as sixes,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    else:
        agg = """opp.canonical_name as opponent,
                 SUM(mbs.runs_conceded) as runs_conceded,
                 SUM(mbs.wickets) as wickets,
                 COUNT(DISTINCT mbs.match_id) as matches,
                 COUNT(*) as innings"""
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, batting, selected_player=True)} SELECT {agg}
            FROM player_cards mbs
            JOIN innings i ON mbs.innings_id = i.id
            JOIN matches m ON mbs.match_id = m.id
            JOIN players p ON mbs.canonical_player_id = p.id
            JOIN teams opp ON {opponent_team_column} = opp.id
            WHERE p.id = :pid AND m.format = :fmt
            GROUP BY opp.canonical_name ORDER BY matches DESC""",
        {"pid": player_id, "fmt": fmt},
    )


def player_at_venue(conn, player_id: str, fmt: str) -> list[dict]:
    """Get player statistics at each venue for a format."""
    player_id = resolve_player_data_id(conn, player_id)
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, True, selected_player=True)}
           SELECT v.name as venue, v.city,
                  SUM(mbs.runs) as runs, SUM(mbs.balls) as balls,
                  SUM(mbs.fours) as fours, SUM(mbs.sixes) as sixes,
                  COUNT(DISTINCT mbs.match_id) as matches,
                  COUNT(*) as innings
           FROM player_cards mbs
           JOIN matches m ON mbs.match_id = m.id
           JOIN players p ON mbs.canonical_player_id = p.id
           JOIN venues v ON m.venue_id = v.id
           WHERE p.id = :pid AND m.format = :fmt
           GROUP BY v.name, v.city ORDER BY matches DESC""",
        {"pid": player_id, "fmt": fmt},
    )


def player_match_history(conn, player_id: str, fmt: str, limit: int = 20) -> list[dict]:
    """Get recent match history for a player in a format."""
    player_id = resolve_player_data_id(conn, player_id)
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, True, selected_player=True)}
           SELECT m.id as match_id, m.match_date, m.format,
                  ta.canonical_name as team_a, tb.canonical_name as team_b,
                  tw.canonical_name as winner, v.name as venue,
                  c.name as competition, s.name as season,
                  mbs.runs, mbs.balls, mbs.fours, mbs.sixes,
                  mbs.strike_rate, mbs.is_not_out, mbs.dismissal_type
           FROM player_cards mbs
           JOIN matches m ON mbs.match_id = m.id
           JOIN players p ON mbs.canonical_player_id = p.id
           LEFT JOIN teams ta ON m.team_a_id = ta.id
           LEFT JOIN teams tb ON m.team_b_id = tb.id
           LEFT JOIN teams tw ON m.winner_id = tw.id
           LEFT JOIN venues v ON m.venue_id = v.id
           LEFT JOIN competitions c ON m.competition_id = c.id
           LEFT JOIN seasons s ON m.season_id = s.id
           WHERE p.id = :pid AND m.format = :fmt
           ORDER BY m.match_date DESC,m.id,mbs.innings_id
           LIMIT :limit""",
        {"pid": player_id, "fmt": fmt, "limit": limit},
    )


# ============================================================
# TEAM ANALYTICS
# ============================================================


def team_by_format(conn, team_id: str) -> list[dict]:
    """Get team performance broken down by format."""
    from backend.services.classified_team_stats import team_performance_ctes
    ctes, params = team_performance_ctes(conn, team_id=team_id, all_formats=True)
    return _query(
        conn,
        f"""WITH {ctes} SELECT format, matches, wins, losses, ties, no_results, win_rate,
                  avg_first_innings_score, avg_second_innings_score,
                  batting_strength_score, bowling_strength_score, statistics_source, scope_note
           FROM team_performance_source
           WHERE team_id = :tid AND period = 'career'
           ORDER BY matches DESC""",
        {**params, "tid": team_id},
    )


def team_by_year(conn, team_id: str, fmt: str) -> list[dict]:
    """Get team statistics grouped by year for a format."""
    year = _year_expression(conn, "m.match_date")
    return _query(
        conn,
        f"""SELECT {year} as year,
                  COUNT(*) as matches,
                  SUM(CASE WHEN m.winner_id = :tid THEN 1 ELSE 0 END) as wins,
                  SUM(CASE WHEN m.result_type = 'draw' THEN 1 ELSE 0 END) as draws,
                  SUM(CASE WHEN m.result_type = 'tie' THEN 1 ELSE 0 END) as ties,
                  SUM(CASE WHEN m.result_type IN ('no_result','abandoned') THEN 1 ELSE 0 END) as no_results
           FROM matches m
           WHERE (m.team_a_id = :tid OR m.team_b_id = :tid) AND m.format = :fmt
             {official_match_clause(conn)}
           GROUP BY year ORDER BY year""",
        {"tid": team_id, "fmt": fmt},
    )


def team_vs_team(
    conn, team_a_id: str, team_b_id: str, fmt: Optional[str] = None
) -> dict:
    """Get head-to-head record between two teams."""
    base = """(m.team_a_id = :a AND m.team_b_id = :b)
               OR (m.team_a_id = :b AND m.team_b_id = :a)"""

    if fmt:
        where_clause = f"({base}) AND m.format = :fmt"
        params = {"a": team_a_id, "b": team_b_id, "fmt": fmt}
    else:
        where_clause = f"({base})"
        params = {"a": team_a_id, "b": team_b_id}

    overall = _query(
        conn,
        f"""SELECT m.format,
                    COUNT(*) as matches,
                    SUM(CASE WHEN m.winner_id = :a THEN 1 ELSE 0 END) as team_a_wins,
                    SUM(CASE WHEN m.winner_id = :b THEN 1 ELSE 0 END) as team_b_wins,
                    SUM(CASE WHEN m.result_type = 'draw' THEN 1 ELSE 0 END) as draws,
                    SUM(CASE WHEN m.result_type = 'tie' THEN 1 ELSE 0 END) as ties,
                    SUM(CASE WHEN m.result_type IN ('no_result','abandoned') THEN 1 ELSE 0 END) as no_results
             FROM matches m WHERE {where_clause}{official_match_clause(conn)}
             GROUP BY m.format ORDER BY m.format""",
        params,
    )
    return {"team_a_id": team_a_id, "team_b_id": team_b_id, "by_format": overall}


def team_at_venue(conn, team_id: str, fmt: str) -> list[dict]:
    """Get team statistics at each venue."""
    return _query(
        conn,
        f"""SELECT v.name as venue, v.city,
                  COUNT(*) as matches,
                  SUM(CASE WHEN m.winner_id = :tid THEN 1 ELSE 0 END) as wins,
                  SUM(CASE WHEN m.result_type = 'draw' THEN 1 ELSE 0 END) as draws
           FROM matches m
           JOIN venues v ON m.venue_id = v.id
           WHERE (m.team_a_id = :tid OR m.team_b_id = :tid) AND m.format = :fmt
             {official_match_clause(conn)}
           GROUP BY v.name, v.city ORDER BY matches DESC""",
        {"tid": team_id, "fmt": fmt},
    )


def team_by_competition(conn, team_id: str) -> list[dict]:
    """Get team performance by competition."""
    return _query(
        conn,
        f"""SELECT COALESCE(c.name, 'Unknown') as competition, m.format,
                  COUNT(*) as matches,
                  SUM(CASE WHEN m.winner_id = :tid THEN 1 ELSE 0 END) as wins,
                  SUM(CASE WHEN m.result_type = 'draw' THEN 1 ELSE 0 END) as draws
           FROM matches m
           LEFT JOIN competitions c ON m.competition_id = c.id
           WHERE (m.team_a_id = :tid OR m.team_b_id = :tid){official_match_clause(conn)}
           GROUP BY c.name, m.format ORDER BY c.name, m.format""",
        {"tid": team_id},
    )


def team_match_history(conn, team_id: str, fmt: str, limit: int = 20) -> list[dict]:
    """Get recent match history for a team in a format."""
    return _query(
        conn,
        f"""SELECT m.id as match_id, m.match_date,
                  ta.canonical_name as team_a, tb.canonical_name as team_b,
                  tw.canonical_name as winner, v.name as venue,
                  c.name as competition, s.name as season,
                  m.win_margin, m.win_type, m.result_type
           FROM matches m
           LEFT JOIN teams ta ON m.team_a_id = ta.id
           LEFT JOIN teams tb ON m.team_b_id = tb.id
           LEFT JOIN teams tw ON m.winner_id = tw.id
           LEFT JOIN venues v ON m.venue_id = v.id
           LEFT JOIN competitions c ON m.competition_id = c.id
           LEFT JOIN seasons s ON m.season_id = s.id
           WHERE (m.team_a_id = :tid OR m.team_b_id = :tid) AND m.format = :fmt
             {official_match_clause(conn)}
           ORDER BY m.match_date DESC LIMIT :limit""",
        {"tid": team_id, "fmt": fmt, "limit": limit},
    )


# ============================================================
# COMPETITION ANALYTICS
# ============================================================


def competition_summary(conn, competition_id: str) -> dict:
    """Get competition summary with seasons and match counts."""
    comp = _query(
        conn,
        """SELECT id, name, short_name, format, competition_type, governing_body
           FROM competitions WHERE id = :cid""",
        {"cid": competition_id},
    )
    if not comp:
        return {}
    seasons = _query(
        conn,
        f"""SELECT s.id, s.name, s.start_date, s.end_date,
                  COUNT(m.id) as matches
           FROM seasons s
           LEFT JOIN matches m ON m.season_id = s.id{official_match_clause(conn)}
           WHERE s.competition_id = :cid
           GROUP BY s.id, s.name, s.start_date, s.end_date
           ORDER BY s.name DESC""",
        {"cid": competition_id},
    )
    return {**comp[0], "seasons": seasons}


def competition_season_matches(
    conn, season_id: str, limit: int = 50, offset: int = 0
) -> dict:
    """Get matches in a specific season."""
    matches = _query(
        conn,
        f"""SELECT m.id, m.match_date, m.format,
                  ta.canonical_name as team_a, tb.canonical_name as team_b,
                  tw.canonical_name as winner, v.name as venue,
                  m.win_margin, m.win_type, m.result_type
           FROM matches m
           LEFT JOIN teams ta ON m.team_a_id = ta.id
           LEFT JOIN teams tb ON m.team_b_id = tb.id
           LEFT JOIN teams tw ON m.winner_id = tw.id
           LEFT JOIN venues v ON m.venue_id = v.id
           WHERE m.season_id = :sid{official_match_clause(conn)}
           ORDER BY m.match_date
           LIMIT :limit OFFSET :offset""",
        {"sid": season_id, "limit": limit, "offset": offset},
    )
    total = _scalar(
        conn,
        f"SELECT COUNT(*) FROM matches m WHERE m.season_id = :sid{official_match_clause(conn)}",
        {"sid": season_id},
    )
    return {"matches": matches, "total": total}


# ============================================================
# VENUE ANALYTICS
# ============================================================


def venue_by_format(conn, venue_id: str) -> list[dict]:
    """Get venue statistics by format."""
    from backend.services.classified_venue_stats import venue_stats_source
    classified_ctes, stats_source = venue_stats_source(conn, venue_id)
    return _query(
        conn,
        f"""{'WITH ' + classified_ctes if classified_ctes else ''}
           SELECT format, total_matches, avg_first_innings_score,
                  avg_second_innings_score, highest_total, lowest_total,
                  chasing_win_pct, pace_wickets_pct, spin_wickets_pct
           FROM {stats_source}
           WHERE venue_id = :vid ORDER BY total_matches DESC""",
        {"vid": venue_id},
    )


def venue_team_performance(conn, venue_id: str, fmt: str) -> list[dict]:
    """Get team performance at a venue."""
    return _query(
        conn,
        f"""SELECT t.canonical_name as team,
                  COUNT(*) as matches,
                  SUM(CASE WHEN m.winner_id = t.id THEN 1 ELSE 0 END) as wins
           FROM matches m
           JOIN venues v ON m.venue_id = v.id
           JOIN teams t ON (m.team_a_id = t.id OR m.team_b_id = t.id)
           WHERE m.venue_id = :vid AND m.format = :fmt{official_match_clause(conn)}
           GROUP BY t.canonical_name ORDER BY wins DESC""",
        {"vid": venue_id, "fmt": fmt},
    )


def venue_player_performance(conn, venue_id: str, fmt: str, limit: int = 20) -> list[dict]:
    """Get top player performances at a venue."""
    return _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, True, selected_venue=True)}
           SELECT p.id AS player_id,COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) as player,
                  SUM(mbs.runs) as total_runs,
                  COUNT(DISTINCT mbs.match_id) as matches,
                  COUNT(*) as innings
           FROM player_cards mbs
           JOIN matches m ON mbs.match_id = m.id
           JOIN players p ON mbs.canonical_player_id = p.id
           WHERE m.venue_id = :vid AND m.format = :fmt
           GROUP BY p.id,p.full_name,p.canonical_name
           ORDER BY total_runs DESC LIMIT :limit""",
        {"vid": venue_id, "fmt": fmt, "limit": limit},
    )


# ============================================================
# MATCH ANALYTICS
# ============================================================


def match_detail(conn, match_id: str) -> dict:
    """Get complete match detail with scorecards."""
    match = _query(
        conn,
        """SELECT m.id, m.match_date, m.format, m.win_margin, m.win_type,
                  m.result_type, m.toss_decision, m.total_innings,
                  ta.canonical_name as team_a, tb.canonical_name as team_b,
                  tw.canonical_name as winner, v.name as venue, v.city,
                  c.name as competition, s.name as season
           FROM matches m
           LEFT JOIN teams ta ON m.team_a_id = ta.id
           LEFT JOIN teams tb ON m.team_b_id = tb.id
           LEFT JOIN teams tw ON m.winner_id = tw.id
           LEFT JOIN venues v ON m.venue_id = v.id
           LEFT JOIN competitions c ON m.competition_id = c.id
           LEFT JOIN seasons s ON m.season_id = s.id
           WHERE m.id = :mid""",
        {"mid": match_id},
    )
    if not match:
        return {}

    innings = _query(
        conn,
        """SELECT i.id, i.innings_number, i.batting_team_id AS team_id,
                  bt.canonical_name as batting_team,
                  bw.canonical_name as bowling_team,
                  i.total_runs, i.total_wickets, i.total_overs,
                  i.declared, i.all_out, i.follow_on
           FROM innings i
           JOIN teams bt ON i.batting_team_id = bt.id
           JOIN teams bw ON i.bowling_team_id = bw.id
           WHERE i.match_id = :mid
           ORDER BY i.innings_number""",
        {"mid": match_id},
    )

    batting = _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, True, selected_match=True)}
           SELECT mbs.innings_id, i.innings_number,
                  p.id AS player_id,mbs.player_id AS source_player_id,
                  COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) as player_name,
                  bt.canonical_name as team,
                  mbs.runs, mbs.balls, mbs.fours, mbs.sixes,
                  mbs.strike_rate, mbs.is_not_out, mbs.dismissal_type,
                  COALESCE(NULLIF(TRIM(dp.full_name),''),dp.canonical_name) AS dismissal_bowler,
                  COALESCE(NULLIF(TRIM(fp.full_name),''),fp.canonical_name) AS dismissal_fielder,
                  COALESCE(mbs.batting_position, 999) AS batting_position
           FROM player_cards mbs
           JOIN innings i ON mbs.innings_id = i.id
           JOIN players p ON mbs.canonical_player_id = p.id
           JOIN teams bt ON mbs.batting_team_id = bt.id
           LEFT JOIN player_identity_map dm ON dm.player_id=mbs.bowler_id
           LEFT JOIN player_identity_map fm ON fm.player_id=mbs.fielder_id
           LEFT JOIN players dp ON dm.canonical_player_id = dp.id
           LEFT JOIN players fp ON fm.canonical_player_id = fp.id
           WHERE mbs.match_id = :mid
           ORDER BY i.innings_number, batting_position, p.canonical_name""",
        {"mid": match_id},
    )

    bowling = _query(
        conn,
        f"""WITH {_compact_card_ctes(conn, False, selected_match=True)}
           SELECT mbs.innings_id, i.innings_number,
                  p.id AS player_id,mbs.player_id AS source_player_id,
                  COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) as player_name,
                  bw.canonical_name as team,
                  mbs.overs, mbs.balls_bowled, mbs.maidens, mbs.runs_conceded,
                  mbs.wickets, mbs.economy, mbs.wides, mbs.noballs,
                  COALESCE(mbs.bowling_position, 999) AS bowling_position
           FROM player_cards mbs
           JOIN innings i ON mbs.innings_id = i.id
           JOIN players p ON mbs.canonical_player_id = p.id
           JOIN teams bw ON mbs.bowling_team_id = bw.id
           WHERE mbs.match_id = :mid
           ORDER BY i.innings_number, bowling_position, p.canonical_name""",
        {"mid": match_id},
    )

    def dismissal_text(row: dict) -> str:
        if row.get("is_not_out"):
            return "not out"
        kind = str(row.get("dismissal_type") or "out").replace("_", " ").lower()
        bowler = row.get("dismissal_bowler")
        fielder = row.get("dismissal_fielder")
        if kind == "caught":
            return " ".join(part for part in (f"c {fielder}" if fielder else "c", f"b {bowler}" if bowler else None) if part)
        if kind in {"caught and bowled", "caught & bowled"}:
            return f"c & b {bowler}" if bowler else "caught & bowled"
        if kind == "bowled":
            return f"b {bowler}" if bowler else "bowled"
        if kind == "lbw":
            return f"lbw b {bowler}" if bowler else "lbw"
        if kind == "stumped":
            return " ".join(part for part in (f"st {fielder}" if fielder else "stumped", f"b {bowler}" if bowler else None) if part)
        if kind == "run out":
            return f"run out ({fielder})" if fielder else "run out"
        return f"{kind} b {bowler}" if bowler else kind

    batting_by_innings: dict[int, list[dict]] = {}
    for row in batting:
        batting_by_innings.setdefault(row["innings_number"], []).append({
            "player_id": str(row["player_id"]) if row.get("player_id") else None,
            "source_player_id": str(row["source_player_id"]) if row.get("source_player_id") else None,
            "player_name": row["player_name"],
            "runs": row["runs"],
            "balls": row["balls"],
            "fours": row["fours"],
            "sixes": row["sixes"],
            "strike_rate": row["strike_rate"],
            "dismissal": dismissal_text(row),
        })

    bowling_by_innings: dict[int, list[dict]] = {}
    for row in bowling:
        bowling_by_innings.setdefault(row["innings_number"], []).append({
            "player_id": str(row["player_id"]) if row.get("player_id") else None,
            "source_player_id": str(row["source_player_id"]) if row.get("source_player_id") else None,
            "player_name": row["player_name"],
            "overs": row["overs"],
            "balls_bowled": row["balls_bowled"],
            "maidens": row["maidens"],
            "runs": row["runs_conceded"],
            "wickets": row["wickets"],
            "economy": row["economy"],
            "wides": row["wides"],
            "noballs": row["noballs"],
        })

    api_innings = []
    for row in innings:
        number = row["innings_number"]
        batters = batting_by_innings.get(number, [])
        batter_runs = sum(player.get("runs") or 0 for player in batters)
        api_innings.append({
            "innings_number": number,
            "team": row["batting_team"],
            # Keep the original field names for older API consumers while the
            # nested scorecard contract uses the shorter UI-facing aliases.
            "batting_team": row["batting_team"],
            "team_id": str(row["team_id"]) if row.get("team_id") else None,
            "bowling_team": row["bowling_team"],
            "runs": row["total_runs"],
            "total_runs": row["total_runs"],
            "wickets": row["total_wickets"],
            "total_wickets": row["total_wickets"],
            "overs": row["total_overs"],
            "total_overs": row["total_overs"],
            "extras": max((row.get("total_runs") or 0) - batter_runs, 0),
            "declared": bool(row.get("declared")),
            "all_out": bool(row.get("all_out")),
            "follow_on": bool(row.get("follow_on")),
            "batting": batters,
            "bowling": bowling_by_innings.get(number, []),
        })

    result = match[0]
    result["id"] = str(result["id"])
    result["match_id"] = result["id"]
    if result.get("result_type") == "draw":
        result["result"] = "Draw"
    elif result.get("result_type") == "tie":
        result["result"] = "Tie"
    elif result.get("result_type") in {"no_result", "abandoned"}:
        result["result"] = "No result" if result["result_type"] == "no_result" else "Abandoned"
    elif result.get("winner"):
        margin = f" by {result['win_margin']} {result['win_type']}" if result.get("win_margin") is not None and result.get("win_type") else ""
        result["result"] = f"{result['winner']} won{margin}"
    else:
        result["result"] = "Result unavailable"
    result["innings"] = api_innings
    # Backward-compatible flattened views retained for analytics clients that
    # predate the per-innings scorecard response used by the frontend.
    result["batting"] = batting
    result["bowling"] = bowling
    review = match_classification_review(conn, match_id)
    if review:
        result.update(original_format=result["format"], scope_note=review["message"],
                      classification_scope=review["scope"], classification_review=review)
    return result


# ============================================================
# TIME-SERIES
# ============================================================


def player_career_progression(conn, player_id: str, fmt: str) -> list[dict]:
    """Get cumulative career progression by year."""
    yearly = player_by_year(conn, player_id, fmt, batting=True)
    cumulative = []
    runs_total = 0
    matches_total = 0
    for row in yearly:
        runs_total += row["runs"]
        matches_total += row["matches"]
        cumulative.append({
            "year": row["year"],
            "year_runs": row["runs"],
            "year_matches": row["matches"],
            "cumulative_runs": runs_total,
            "cumulative_matches": matches_total,
        })
    return cumulative


def team_year_trend(conn, team_id: str, fmt: str) -> list[dict]:
    """Get team win-rate trend by year."""
    yearly = team_by_year(conn, team_id, fmt)
    return [
        {
            "year": r["year"],
            "matches": r["matches"],
            "wins": r["wins"],
            "win_rate": round(r["wins"] / r["matches"] * 100, 1)
            if r["matches"] > 0
            else 0,
        }
        for r in yearly
    ]


# ============================================================
# DATA COMPLETENESS
# ============================================================


def data_completeness(conn) -> dict:
    """Measure coverage of key dimensions."""
    total = _scalar(conn, "SELECT COUNT(*) FROM matches")
    return {
        "total_matches": total,
        "competition_coverage": {
            "with_competition": _scalar(
                conn,
                "SELECT COUNT(*) FROM matches WHERE competition_id IS NOT NULL",
            ),
            "without_competition": _scalar(
                conn,
                "SELECT COUNT(*) FROM matches WHERE competition_id IS NULL",
            ),
        },
        "season_coverage": {
            "with_season": _scalar(
                conn, "SELECT COUNT(*) FROM matches WHERE season_id IS NOT NULL"
            ),
        },
        "venue_coverage": {
            "with_venue": _scalar(
                conn, "SELECT COUNT(*) FROM matches WHERE venue_id IS NOT NULL"
            ),
        },
        "by_format": {
            fmt: _scalar(
                conn,
                "SELECT COUNT(*) FROM matches WHERE format = :f",
                {"f": fmt},
            )
            for fmt in ["T20", "T20I", "ODI", "Test"]
        },
    }


# ============================================================
# PERFORMANCE PROFILING
# ============================================================


def profile_query(conn, func, *args, **kwargs) -> dict:
    """Profile a query function and return timing + result."""
    start = time.time()
    result = func(conn, *args, **kwargs)
    elapsed = round((time.time() - start) * 1000, 1)
    return {"result": result, "query_time_ms": elapsed}
