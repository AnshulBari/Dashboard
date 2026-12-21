"""
Player API Routes
=================

Endpoints for player intelligence data.
Serves career aggregates and date-bounded completed-scorecard statistics.

Handlers use regular ``def`` so FastAPI runs synchronous database work in its
worker pool rather than blocking the event loop for concurrent requests.
"""

from datetime import date

from fastapi import APIRouter, Query, HTTPException, Depends
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

from backend.services.player_statistics import compact_player_record, player_population, window_bounds
from backend.services.player_impact import score_population
from backend.services.player_profiles import role_label
from backend.utils.database import get_db
from backend.utils.player_images import get_player_image_url
from backend.utils.player_names import attach_player_full_name, player_display_name
from backend.utils.stat_invariants import safe_not_outs_sql, sanitize_stat_record
from backend.utils.validation import (
    format_scope_clause,
    validate_sort_order,
    validate_uuid,
)

router = APIRouter()


def _row_to_dict(row) -> dict:
    """Convert a SQLAlchemy Row to a dict."""
    if row is None:
        return None
    return sanitize_stat_record(dict(row._mapping))


SAFE_NOT_OUTS_SQL = safe_not_outs_sql()


def _compact_player_list(result: dict, compact: bool) -> dict:
    """Omit verbose score explanations from cards; profiles retain the full model.

    Keep every statistic and list metadata unchanged. Copy each record so this
    presentation option cannot mutate the shared population cache.
    """
    if compact is not True:
        return result
    return {**result, "players": [compact_player_record(player) for player in result["players"]]}


def _season_impact_scores(rows: list[dict]) -> None:
    """Use the same model, scoped to one IPL edition rather than 18 months."""
    for row in rows:
        row.update(format="T20", runs=row.get("career_runs", 0), wickets=row.get("career_wickets", 0))
    score_population(rows, context="season")
    for row in rows:
        row["impact_context"] = "season"
        row["impact_details"]["description"] = "Impact from this IPL edition only: contribution, format-relative efficiency and sample confidence."


