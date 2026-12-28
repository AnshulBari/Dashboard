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
from backend.services.recent_coverage import recent_coverage_snapshot
from backend.services.career_records import career_ctes, complete_sum, metadata_available
from backend.services.player_impact import score_population
from backend.services.player_profiles import profile_role_fields
from backend.services.leaderboard_qualification import default_sort_order, qualify_players, sort_field
from backend.services.player_identity import (
    resolve_player_data_id, resolve_player_data_ids, normalized_player_name, literal_player_pattern, identity_ctes,
)
from backend.utils.database import get_db
from backend.utils.player_images import get_player_image_url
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


SAFE_NOT_OUTS_SQL = f"CASE WHEN COUNT(not_outs) = COUNT(*) THEN ({safe_not_outs_sql()}) END"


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
    sort_order: str | None, limit: int, offset: int,
) -> dict:
    from backend.services.canonical_season import season_player_source
    from backend.services.player_identity import identity_ctes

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

    held = " AND sp.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if metadata_available(db, "review") else ""
    season_ctes, stats_source = season_player_source(db, str(selected.id))
    identity_prefix = season_ctes or identity_ctes(db)
    rows = db.execute(text(f"""
        WITH {identity_prefix}, appearances AS (
            SELECT im.canonical_player_id AS player_id, b.batting_team_id AS team_id, b.match_id, m.match_date
            FROM match_batting_summary b JOIN matches m ON m.id = b.match_id
            JOIN innings i ON i.id=b.innings_id
            JOIN player_identity_map im ON im.player_id=b.player_id
            WHERE m.season_id = :season_id
              AND i.innings_number <= CASE WHEN m.format='Test' THEN 4 ELSE 2 END
            UNION
            SELECT im.canonical_player_id, b.bowling_team_id AS team_id, b.match_id, m.match_date
            FROM match_bowling_summary b JOIN matches m ON m.id = b.match_id
            JOIN innings i ON i.id=b.innings_id
            JOIN player_identity_map im ON im.player_id=b.player_id
            WHERE m.season_id = :season_id
              AND i.innings_number <= CASE WHEN m.format='Test' THEN 4 ELSE 2 END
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
        SELECT p.id, COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) AS name, p.full_name, p.role, p.country,
               t.canonical_name AS team_name,
               sp.matches, sp.batting_innings, sp.bowling_innings,
               sp.runs AS career_runs, sp.wickets AS career_wickets,
               ROUND(1.0 * sp.runs / NULLIF(sp.batting_innings - sp.not_outs, 0), 2) AS batting_average,
               ROUND(100.0 * sp.runs / NULLIF(sp.balls_faced, 0), 2) AS strike_rate,
               ROUND(6.0 * sp.runs_conceded / NULLIF(sp.balls_bowled, 0), 2) AS economy,
               ROUND(1.0 * sp.runs_conceded / NULLIF(sp.wickets, 0), 2) AS bowling_average,
               ROUND(1.0 * sp.balls_bowled / NULLIF(sp.wickets, 0), 2) AS bowling_strike_rate,
               sp.balls_bowled, sp.balls_faced, sp.not_outs, sp.runs_conceded
        FROM {stats_source} sp
        JOIN players p ON p.id = sp.player_id
        LEFT JOIN ranked_team rt ON rt.player_id = sp.player_id AND rt.team_rank = 1
        LEFT JOIN teams t ON t.id = rt.team_id
        WHERE sp.season_id = :season_id
          AND (sp.batting_innings > 0 OR sp.bowling_innings > 0)
    """ + held), {"season_id": str(selected.id)}).fetchall()
    players = [sanitize_stat_record(dict(row._mapping)) for row in rows]
    for player in players:
        player["id"] = str(player["id"])
    _season_impact_scores(players)

    sort_key = sort_field(sort_by)
    order = validate_sort_order(sort_order if isinstance(sort_order, str) else default_sort_order(sort_key))
    players, qualification = qualify_players(players, sort_key, "T20", "season")
    descending = order == "DESC"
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

    season_data = dict(selected._mapping)
    for key in ("id", "competition_id"):
        season_data[key] = str(season_data[key])
    return {
        "players": players, "total": total, "limit": limit, "offset": offset,
        "sort_by": sort_key, "sort_order": order.lower(), "qualification": qualification,
        "format": "T20", "impact_context": "season", "competition": {
            "id": season_data.pop("competition_id"),
            "name": season_data.pop("competition_name"),
        }, "season": season_data,
    }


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
                    SELECT s.batting_team_id AS team_id, s.match_id
                    FROM match_batting_summary s
                    WHERE s.player_id = :pid
                    UNION
                    SELECT s.bowling_team_id AS team_id, s.match_id
                    FROM match_bowling_summary s
                    WHERE s.player_id = :pid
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
    sort_order: Optional[str] = Query(None, description="Sort order (asc/desc); bowling rates default to ascending"),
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
            sort_by, sort_order, limit, offset,
        ), compact)

    target_format, _, _ = format_scope_clause("format", format)
    options = {"compact": True} if compact is True else {}
    players = player_population(db, target_format, recent_only is True, full_members_only is True, **options)
    if isinstance(role, str) and role:
        players = [p for p in players if p.get("role") == role]
    if isinstance(country, str) and country:
        players = [p for p in players if p.get("country") == country]
    search_term = search.strip().casefold() if isinstance(search, str) else ""
    if search_term:
        normalized = normalized_player_name(search_term)
        alias_ids = {str(row[0]) for row in db.execute(text(
            """SELECT player_id FROM player_name_mappings WHERE LOWER(name_variant) LIKE :search ESCAPE '\\'
               OR (:normalized <> '' AND LOWER(REPLACE(REPLACE(name_variant,'.',''),' ','')) LIKE :normalized_search ESCAPE '\\')
               UNION SELECT id FROM players
               WHERE LOWER(canonical_name) LIKE :search ESCAPE '\\' OR LOWER(COALESCE(full_name, '')) LIKE :search ESCAPE '\\'
                 OR (:normalized <> '' AND (LOWER(REPLACE(REPLACE(canonical_name,'.',''),' ','')) LIKE :normalized_search ESCAPE '\\'
                    OR LOWER(REPLACE(REPLACE(COALESCE(full_name,''),'.',''),' ','')) LIKE :normalized_search ESCAPE '\\'))"""
        ), {"search": f"%{literal_player_pattern(search_term)}%", "normalized": normalized,
            "normalized_search": f"%{literal_player_pattern(normalized)}%"}).fetchall()}
        missing = alias_ids - {player["id"] for player in players}
        alias_ids.update(resolve_player_data_ids(db, missing).values())
        players = [p for p in players if search_term in (p.get("name") or "").casefold()
                   or search_term in (p.get("full_name") or "").casefold() or p["id"] in alias_ids
                   or (normalized and (normalized in normalized_player_name(p.get("name"))
                       or normalized in normalized_player_name(p.get("full_name"))))]
    sort_key = sort_field(sort_by)
    order = validate_sort_order(sort_order if isinstance(sort_order, str) else default_sort_order(sort_key))
    players, qualification = qualify_players(players, sort_key, target_format, "18_months" if recent_only is True else "career")
    available = [p for p in players if p.get(sort_key) is not None]
    missing = [p for p in players if p.get(sort_key) is None]
    available.sort(key=lambda p: (p[sort_key], p["id"]), reverse=order == "DESC")
    players = available + missing
    total = len(players)
    selected = players[offset:offset + limit]
    for p in selected:
        p["image_url"] = get_player_image_url(p.get("name"), p.get("full_name"), p["id"])
    return _compact_player_list({"players": selected, "total": total, "format": target_format, "limit": limit, "offset": offset,
            "sort_by": sort_key, "sort_order": order.lower(), "qualification": qualification,
            "impact_context": "recent" if recent_only is True else "career",
            "window": window_bounds() if recent_only is True else None,
            "coverage": recent_coverage_snapshot(db, target_format, full_members_only is True)
                if recent_only is True and target_format != "T20" else None}, compact)