def _competition_season_players(
    db: Session, competition: str, season: str | None, sort_by: str,
    sort_order: str, limit: int, offset: int, search: str | None = None,
) -> dict:
    competition_value = "Indian Premier League" if competition.strip().casefold() == "ipl" else competition.strip()
    params = {"competition": competition_value, "today": date.today().isoformat()}
    season_filter = ""
    if season and season.strip().casefold() != "latest":
        params["season"] = season.strip()
        season_filter = "AND (CAST(s.id AS TEXT) = :season OR s.name = :season)"
    selected = db.execute(text(f"""
        SELECT s.id, s.name, s.start_date, s.end_date,
               c.id AS competition_id, c.name AS competition_name,
               COUNT(m.id) AS matches, MAX(m.match_date) AS last_match_date
        FROM seasons s
        JOIN competitions c ON c.id = s.competition_id
        LEFT JOIN matches m ON m.season_id = s.id
          AND m.match_date <= :today AND COALESCE(m.is_live, false) = false
        WHERE (LOWER(c.name) = LOWER(:competition) OR CAST(c.id AS TEXT) = :competition)
          {season_filter}
        GROUP BY s.id, s.name, s.start_date, s.end_date, c.id, c.name
        HAVING COUNT(m.id) > 0
        ORDER BY MAX(m.match_date) DESC, s.end_date DESC, s.start_date DESC, s.name DESC
        LIMIT 1
    """), params).fetchone()
    if not selected:
        raise HTTPException(status_code=404, detail="Competition season not found")

    rows = db.execute(text("""
        WITH appearances AS (
            SELECT b.player_id, b.batting_team_id AS team_id, b.match_id, m.match_date
            FROM match_batting_summary b JOIN matches m ON m.id = b.match_id
            WHERE m.season_id = :season_id
            UNION
            SELECT b.player_id, b.bowling_team_id AS team_id, b.match_id, m.match_date
            FROM match_bowling_summary b JOIN matches m ON m.id = b.match_id
            WHERE m.season_id = :season_id
        ), team_activity AS (
            SELECT player_id, team_id, COUNT(DISTINCT match_id) AS matches,
                   MAX(match_date) AS last_match_date
            FROM appearances GROUP BY player_id, team_id
        ), ranked_team AS (
            SELECT player_id, team_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY player_id
                       ORDER BY matches DESC, last_match_date DESC, team_id
                   ) AS team_rank
            FROM team_activity
        )
        SELECT p.id, p.canonical_name AS name, p.full_name, p.role, p.country,
               t.canonical_name AS team_name,
               sp.matches, sp.batting_innings, sp.bowling_innings,
               sp.runs AS career_runs, sp.wickets AS career_wickets,
               ROUND(1.0 * sp.runs / NULLIF(sp.batting_innings - sp.not_outs, 0), 2) AS batting_average,
               ROUND(100.0 * sp.runs / NULLIF(sp.balls_faced, 0), 2) AS strike_rate,
               ROUND(6.0 * sp.runs_conceded / NULLIF(sp.balls_bowled, 0), 2) AS economy,
               sp.balls_bowled, sp.balls_faced, sp.not_outs, sp.runs_conceded
        FROM season_player_stats sp
        JOIN players p ON p.id = sp.player_id
        LEFT JOIN ranked_team rt ON rt.player_id = sp.player_id AND rt.team_rank = 1
        LEFT JOIN teams t ON t.id = rt.team_id
        WHERE sp.season_id = :season_id
          AND (sp.batting_innings > 0 OR sp.bowling_innings > 0)
    """), {"season_id": str(selected.id)}).fetchall()
    players = [sanitize_stat_record(dict(row._mapping)) for row in rows]
    for player in players:
        attach_player_full_name(player)
        player["id"] = str(player["id"])
    _season_impact_scores(players)
    # Score the complete edition before searching, so filtering cannot change
    # a player's season impact. Filter before sorting/pagination, not afterwards.
    players = _filter_player_search(db, players, search)

    sort_keys = {
        "impact_score": "impact_score", "name": "name", "runs": "career_runs",
        "career_runs": "career_runs", "wickets": "career_wickets",
        "career_wickets": "career_wickets", "batting_average": "batting_average",
        "strike_rate": "strike_rate",
    }
    sort_key = sort_keys.get(sort_by, "impact_score")
    descending = validate_sort_order(sort_order) == "DESC"
    rated = [row for row in players if row.get(sort_key) is not None]
    unrated = [row for row in players if row.get(sort_key) is None]
    rated.sort(key=lambda row: (row[sort_key], row["id"]), reverse=descending)
    players = rated + unrated
    total = len(players)
    players = players[offset:offset + limit]
    for player in players:
        player["image_url"] = get_player_image_url(
            player.get("name"), player.get("full_name"), player["id"]
        )
        for internal in ("matches", "batting_innings", "bowling_innings", "economy", "balls_bowled"):
            player.pop(internal, None)

    season_data = dict(selected._mapping)
    for key in ("id", "competition_id"):
        season_data[key] = str(season_data[key])
    return {
        "players": players, "total": total, "limit": limit, "offset": offset,
        "format": "T20", "impact_context": "season", "competition": {
            "id": season_data.pop("competition_id"),
            "name": season_data.pop("competition_name"),
        }, "season": season_data,
    }


def _filter_player_search(db: Session, players: list[dict], search: str | None) -> list[dict]:
    term = search.strip().casefold() if isinstance(search, str) else ""
    if not term:
        return players
    alias_ids = {str(row[0]) for row in db.execute(text(
        "SELECT DISTINCT player_id FROM player_name_mappings WHERE LOWER(name_variant) LIKE :search"
    ), {"search": f"%{term}%"}).fetchall()}
    return [player for player in players if term in (player.get("name") or "").casefold()
            or term in (player.get("full_name") or "").casefold() or player["id"] in alias_ids]


def _player_display_team(db: Session, player_id: str, scope: str, fallback: str | None) -> str | None:
    """Choose a national team for international views and a franchise for T20.

    ``players.team_id`` is only a canonical fallback: historical ingestion can
    encounter a short-lived franchise first. Affiliations and match activity
    provide the format-aware answer shown on the profile.
    """
    if scope == "T20":
        row = db.execute(
            text("""
                WITH appearances AS (
                    SELECT i.batting_team_id AS team_id, d.match_id
                    FROM deliveries d
                    JOIN innings i ON i.id = d.innings_id
                    WHERE d.striker_id = :pid OR d.non_striker_id = :pid
                       OR d.dismissed_player_id = :pid
                    UNION
                    SELECT i.bowling_team_id AS team_id, d.match_id
                    FROM deliveries d
                    JOIN innings i ON i.id = d.innings_id
                    WHERE d.bowler_id = :pid OR d.fielder_id = :pid
                ),
                activity AS (
                    SELECT a.team_id, COUNT(DISTINCT a.match_id) AS match_count,
                           MAX(m.match_date) AS last_match
                    FROM appearances a
                    JOIN matches m ON m.id = a.match_id
                    WHERE m.format = 'T20'
                    GROUP BY a.team_id
                )
                SELECT t.canonical_name
                FROM player_team_affiliations pta
                JOIN teams t ON t.id = pta.team_id
                LEFT JOIN activity ON activity.team_id = pta.team_id
                WHERE pta.player_id = :pid AND pta.format = 'T20'
                ORDER BY CASE WHEN activity.last_match IS NULL THEN 1 ELSE 0 END,
                         activity.last_match DESC, activity.match_count DESC,
                         t.canonical_name
                LIMIT 1
            """),
            {"pid": player_id},
        ).fetchone()
    else:
        row = db.execute(
            text("""
                SELECT t.canonical_name,
                       COUNT(DISTINCT pta.format) AS format_count,
                       SUM(CASE WHEN pta.format = :scope THEN 1 ELSE 0 END) AS exact_scope
                FROM player_team_affiliations pta
                JOIN teams t ON t.id = pta.team_id
                WHERE pta.player_id = :pid
                  AND pta.format IN ('T20I', 'ODI', 'Test')
                GROUP BY t.id, t.canonical_name
                ORDER BY exact_scope DESC, format_count DESC, t.canonical_name
                LIMIT 1
            """),
            {"pid": player_id, "scope": scope},
        ).fetchone()

    return row[0] if row else fallback