@router.get("/{player_id}")
def get_player(player_id: str, format: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """
    Get detailed player information.
    """
    validate_uuid(player_id, "player_id")

    target_format, batting_filter, params = format_scope_clause("format", format)
    _, bowling_filter, bowling_params = format_scope_clause("format", format)
    params.update(bowling_params)
    stats_id = resolve_player_data_id(db, player_id)
    params["pid"] = stats_id
    params["stats_pid"] = stats_id

    row = db.execute(
        text(f"""
            WITH {career_ctes(db, player_param='stats_pid')}, pbs AS (
                SELECT player_id,
                    SUM(matches) AS matches, SUM(innings) AS innings, {SAFE_NOT_OUTS_SQL} AS not_outs,
                    SUM(runs) AS runs, MAX(highest_score) AS highest_score,
                    ROUND(1.0 * SUM(runs) / NULLIF(SUM(innings) - ({SAFE_NOT_OUTS_SQL}), 0), 2) AS batting_average,
                    ROUND(100.0 * SUM(runs) / NULLIF({complete_sum("balls_faced")}, 0), 2) AS strike_rate,
                    {complete_sum("balls_faced")} AS balls_faced, {complete_sum("fours")} AS fours, {complete_sum("sixes")} AS sixes,
                    {complete_sum("fifties")} AS fifties, {complete_sum("hundreds")} AS hundreds,
                    ROUND(100.0 * ({complete_sum("fours")} * 4 + {complete_sum("sixes")} * 6) / NULLIF(SUM(runs), 0), 2) AS boundary_pct,
                    ROUND(CASE WHEN COUNT(dot_ball_pct) = COUNT(*) THEN SUM(dot_ball_pct * balls_faced) END / NULLIF({complete_sum("balls_faced")}, 0), 2) AS dot_ball_pct,
                    {complete_sum("powerplay_runs")} AS powerplay_runs,
                    ROUND(SUM(powerplay_strike_rate * powerplay_runs) / NULLIF({complete_sum("powerplay_runs")}, 0), 2) AS powerplay_strike_rate,
                    {complete_sum("middle_runs")} AS middle_runs,
                    ROUND(SUM(middle_strike_rate * middle_runs) / NULLIF({complete_sum("middle_runs")}, 0), 2) AS middle_strike_rate,
                    {complete_sum("death_runs")} AS death_runs,
                    ROUND(SUM(death_strike_rate * death_runs) / NULLIF({complete_sum("death_runs")}, 0), 2) AS death_strike_rate
                FROM career_batting
                WHERE player_id = :stats_pid AND {batting_filter} AND period = 'career'
                GROUP BY player_id
            )
            SELECT
                p.id, COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) AS name, p.full_name, p.role, p.country,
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
            LEFT JOIN pbs ON pbs.player_id = :stats_pid
            WHERE p.id = :pid
        """),
        params
    ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Player not found")

    d = _row_to_dict(row)
    d["id"] = str(d["id"])
    d["canonical_id"] = stats_id
    d["requested_id"] = player_id
    d["format"] = target_format
    from backend.services.career_metadata import profile_metadata, career_spans, identity_review
    d["identity_review"] = identity_review(db, stats_id)
    if not d["identity_review"]:
        d.update(profile_metadata(db, stats_id))
    else:
        for field in ("full_name", "role", "country", "batting_style", "bowling_style", "bowling_type", "icc_id"):
            d[field] = None
    d.setdefault("profile_source_url", None)
    d.update(profile_role_fields(db, {**d, "id": stats_id}))
    d["career_spans"] = [] if d["identity_review"] else career_spans(db, stats_id, target_format, resolved=True)
    impact_row = next(iter(player_population(db, target_format, player_id=stats_id)), None)
    d["impact_score"] = impact_row["impact_score"] if impact_row else None
    d["impact_context"] = "career"
    d["career_coverage"] = impact_row.get("career_coverage") if impact_row else {"scope": "partial_catalog", "complete": False, "sources": []}
    d["impact_details"] = impact_row["impact_details"] if impact_row else {"description": "Insufficient catalog evidence to calculate career impact."}
    from backend.services.match_classification import player_classification_review
    classification = player_classification_review(db, stats_id, target_format, resolved=True)
    d["classification_review"], d["scope_note"] = None, None
    if classification:
        coverage = dict(d["career_coverage"] or {})
        verified_formats = {source["format"] for source in coverage.get("sources", [])}
        withheld_formats = [fmt for fmt in classification["formats"] if fmt not in verified_formats]
        d["classification_review"] = {**classification, "withheld_formats": withheld_formats}
        if withheld_formats:
            labels = ", ".join(withheld_formats)
            d["scope_note"] = (f"Some recorded appearances are non-international fixtures. Official {labels} career totals "
                               "are unavailable until a complete official career record is verified. Any verified formats are shown separately.")
            coverage.update(scope="partial_catalog", complete=False, withheld_formats=withheld_formats)
            if not impact_row:
                d["impact_details"] = {**d["impact_details"], "eligibility_status": "match_classification_review",
                                       "description": "Career Impact is unavailable until official career evidence is verified for this format."}
        else:
            d["scope_note"] = ("Some catalog appearances are non-international fixtures and are excluded from official statistics. "
                               "The verified full-career totals shown here remain available.")
        coverage["scope_note"] = d["scope_note"]
        d["career_coverage"] = coverage
    d["team_name"] = _player_display_team(db, stats_id, target_format, d.get("team_name"))
    if impact_row and impact_row.get("source_country"):
        d["country"] = impact_row["source_country"]
        if target_format != "T20":
            d["team_name"] = impact_row["source_country"]
    d["image_url"] = get_player_image_url(d.get("name"), d.get("full_name"), d.get("id"))
    if d["identity_review"]:
        d["team_name"], d["image_url"] = None, None

    # Get bowling stats if applicable
    bowling = db.execute(
        text(f"""
            WITH {career_ctes(db, player_param='stats_pid')}
            SELECT SUM(matches) AS matches, SUM(innings) AS innings,
                   (CAST({complete_sum("balls_bowled")} / 6 AS INTEGER) + ({complete_sum("balls_bowled")} % 6) / 10.0) AS overs,
                   {complete_sum("balls_bowled")} AS balls_bowled, SUM(wickets) AS wickets,
                   {complete_sum("runs_conceded")} AS runs_conceded,
                   ROUND(1.0 * {complete_sum("runs_conceded")} / NULLIF(SUM(wickets), 0), 2) AS bowling_average,
                   ROUND(1.0 * {complete_sum("balls_bowled")} / NULLIF(SUM(wickets), 0), 2) AS strike_rate,
                   ROUND(6.0 * {complete_sum("runs_conceded")} / NULLIF({complete_sum("balls_bowled")}, 0), 2) AS economy,
                   ROUND(CASE WHEN COUNT(dot_ball_pct) = COUNT(*) THEN SUM(dot_ball_pct * balls_bowled) END / NULLIF({complete_sum("balls_bowled")}, 0), 2) AS dot_ball_pct
            FROM career_bowling
            WHERE player_id = :stats_pid AND {bowling_filter} AND period = 'career'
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
    params.update({"pid": player_id, "stats_pid": resolve_player_data_id(db, player_id), "period": target_period})

    row = db.execute(
        text(f"""
            WITH {career_ctes(db, player_param='stats_pid')}
            SELECT :pid AS player_id, :scope AS format, :period AS period,
                   SUM(matches) AS matches, SUM(innings) AS innings, {SAFE_NOT_OUTS_SQL} AS not_outs,
                   SUM(runs) AS runs, MAX(highest_score) AS highest_score,
                   ROUND(1.0 * SUM(runs) / NULLIF(SUM(innings) - ({SAFE_NOT_OUTS_SQL}), 0), 2) AS batting_average,
                   ROUND(100.0 * SUM(runs) / NULLIF({complete_sum("balls_faced")}, 0), 2) AS strike_rate,
                   {complete_sum("balls_faced")} AS balls_faced, {complete_sum("fours")} AS fours, {complete_sum("sixes")} AS sixes,
                   ROUND(100.0 * ({complete_sum("fours")} * 4 + {complete_sum("sixes")} * 6) / NULLIF(SUM(runs), 0), 2) AS boundary_pct,
                   ROUND(CASE WHEN COUNT(dot_ball_pct) = COUNT(*) THEN SUM(dot_ball_pct * balls_faced) END / NULLIF({complete_sum("balls_faced")}, 0), 2) AS dot_ball_pct,
                   {complete_sum("fifties")} AS fifties, {complete_sum("hundreds")} AS hundreds,
                   ROUND(CASE WHEN COUNT(consistency_score) = COUNT(*) THEN AVG(consistency_score) END, 2) AS consistency_score,
                   {complete_sum("powerplay_runs")} AS powerplay_runs,
                   ROUND(SUM(powerplay_strike_rate * powerplay_runs) / NULLIF({complete_sum("powerplay_runs")}, 0), 2) AS powerplay_strike_rate,
                   {complete_sum("middle_runs")} AS middle_runs,
                   ROUND(SUM(middle_strike_rate * middle_runs) / NULLIF({complete_sum("middle_runs")}, 0), 2) AS middle_strike_rate,
                   {complete_sum("death_runs")} AS death_runs,
                   ROUND(SUM(death_strike_rate * death_runs) / NULLIF({complete_sum("death_runs")}, 0), 2) AS death_strike_rate,
                   {complete_sum("chasing_runs")} AS chasing_runs,
                   ROUND(SUM(chasing_strike_rate * chasing_runs) / NULLIF({complete_sum("chasing_runs")}, 0), 2) AS chasing_strike_rate,
                   {complete_sum("first_innings_runs")} AS first_innings_runs,
                   ROUND(SUM(first_innings_strike_rate * first_innings_runs) / NULLIF({complete_sum("first_innings_runs")}, 0), 2) AS first_innings_strike_rate
            FROM career_batting
            WHERE player_id = :stats_pid AND {batting_filter} AND period = :period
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
    params.update({"pid": player_id, "stats_pid": resolve_player_data_id(db, player_id), "period": target_period})

    row = db.execute(
        text(f"""
            WITH {career_ctes(db, player_param='stats_pid')}
            SELECT :pid AS player_id, :scope AS format, :period AS period,
                   SUM(matches) AS matches, SUM(innings) AS innings,
                   (CAST({complete_sum("balls_bowled")} / 6 AS INTEGER) + ({complete_sum("balls_bowled")} % 6) / 10.0) AS overs,
                   {complete_sum("balls_bowled")} AS balls_bowled,
                   SUM(wickets) AS wickets, {complete_sum("runs_conceded")} AS runs_conceded,
                   ROUND(1.0 * {complete_sum("runs_conceded")} / NULLIF(SUM(wickets), 0), 2) AS bowling_average,
                   ROUND(1.0 * {complete_sum("balls_bowled")} / NULLIF(SUM(wickets), 0), 2) AS strike_rate,
                   ROUND(6.0 * {complete_sum("runs_conceded")} / NULLIF({complete_sum("balls_bowled")}, 0), 2) AS economy,
                   ROUND(CASE WHEN COUNT(dot_ball_pct) = COUNT(*) THEN SUM(dot_ball_pct * balls_bowled) END / NULLIF({complete_sum("balls_bowled")}, 0), 2) AS dot_ball_pct,
                   ROUND(CASE WHEN COUNT(boundary_conceded_pct) = COUNT(*) THEN SUM(boundary_conceded_pct * balls_bowled) END / NULLIF({complete_sum("balls_bowled")}, 0), 2) AS boundary_conceded_pct,
                   {complete_sum("powerplay_overs")} AS powerplay_overs, {complete_sum("powerplay_wickets")} AS powerplay_wickets,
                   ROUND(CASE WHEN COUNT(powerplay_economy) = COUNT(*) THEN AVG(powerplay_economy) END, 2) AS powerplay_economy,
                   {complete_sum("middle_overs")} AS middle_overs, {complete_sum("middle_wickets")} AS middle_wickets,
                   ROUND(CASE WHEN COUNT(middle_economy) = COUNT(*) THEN AVG(middle_economy) END, 2) AS middle_economy,
                   {complete_sum("death_overs")} AS death_overs, {complete_sum("death_wickets")} AS death_wickets,
                   ROUND(CASE WHEN COUNT(death_economy) = COUNT(*) THEN AVG(death_economy) END, 2) AS death_economy
            FROM career_bowling
            WHERE player_id = :stats_pid AND {bowling_filter} AND period = :period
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
    params["pid"] = resolve_player_data_id(db, player_id)

    if type not in {"batting", "bowling"}:
        raise HTTPException(
            status_code=400, detail="Invalid matchup type. Must be batting or bowling"
        )

    from backend.services.match_classification import official_matchup_clause
    if type == "batting":
        rows = db.execute(
            text(f"""
                WITH {identity_ctes(db)}
                SELECT
                    im.canonical_player_id AS opponent_id,
                    bbm.bowler_id AS source_opponent_id,
                    COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) AS opponent_name,
                    SUM(bbm.total_balls) AS total_balls, SUM(bbm.total_runs) AS total_runs,
                    SUM(bbm.total_wickets) AS total_wickets,
                    ROUND(100.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_balls), 0), 2) AS strike_rate,
                    ROUND(1.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_wickets), 0), 2) AS batting_average,
                    SUM(bbm.dot_balls) AS dot_balls, SUM(bbm.boundaries) AS boundaries,
                    SUM(bbm.sixes) AS sixes
                FROM batter_bowler_matchups bbm
                JOIN player_identity_map im ON im.player_id=bbm.bowler_id
                JOIN players p ON im.canonical_player_id = p.id
                WHERE bbm.batter_id = :pid AND {matchup_filter}{official_matchup_clause(db)}
                GROUP BY bbm.bowler_id, im.canonical_player_id, p.canonical_name, p.full_name
                ORDER BY total_runs DESC
                LIMIT 20
            """),
            params
        ).fetchall()
    else:
        rows = db.execute(
            text(f"""
                WITH {identity_ctes(db)}
                SELECT
                    im.canonical_player_id AS opponent_id,
                    bbm.batter_id AS source_opponent_id,
                    COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) AS opponent_name,
                    SUM(bbm.total_balls) AS total_balls, SUM(bbm.total_runs) AS total_runs,
                    SUM(bbm.total_wickets) AS total_wickets,
                    ROUND(100.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_balls), 0), 2) AS strike_rate,
                    ROUND(1.0 * SUM(bbm.total_runs) / NULLIF(SUM(bbm.total_wickets), 0), 2) AS batting_average,
                    SUM(bbm.dot_balls) AS dot_balls, SUM(bbm.boundaries) AS boundaries,
                    SUM(bbm.sixes) AS sixes
                FROM batter_bowler_matchups bbm
                JOIN player_identity_map im ON im.player_id=bbm.batter_id
                JOIN players p ON im.canonical_player_id = p.id
                WHERE bbm.bowler_id = :pid AND {matchup_filter}{official_matchup_clause(db)}
                GROUP BY bbm.batter_id, im.canonical_player_id, p.canonical_name, p.full_name
                ORDER BY total_wickets DESC
                LIMIT 20
            """),
            params
        ).fetchall()

    return {
        "player_id": player_id,
        "type": type,
        "format": target_format,
        "matchups": [{k: str(v) if k == "opponent_id" else v for k, v in _row_to_dict(r).items()} for r in rows],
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
        {"pid": resolve_player_data_id(db, player_id)}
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