@router.get("/")
def list_players(
    format: Optional[str] = Query(None, description="Filter by format (T20I, ODI, Test)"),
    role: Optional[str] = Query(None, description="Filter by role"),
    country: Optional[str] = Query(None, description="Filter by country"),
    search: Optional[str] = Query(
        None,
        min_length=1,
        max_length=100,
        description="Search canonical or full player name",
    ),
    sort_by: str = Query("impact_score", description="Sort field"),
    sort_order: str = Query("desc", description="Sort order (asc/desc)"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    full_members_only: bool = Query(False, description="Restrict to the 12 ICC Full Members"),
    recent_only: bool = Query(False, description="Calculate all statistics and impact from the rolling 18-month window"),
    competition: Optional[str] = Query(None, description="Competition name or ID"),
    season: Optional[str] = Query(None, description="Season name, ID, or latest"),
    compact: bool = Query(False, description="Omit detailed impact model breakdowns from list cards"),
    db: Session = Depends(get_db),
):
    """
    List players with optional filtering and sorting.

    Returns player summary including Impact Score and batting/bowling stats.
    """
    if isinstance(competition, str) and competition.strip():
        return _compact_player_list(_competition_season_players(
            db, competition, season if isinstance(season, str) else None,
            sort_by, sort_order, limit, offset, search=search if isinstance(search, str) else None,
        ), compact)

    target_format, _, _ = format_scope_clause("format", format)
    options = {"compact": True} if compact is True else {}
    players = player_population(db, target_format, recent_only is True, full_members_only is True, **options)
    if isinstance(role, str) and role:
        players = [p for p in players if p.get("role") == role]
    if isinstance(country, str) and country:
        players = [p for p in players if p.get("country") == country]
    players = _filter_player_search(db, players, search)
    keys = {"runs": "career_runs", "wickets": "career_wickets", "name": "name", "impact_score": "impact_score",
            "career_runs": "career_runs", "career_wickets": "career_wickets", "batting_average": "batting_average", "strike_rate": "strike_rate"}
    sort_key = keys.get(sort_by, "impact_score")
    order = validate_sort_order(sort_order)
    available = [p for p in players if p.get(sort_key) is not None]
    missing = [p for p in players if p.get(sort_key) is None]
    available.sort(key=lambda p: (p[sort_key], p["id"]), reverse=order == "DESC")
    players = available + missing
    total = len(players)
    selected = players[offset:offset + limit]
    for p in selected:
        p["image_url"] = get_player_image_url(p.get("name"), p.get("full_name"), p["id"])
    return _compact_player_list({"players": selected, "total": total, "format": target_format, "limit": limit, "offset": offset,
            "impact_context": "recent" if recent_only is True else "career",
            "window": window_bounds() if recent_only is True else None}, compact)


@router.get("/{player_id}")
def get_player(player_id: str, format: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """
    Get detailed player information.
    """
    validate_uuid(player_id, "player_id")

    target_format, batting_filter, params = format_scope_clause("format", format)
    _, bowling_filter, bowling_params = format_scope_clause("format", format)
    params.update(bowling_params)
    params["pid"] = player_id

    row = db.execute(
        text(f"""
            WITH pbs AS (
                SELECT player_id,
                    SUM(matches) AS matches, SUM(innings) AS innings, {SAFE_NOT_OUTS_SQL} AS not_outs,
                    SUM(runs) AS runs, MAX(highest_score) AS highest_score,
                    ROUND(1.0 * SUM(runs) / NULLIF(SUM(innings) - ({SAFE_NOT_OUTS_SQL}), 0), 2) AS batting_average,
                    ROUND(100.0 * SUM(runs) / NULLIF(SUM(balls_faced), 0), 2) AS strike_rate,
                    SUM(balls_faced) AS balls_faced, SUM(fours) AS fours, SUM(sixes) AS sixes,
                    SUM(fifties) AS fifties, SUM(hundreds) AS hundreds,
                    ROUND(100.0 * (SUM(fours) * 4 + SUM(sixes) * 6) / NULLIF(SUM(runs), 0), 2) AS boundary_pct,
                    ROUND(SUM(dot_ball_pct * balls_faced) / NULLIF(SUM(balls_faced), 0), 2) AS dot_ball_pct,
                    SUM(powerplay_runs) AS powerplay_runs,
                    ROUND(SUM(powerplay_strike_rate * powerplay_runs) / NULLIF(SUM(powerplay_runs), 0), 2) AS powerplay_strike_rate,
                    SUM(middle_runs) AS middle_runs,
                    ROUND(SUM(middle_strike_rate * middle_runs) / NULLIF(SUM(middle_runs), 0), 2) AS middle_strike_rate,
                    SUM(death_runs) AS death_runs,
                    ROUND(SUM(death_strike_rate * death_runs) / NULLIF(SUM(death_runs), 0), 2) AS death_strike_rate
                FROM player_batting_stats
                WHERE {batting_filter} AND period = 'career'
                GROUP BY player_id
            )
            SELECT
                p.id, p.canonical_name AS name, p.full_name, p.role, p.country,
                p.batting_style, p.bowling_style, p.bowling_type, p.icc_id,
                t.canonical_name AS team_name,
                pbs.matches, pbs.innings, pbs.runs, pbs.batting_average, pbs.strike_rate,
                pbs.highest_score, pbs.fours, pbs.sixes, pbs.fifties, pbs.hundreds,
                pbs.balls_faced, pbs.not_outs, pbs.boundary_pct, pbs.dot_ball_pct,
                pbs.powerplay_runs, pbs.powerplay_strike_rate,
                pbs.middle_runs, pbs.middle_strike_rate,
                pbs.death_runs, pbs.death_strike_rate
            FROM players p
            LEFT JOIN teams t ON p.team_id = t.id
            LEFT JOIN pbs ON p.id = pbs.player_id
            WHERE p.id = :pid
        """),
        params
    ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Player not found")

    d = _row_to_dict(row)
    d["id"] = str(d["id"])
    d["format"] = target_format
    d["role_label"] = role_label(d.get("role"))
    d["profile_source_url"] = (
        f"https://www.icc-cricket.com/rankings/{d['icc_id']}/player"
        if str(d.get("icc_id") or "").isdigit() else None
    )
    impact_row = next(iter(player_population(db, target_format, player_id=player_id)), None)
    d["impact_score"] = impact_row["impact_score"] if impact_row else None
    d["impact_context"] = "career"
    d["impact_details"] = impact_row["impact_details"] if impact_row else {"description": "Insufficient catalog evidence to calculate career impact."}
    d["team_name"] = _player_display_team(db, player_id, target_format, d.get("team_name"))
    attach_player_full_name(d)
    d["image_url"] = get_player_image_url(d.get("name"), d.get("full_name"), d.get("id"))

    # Get bowling stats if applicable
    bowling = db.execute(
        text(f"""
            SELECT SUM(matches) AS matches, SUM(innings) AS innings,
                   ROUND(SUM(balls_bowled) / 6.0, 1) AS overs,
                   SUM(balls_bowled) AS balls_bowled, SUM(wickets) AS wickets,
                   SUM(runs_conceded) AS runs_conceded,
                   ROUND(1.0 * SUM(runs_conceded) / NULLIF(SUM(wickets), 0), 2) AS bowling_average,
                   ROUND(1.0 * SUM(balls_bowled) / NULLIF(SUM(wickets), 0), 2) AS strike_rate,
                   ROUND(6.0 * SUM(runs_conceded) / NULLIF(SUM(balls_bowled), 0), 2) AS economy,
                   ROUND(SUM(dot_ball_pct * balls_bowled) / NULLIF(SUM(balls_bowled), 0), 2) AS dot_ball_pct
            FROM player_bowling_stats
            WHERE player_id = :pid AND {bowling_filter} AND period = 'career'
            GROUP BY player_id
        """),
        params
    ).fetchone()

    if bowling:
        d["bowling"] = _row_to_dict(bowling)

    return d


@router.get("/{player_id}/impact")
def get_player_impact(player_id: str, format: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """Explain the same career Impact Score served by the profile and list."""
    validate_uuid(player_id, "player_id")
    target_format, _, _ = format_scope_clause("format", format)
    row = next(iter(player_population(db, target_format, player_id=player_id)), None)
    if not row:
        raise HTTPException(status_code=404, detail="Impact data not found")
    return {"player_id": player_id, "format": target_format,
            "impact_score": row["impact_score"], "impact_context": "career",
            "components": row["impact_details"], "impact_details": row["impact_details"]}


@router.get("/{player_id}/batting")
def get_player_batting(
    player_id: str,
    format: Optional[str] = Query(None),
    period: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Get detailed batting statistics for a player."""
    validate_uuid(player_id, "player_id")
    target_format, batting_filter, params = format_scope_clause("format", format)
    target_period = period or "career"
    params.update({"pid": player_id, "period": target_period})

    row = db.execute(
        text(f"""
            SELECT player_id, :scope AS format, :period AS period,
                   SUM(matches) AS matches, SUM(innings) AS innings, {SAFE_NOT_OUTS_SQL} AS not_outs,
                   SUM(runs) AS runs, MAX(highest_score) AS highest_score,
                   ROUND(1.0 * SUM(runs) / NULLIF(SUM(innings) - ({SAFE_NOT_OUTS_SQL}), 0), 2) AS batting_average,
                   ROUND(100.0 * SUM(runs) / NULLIF(SUM(balls_faced), 0), 2) AS strike_rate,
                   SUM(balls_faced) AS balls_faced, SUM(fours) AS fours, SUM(sixes) AS sixes,
                   ROUND(100.0 * (SUM(fours) * 4 + SUM(sixes) * 6) / NULLIF(SUM(runs), 0), 2) AS boundary_pct,
                   ROUND(SUM(dot_ball_pct * balls_faced) / NULLIF(SUM(balls_faced), 0), 2) AS dot_ball_pct,
                   SUM(fifties) AS fifties, SUM(hundreds) AS hundreds,
                   ROUND(AVG(consistency_score), 2) AS consistency_score,
                   SUM(powerplay_runs) AS powerplay_runs,
                   ROUND(SUM(powerplay_strike_rate * powerplay_runs) / NULLIF(SUM(powerplay_runs), 0), 2) AS powerplay_strike_rate,
                   SUM(middle_runs) AS middle_runs,
                   ROUND(SUM(middle_strike_rate * middle_runs) / NULLIF(SUM(middle_runs), 0), 2) AS middle_strike_rate,
                   SUM(death_runs) AS death_runs,
                   ROUND(SUM(death_strike_rate * death_runs) / NULLIF(SUM(death_runs), 0), 2) AS death_strike_rate,
                   SUM(chasing_runs) AS chasing_runs,
                   ROUND(SUM(chasing_strike_rate * chasing_runs) / NULLIF(SUM(chasing_runs), 0), 2) AS chasing_strike_rate,
                   SUM(first_innings_runs) AS first_innings_runs,
                   ROUND(SUM(first_innings_strike_rate * first_innings_runs) / NULLIF(SUM(first_innings_runs), 0), 2) AS first_innings_strike_rate
            FROM player_batting_stats
            WHERE player_id = :pid AND {batting_filter} AND period = :period
            GROUP BY player_id
        """),
        {**params, "scope": target_format}
    ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Batting stats not found")

    return _row_to_dict(row)


@router.get("/{player_id}/bowling")
def get_player_bowling(
    player_id: str,
    format: Optional[str] = Query(None),
    period: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Get detailed bowling statistics for a player."""
    validate_uuid(player_id, "player_id")
    target_format, bowling_filter, params = format_scope_clause("format", format)
    target_period = period or "career"
    params.update({"pid": player_id, "period": target_period})

    row = db.execute(
        text(f"""
            SELECT player_id, :scope AS format, :period AS period,
                   SUM(matches) AS matches, SUM(innings) AS innings,
                   ROUND(SUM(balls_bowled) / 6.0, 1) AS overs,
                   SUM(balls_bowled) AS balls_bowled,
                   SUM(wickets) AS wickets, SUM(runs_conceded) AS runs_conceded,
                   ROUND(1.0 * SUM(runs_conceded) / NULLIF(SUM(wickets), 0), 2) AS bowling_average,
                   ROUND(1.0 * SUM(balls_bowled) / NULLIF(SUM(wickets), 0), 2) AS strike_rate,
                   ROUND(6.0 * SUM(runs_conceded) / NULLIF(SUM(balls_bowled), 0), 2) AS economy,
                   ROUND(SUM(dot_ball_pct * balls_bowled) / NULLIF(SUM(balls_bowled), 0), 2) AS dot_ball_pct,
                   ROUND(SUM(boundary_conceded_pct * balls_bowled) / NULLIF(SUM(balls_bowled), 0), 2) AS boundary_conceded_pct,
                   SUM(powerplay_overs) AS powerplay_overs, SUM(powerplay_wickets) AS powerplay_wickets,
                   ROUND(AVG(powerplay_economy), 2) AS powerplay_economy,
                   SUM(middle_overs) AS middle_overs, SUM(middle_wickets) AS middle_wickets,
                   ROUND(AVG(middle_economy), 2) AS middle_economy,
                   SUM(death_overs) AS death_overs, SUM(death_wickets) AS death_wickets,
                   ROUND(AVG(death_economy), 2) AS death_economy
            FROM player_bowling_stats
            WHERE player_id = :pid AND {bowling_filter} AND period = :period
            GROUP BY player_id
        """),
        {**params, "scope": target_format}
    ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Bowling stats not found")

    return _row_to_dict(row)


@router.get("/{player_id}/matchups")
def get_player_matchups(
    player_id: str,
    type: str = Query("batting", description="Matchup type: batting or bowling"),
    format: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Get player matchup data against specific opponents."""
    validate_uuid(player_id, "player_id")
    target_format, matchup_filter, params = format_scope_clause("bbm.format", format)
    params["pid"] = player_id

    if type not in {"batting", "bowling"}:
        raise HTTPException(
            status_code=400, detail="Invalid matchup type. Must be batting or bowling"
        )

    if type == "batting":
        rows = db.execute(
            text(f"""
                SELECT
                    bbm.bowler_id AS opponent_id,
                    COALESCE(NULLIF(TRIM(p.full_name), ''), p.canonical_name) AS opponent_name,
                    SUM(bbm.total_balls) AS total_balls, SUM(bbm.total_runs) AS total_runs,
                    SUM(bbm.total_wickets) AS total_wickets,
                    ROUND(100.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_balls), 0), 2) AS strike_rate,
                    ROUND(1.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_wickets), 0), 2) AS batting_average,
                    SUM(bbm.dot_balls) AS dot_balls, SUM(bbm.boundaries) AS boundaries,
                    SUM(bbm.sixes) AS sixes
                FROM batter_bowler_matchups bbm
                JOIN players p ON bbm.bowler_id = p.id
                WHERE bbm.batter_id = :pid AND {matchup_filter}
                GROUP BY bbm.bowler_id, p.canonical_name, p.full_name
                ORDER BY total_runs DESC
                LIMIT 20
            """),
            params
        ).fetchall()
    else:
        rows = db.execute(
            text(f"""
                SELECT
                    bbm.batter_id AS opponent_id,
                    COALESCE(NULLIF(TRIM(p.full_name), ''), p.canonical_name) AS opponent_name,
                    SUM(bbm.total_balls) AS total_balls, SUM(bbm.total_runs) AS total_runs,
                    SUM(bbm.total_wickets) AS total_wickets,
                    ROUND(100.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_balls), 0), 2) AS strike_rate,
                    ROUND(1.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_wickets), 0), 2) AS batting_average,
                    SUM(bbm.dot_balls) AS dot_balls, SUM(bbm.boundaries) AS boundaries,
                    SUM(bbm.sixes) AS sixes
                FROM batter_bowler_matchups bbm
                JOIN players p ON bbm.batter_id = p.id
                WHERE bbm.bowler_id = :pid AND {matchup_filter}
                GROUP BY bbm.batter_id, p.canonical_name, p.full_name
                ORDER BY total_wickets DESC
                LIMIT 20
            """),
            params
        ).fetchall()

    return {
        "player_id": player_id,
        "type": type,
        "format": target_format,
        "matchups": [{**{k: str(v) if k == "opponent_id" else v for k, v in _row_to_dict(r).items()},
                       "opponent_name": player_display_name(r.opponent_id, r.opponent_name)} for r in rows],
    }


@router.get("/{player_id}/affiliations")
def get_player_affiliations(player_id: str, db: Session = Depends(get_db)):
    """Get team affiliations for a player across formats and competitions."""
    validate_uuid(player_id, "player_id")

    rows = db.execute(
        text("""
            SELECT
                pta.id, pta.format, pta.season, pta.is_current,
                t.canonical_name AS team_name, t.short_name AS team_short,
                c.name AS competition_name,
                pta.start_date, pta.end_date
            FROM player_team_affiliations pta
            JOIN teams t ON pta.team_id = t.id
            LEFT JOIN competitions c ON pta.competition_id = c.id
            WHERE pta.player_id = :pid
            ORDER BY pta.is_current DESC, t.canonical_name
        """),
        {"pid": player_id}
    ).fetchall()

    affiliations = []
    for row in rows:
        d = _row_to_dict(row)
        d["id"] = str(d["id"])
        affiliations.append(d)

    return {
        "player_id": player_id,
        "affiliations": affiliations,
        "total": len(affiliations),
    }
