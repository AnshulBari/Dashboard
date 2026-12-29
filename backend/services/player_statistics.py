"""Player impact and rolling totals from compact scorecards, never deliveries.

Recent totals are selected by match date at read time so aging-out matches and
new imports cannot leave a stale 18-month leaderboard. A short per-process cache
bounds repeated profile/list queries; the CDN supplies the public shared cache.
"""
from __future__ import annotations

import calendar
import copy
import time
from collections import defaultdict
from datetime import date, timedelta
from threading import Lock, RLock
from weakref import WeakValueDictionary

from sqlalchemy import text

from backend.services.player_impact import impact_model_version, score_population
from backend.services.player_identity import resolve_player_data_id, identity_ctes
from backend.services.career_records import career_ctes, complete_sum, metadata_available
from backend.services.catalog_revision import REQUEST_CATALOG_REVISION
from backend.services.match_classification import official_match_clause
from backend.utils.validation import FULL_MEMBER_TEAMS, format_scope_clause

_CACHE: dict = {}
_LOCK = RLock()
_BUILD_LOCKS: WeakValueDictionary = WeakValueDictionary()
_CACHE_GENERATION = 0
CACHE_SECONDS = 60


def window_bounds(today: date | None = None) -> dict:
    today = today or date.today()
    month_index = today.year * 12 + today.month - 1 - 18
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    start = date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
    return {"start": start.isoformat(), "end": today.isoformat(), "label": "Last 18 months"}


def clear_population_cache() -> None:
    global _CACHE_GENERATION
    with _LOCK:
        _CACHE.clear()
        # A read started before an import/invalidation must not refill the
        # cache after it has been cleared with its older snapshot.
        _CACHE_GENERATION += 1


def compact_player_record(player: dict) -> dict:
    """Copy a card's public stats while leaving large model breakdowns cached."""
    details = player.get("impact_details")
    if not isinstance(details, dict):
        return dict(player)
    fields = ("model_version", "context", "description", "sample_innings", "coverage", "provisional", "eligibility_status", "eligibility_version")
    return {**player, "impact_details": {key: details[key] for key in fields if key in details}}


def _is_full_member(player: dict) -> bool:
    """National affiliation determines eligibility, independently of IPL team."""
    return any(player.get(field) in FULL_MEMBER_TEAMS for field in ("team_name", "national_team", "source_country"))


def _format_rows(db, scope: str, recent_only: bool, today: date, player_id: str | None = None) -> list[dict]:
    _, predicate, params = format_scope_clause("m.format", scope)
    _, career_predicate, career_params = format_scope_clause("format", scope)
    params.update(career_params)
    params.update(today=today.isoformat(), cutoff=window_bounds(today)["start"],
                  form_cutoff=(today - timedelta(days=90)).isoformat())
    selected_career = " AND player_id = :selected_player_id" if player_id else ""
    selected_cards = " AND im.canonical_player_id = :selected_player_id" if player_id else ""
    if player_id:
        params["selected_player_id"] = player_id
    lineup_appearances = ''
    if all(metadata_available(db,'lineups',column) for column in ('match_id','player_id','team_id')):
        bind = db.get_bind() if hasattr(db,'get_bind') else db.engine
        table = 'crease_ingest.scorecard_lineups' if bind.dialect.name=='postgresql' else 'scorecard_lineups'
        # A verified playing XI records a match appearance, even for a DNB
        # wicketkeeper. It supplies no batting innings, balls or dismissals.
        # Named squads in abandoned fixtures without play are not appearances.
        lineup_appearances = f'''UNION SELECT im.canonical_player_id,m.format,m.id,m.match_date,l.team_id
            FROM {table} l JOIN eligible m ON m.id=l.match_id
            JOIN player_identity_map im ON im.player_id=l.player_id
            WHERE m.total_deliveries>0 {selected_cards}'''
    # Read only regulation innings, completed matches, and actual scorecard
    # batting/bowling appearances. Two Test innings count separately; a DNB
    # lineup does not count as a batting innings or a dismissal.
    recent_ctes = f"""
        eligible AS (
          SELECT m.id, m.format, m.match_date,m.total_deliveries FROM matches m
          WHERE {predicate} AND m.match_date >= :cutoff AND m.match_date <= :today
            {official_match_clause(db, 'm')}
            AND COALESCE(m.is_live, false) = false
            AND m.result_type IN ('win', 'tie', 'draw', 'no_result', 'abandoned')
        ), bat_card_candidates AS (
          SELECT im.canonical_player_id AS player_id, s.match_id, s.batting_team_id, s.runs, s.balls,
            s.is_not_out, m.format, m.match_date,
            ROW_NUMBER() OVER (PARTITION BY im.canonical_player_id,s.match_id,s.innings_id ORDER BY
              CASE WHEN s.player_id=im.canonical_player_id THEN 0 ELSE 1 END,s.id) AS identity_position
          FROM match_batting_summary s
          JOIN eligible m ON m.id = s.match_id JOIN innings i ON i.id = s.innings_id
          JOIN player_identity_map im ON im.player_id=s.player_id
          WHERE i.innings_number <= CASE WHEN m.format = 'Test' THEN 4 ELSE 2 END {selected_cards}
        ), bat_cards AS (SELECT * FROM bat_card_candidates WHERE identity_position=1), bowl_card_candidates AS (
          SELECT im.canonical_player_id AS player_id, s.match_id, s.bowling_team_id, s.wickets,
            s.balls_bowled, s.runs_conceded, m.format, m.match_date,
            ROW_NUMBER() OVER (PARTITION BY im.canonical_player_id,s.match_id,s.innings_id ORDER BY
              CASE WHEN s.player_id=im.canonical_player_id THEN 0 ELSE 1 END,s.id) AS identity_position
          FROM match_bowling_summary s
          JOIN eligible m ON m.id = s.match_id JOIN innings i ON i.id = s.innings_id
          JOIN player_identity_map im ON im.player_id=s.player_id
          WHERE i.innings_number <= CASE WHEN m.format = 'Test' THEN 4 ELSE 2 END {selected_cards}
            AND s.balls_bowled > 0
        ), bowl_cards AS (SELECT * FROM bowl_card_candidates WHERE identity_position=1), rb AS (
          SELECT player_id, format, COUNT(*) AS batting_innings, SUM(runs) AS runs,
            SUM(balls) AS balls_faced,
            SUM(CASE WHEN is_not_out THEN 1 ELSE 0 END) AS not_outs,
            SUM(CASE WHEN match_date >= :form_cutoff THEN 1 ELSE 0 END) AS recent_batting_innings,
            SUM(CASE WHEN match_date >= :form_cutoff THEN runs ELSE 0 END) AS recent_runs,
            SUM(CASE WHEN match_date >= :form_cutoff THEN balls ELSE 0 END) AS recent_balls_faced,
            SUM(CASE WHEN match_date >= :form_cutoff AND is_not_out THEN 1 ELSE 0 END) AS recent_not_outs
          FROM bat_cards GROUP BY player_id, format
        ), rw AS (
          SELECT player_id, format, COUNT(*) AS bowling_innings, SUM(wickets) AS wickets,
            SUM(balls_bowled) AS balls_bowled, SUM(runs_conceded) AS runs_conceded,
            SUM(CASE WHEN match_date >= :form_cutoff THEN 1 ELSE 0 END) AS recent_bowling_innings,
            SUM(CASE WHEN match_date >= :form_cutoff THEN wickets ELSE 0 END) AS recent_wickets,
            SUM(CASE WHEN match_date >= :form_cutoff THEN balls_bowled ELSE 0 END) AS recent_balls_bowled,
            SUM(CASE WHEN match_date >= :form_cutoff THEN runs_conceded ELSE 0 END) AS recent_runs_conceded
          FROM bowl_cards GROUP BY player_id, format
        ), appearances AS (
          SELECT player_id, format, match_id, match_date, batting_team_id AS team_id FROM bat_cards
          UNION SELECT player_id, format, match_id, match_date, bowling_team_id FROM bowl_cards
          {lineup_appearances}
        ), activity AS (
          SELECT player_id, format, COUNT(DISTINCT match_id) AS matches,
            MAX(match_date) AS last_match_date FROM appearances GROUP BY player_id, format
        ), team_activity AS (
          SELECT player_id, format, team_id, MAX(match_date) AS last_match_date,
            COUNT(DISTINCT match_id) AS matches FROM appearances GROUP BY player_id, format, team_id
        ), ranked_team AS (
          SELECT *, ROW_NUMBER() OVER (PARTITION BY player_id, format
            ORDER BY last_match_date DESC, matches DESC, team_id) AS position FROM team_activity
        )
    """
    if recent_only:
        main_ctes = """bat AS (SELECT * FROM rb), bowl AS (SELECT * FROM rw)"""
        recent_fields = """
          bat.recent_batting_innings, bat.recent_runs, bat.recent_balls_faced, bat.recent_not_outs,
          bowl.recent_bowling_innings, bowl.recent_wickets, bowl.recent_balls_bowled, bowl.recent_runs_conceded
        """
        recent_joins = ""
        career_prefix = identity_ctes(db) + ", "
        source_fields = "'catalog_window' AS record_scope, NULL AS record_source, NULL AS source_url, NULL AS source_checked_at, NULL AS source_country"
    else:
        career_prefix = career_ctes(db, player_param="selected_player_id" if player_id else None) + ", "
        main_ctes = f"""
          bat AS (SELECT player_id, format, SUM(matches) AS matches, SUM(innings) AS batting_innings,
            SUM(runs) AS runs, {complete_sum('balls_faced')} AS balls_faced,
            CASE WHEN COUNT(not_outs) = COUNT(*) THEN
              SUM(CASE WHEN not_outs < 0 THEN 0 WHEN not_outs > innings THEN innings ELSE not_outs END) END AS not_outs
            FROM career_batting WHERE {career_predicate} AND period = 'career' {selected_career}
            GROUP BY player_id, format),
          bowl AS (SELECT player_id, format, SUM(matches) AS matches, SUM(innings) AS bowling_innings,
            SUM(wickets) AS wickets, {complete_sum('balls_bowled')} AS balls_bowled,
            {complete_sum('runs_conceded')} AS runs_conceded
            FROM career_bowling WHERE {career_predicate} AND period = 'career' {selected_career}
            GROUP BY player_id, format),
          career_sources AS (
            SELECT player_id, format, record_scope, record_source, source_url, source_checked_at,
                   last_match_date, source_country FROM career_batting WHERE period = 'career' {selected_career}
            UNION
            SELECT player_id, format, record_scope, record_source, source_url, source_checked_at,
                   last_match_date, source_country FROM career_bowling WHERE period = 'career' {selected_career}
          )
        """
        recent_fields = """
          rb.batting_innings AS recent_batting_innings, rb.runs AS recent_runs,
          rb.balls_faced AS recent_balls_faced, rb.not_outs AS recent_not_outs,
          rw.bowling_innings AS recent_bowling_innings, rw.wickets AS recent_wickets,
          rw.balls_bowled AS recent_balls_bowled, rw.runs_conceded AS recent_runs_conceded
        """
        recent_joins = """
          LEFT JOIN rb ON rb.player_id = k.player_id AND rb.format = k.format
          LEFT JOIN rw ON rw.player_id = k.player_id AND rw.format = k.format
          LEFT JOIN career_sources cs ON cs.player_id = k.player_id AND cs.format = k.format
        """
        source_fields = "cs.record_scope, cs.record_source, cs.source_url, cs.source_checked_at, cs.source_country"
    matches_field = "a.matches" if recent_only else "CASE WHEN COALESCE(bat.matches, 0) > COALESCE(bowl.matches, 0) THEN bat.matches ELSE COALESCE(bowl.matches, 0) END"
    # Retired players may have no appearances in the recent window and their
    # legacy players.team_id may be an IPL franchise. Resolve an international
    # affiliation in one set-based join before cohort scoring/member filtering.
    national_cte = """
        , national_teams AS (
          SELECT k.player_id, k.format, t.canonical_name,
            ROW_NUMBER() OVER (PARTITION BY k.player_id, k.format ORDER BY
              CASE WHEN pta.format = k.format THEN 0 ELSE 1 END,
              CASE WHEN pta.is_current THEN 0 ELSE 1 END,
              pta.end_date DESC, pta.start_date DESC, t.canonical_name) AS position
          FROM keys k JOIN player_team_affiliations pta ON pta.player_id = k.player_id
          JOIN teams t ON t.id = pta.team_id
          WHERE pta.format IN ('Test', 'ODI', 'T20I')
        )
    """
    national_join = "LEFT JOIN national_teams nt ON nt.player_id = k.player_id AND nt.format = k.format AND nt.position = 1"
    team_field = "COALESCE(t.canonical_name, nt.canonical_name, ct.canonical_name)" if scope != "T20" else "COALESCE(t.canonical_name, ct.canonical_name)"
    if recent_only and scope != "T20":
        # Recent national eligibility follows actual scorecards. A lifetime
        # affiliation cannot turn Portugal's runs into Australia's.
        team_field = "t.canonical_name"
    last_date_field = "a.last_match_date" if recent_only else "COALESCE(cs.last_match_date, a.last_match_date)"
    profile_join, role_detail_field, verified_role_field = "", "NULL", "NULL"
    if not recent_only and metadata_available(db):
        profile_join = "LEFT JOIN player_profile_records pm ON pm.player_id=p.id"
        profile_bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
        if profile_bind.dialect.name == "postgresql":
            role_detail_field, verified_role_field = "pm.fields->>'role_detail'", "pm.fields->>'role'"
        else:
            role_detail_field, verified_role_field = "json_extract(pm.fields, '$.role_detail')", "json_extract(pm.fields, '$.role')"
    sql = f"""WITH {career_prefix}{recent_ctes}, {main_ctes}, keys AS (
          SELECT player_id, format FROM bat UNION SELECT player_id, format FROM bowl
        ) {national_cte}
        SELECT p.id, COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) AS name, p.full_name, p.role, p.country, k.format,
          {role_detail_field} AS role_detail, {verified_role_field} AS verified_role,
          {team_field} AS team_name, nt.canonical_name AS national_team,
          {matches_field} AS matches, {last_date_field} AS last_match_date,
          COALESCE(bat.batting_innings, 0) AS batting_innings, COALESCE(bat.runs, 0) AS runs,
          CASE WHEN bat.player_id IS NULL THEN 0 ELSE bat.balls_faced END AS balls_faced,
          CASE WHEN bat.player_id IS NULL THEN 0 ELSE bat.not_outs END AS not_outs,
          COALESCE(bowl.bowling_innings, 0) AS bowling_innings, COALESCE(bowl.wickets, 0) AS wickets,
          CASE WHEN bowl.player_id IS NULL THEN 0 ELSE bowl.balls_bowled END AS balls_bowled,
          CASE WHEN bowl.player_id IS NULL THEN 0 ELSE bowl.runs_conceded END AS runs_conceded,
          {recent_fields}, {source_fields}
        FROM keys k JOIN players p ON p.id = k.player_id
        {profile_join}
        LEFT JOIN bat ON bat.player_id = k.player_id AND bat.format = k.format
        LEFT JOIN bowl ON bowl.player_id = k.player_id AND bowl.format = k.format
        {recent_joins}
        LEFT JOIN activity a ON a.player_id = k.player_id AND a.format = k.format
        LEFT JOIN ranked_team rt ON rt.player_id = k.player_id AND rt.format = k.format AND rt.position = 1
        {national_join}
        LEFT JOIN teams t ON t.id = rt.team_id LEFT JOIN teams ct ON ct.id = p.team_id
    """
    if metadata_available(db, "review"):
        sql += " WHERE p.id NOT IN (SELECT player_id FROM player_identity_reviews)"
    rows = [dict(r._mapping) for r in db.execute(text(sql), params).fetchall()]
    for row in rows:
        row["id"] = str(row["id"])
        if recent_only and row["format"] in {"Test", "ODI", "T20I"}:
            row["national_team"] = row.get("team_name")
            row["country"] = row.get("team_name")
            continue
        row["national_team"] = row.get("source_country") or row.get("national_team") or row.get("country")
        if row.get("source_country"):
            row["country"] = row["source_country"]
            if scope != "T20":
                row["team_name"] = row["source_country"]
        if scope != "T20" and row.get("team_name") not in FULL_MEMBER_TEAMS and row.get("country") in FULL_MEMBER_TEAMS:
            row["team_name"] = row["country"]
        if scope != "T20" and not row.get("team_name") and row.get("source_country"):
            row["team_name"] = row["source_country"]
    return rows


def _combine(rows: list[dict], context: str, window: dict) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[row["id"]].append(row)
    combined = []
    count_keys = ("matches", "batting_innings", "bowling_innings", "runs", "balls_faced", "not_outs", "wickets", "balls_bowled", "runs_conceded")
    for formats in groups.values():
        latest = max(formats, key=lambda r: str(r.get("last_match_date") or ""))
        item = {key: latest.get(key) for key in ("id", "name", "full_name", "role", "role_detail", "verified_role", "country", "team_name", "national_team", "source_country")}
        for key in count_keys:
            # Missing source exposure is unknown, not a zero-length innings.
            # Summing the known formats alone manufactures misleading career
            # strike rates/economies from complete numerators and partial balls.
            values = [r.get(key) for r in formats]
            item[key] = None if any(value is None for value in values) else max(0, sum(int(value) for value in values))
        item["last_match_date"] = max((str(r["last_match_date"]) for r in formats if r.get("last_match_date")), default=None)
        if item["not_outs"] is not None and item["batting_innings"] is not None:
            item["not_outs"] = min(item["not_outs"], item["batting_innings"])
        dismissals = (item["batting_innings"] - item["not_outs"]
                      if item["not_outs"] is not None and item["batting_innings"] is not None else None)
        item["batting_average"] = round(item["runs"] / dismissals, 2) if dismissals and item["runs"] is not None else None
        item["strike_rate"] = round(item["runs"] * 100 / item["balls_faced"], 2) if item["balls_faced"] and item["runs"] is not None else None
        item["economy"] = round(item["runs_conceded"] * 6 / item["balls_bowled"], 2) if item["balls_bowled"] and item["runs_conceded"] is not None else None
        item["bowling_average"] = round(item["runs_conceded"] / item["wickets"], 2) if item["wickets"] and item["runs_conceded"] is not None else None
        item["bowling_strike_rate"] = round(item["balls_bowled"] / item["wickets"], 2) if item["wickets"] and item["balls_bowled"] is not None else None
        item["career_runs"], item["career_wickets"] = item["runs"], item["wickets"]
        rated = [(r, max(int(r.get("batting_innings") or 0), int(r.get("bowling_innings") or 0))) for r in formats if r.get("impact_score") is not None]
        weight = sum(n for _, n in rated)
        item["impact_score"] = round(sum(float(r["impact_score"]) * n for r, n in rated) / weight, 2) if weight else None
        item["impact_context"] = context
        description = (("18-month format-relative performance with a confidence-aligned 15% recent-form adjustment; a smaller recent sample does not count as worse performance."
                        if impact_model_version(context) == "recent-impact-v3" else
                        "18-month contribution and format-relative efficiency, with a 15% recent-form adjustment when the last 90 days have sufficient evidence.")
                       if context == "recent" else "Career impact: 80% format-relative quality and 20% cumulative contribution, with independent skill evaluation and recognition of substantive allround ability. Recent form is excluded.")
        item["impact_details"] = {"model_version": impact_model_version(context), "context": context,
            "description": description, "sample_innings": weight,
            "formats": [{"format": r["format"], "weight": round(n / weight, 4), "score": r["impact_score"], **r.get("impact_details", {})} for r, n in rated],
            "coverage": "Available catalog scorecards and career aggregates; not an official ICC rating."}
        if context == "career":
            item["impact_details"]["provisional"] = all(r["impact_details"].get("provisional", True) for r, _ in rated)
            item["impact_details"]["career_weights"] = {"quality": .8, "contribution": .2}
            item["impact_details"]["eligibility_version"] = "published-primary-v1"
            item["impact_details"]["unrated_disciplines"] = [
                {"format": r["format"], "discipline": skill}
                for r in formats for skill, innings in (("batting", "batting_innings"), ("bowling", "bowling_innings"))
                if r.get(innings, 0) and r.get("impact_details", {}).get(f"{skill}_score") is None
                and any(r.get(field) is None for field in (("balls_faced", "not_outs") if skill == "batting" else ("balls_bowled", "runs_conceded")))
            ]
            role, detail = item.get("verified_role"), item.get("role_detail")
            primary = ("bowling" if role == "bowler" or detail == "bowling_allrounder" else
                       "batting" if role in {"batsman", "batter", "wicketkeeper"} or detail == "batting_allrounder" else None)
            if primary and any(part["discipline"] == primary for part in item["impact_details"]["unrated_disciplines"]):
                # Keep the frozen engine's known components for inspection. A
                # batter's occasional bowling cannot stand in for an unknown
                # batting career rating; this is a presentation eligibility
                # check based on published role, not new scoring arithmetic.
                item["impact_details"].update(eligibility_status="missing_primary_inputs",
                    available_discipline_score=item["impact_score"],
                    description=f"Career Impact is unavailable because published {primary} inputs are incomplete. Available discipline components are retained below; they are not an overall career rating.")
                item["impact_score"] = None
            verified = [r for r in formats if r.get("record_scope") == "full_career"]
            sources = [{"format": r["format"], "name": r["record_source"], "url": r["source_url"],
                        "checked_at": (r["source_checked_at"].isoformat() if hasattr(r.get("source_checked_at"), "isoformat") else str(r["source_checked_at"]).replace(" ", "T")) if r.get("source_checked_at") else None}
                       for r in verified]
            item["career_coverage"] = {"scope": "full_career" if len(verified) == len(formats) else "partial_catalog",
                                       "complete": len(verified) == len(formats), "sources": sources,
                                       "unverified_formats": [r["format"] for r in formats if r not in verified]}
            item["impact_details"]["coverage"] = ("Published full-career summaries across all years and opponents."
                if len(verified) == len(formats) else "Some career formats still use partial catalog aggregates.")
        if context == "recent":
            item["window"] = window
            # Card focus follows this period's strongest rated discipline.
            # Profile primary skill remains its separately published role.
            skill_totals = {skill: sum(n * float(r.get("impact_details", {}).get(f"{skill}_score") or 0)
                                      for r, n in rated) for skill in ("batting", "bowling")}
            item["primary_skill"] = max(skill_totals, key=skill_totals.get) if any(skill_totals.values()) else None
        combined.append(item)
    return combined


def _build_population(db, scope: str, recent_only: bool, today: date, player_id: str | None = None) -> list[dict]:
    rows = _format_rows(db, scope, recent_only, today, player_id)
    context = "recent" if recent_only else "career"
    # Full Members and associate cohorts are benchmarked separately, before any
    # caller filters. A search, page size or national-team filter cannot change
    # the same player's score in the same context.
    members = [r for r in rows if _is_full_member(r)]
    others = [r for r in rows if not _is_full_member(r)]
    score_population(members, context=context)
    score_population(others, context=context)
    result = _combine(rows, context, window_bounds(today))
    if recent_only:
        result = [r for r in result if r["matches"] >= 3]
    return result


def _selected_population(result: list[dict], full_members_only: bool,
                         player_id: str | None, compact: bool) -> list[dict]:
    selected = [r for r in result if (player_id is None or r["id"] == player_id)
                and (not full_members_only or _is_full_member(r))]
    if compact:
        selected = [compact_player_record(r) for r in selected]
    # The cache owns its freshly built cohort. Only copy the projected response,
    # not thousands of unrelated detailed impact explanations for one profile.
    return copy.deepcopy(selected)


def player_population(db, scope: str, recent_only: bool = False, full_members_only: bool = False,
                      *, today: date | None = None, use_cache: bool = True,
                      player_id: str | None = None, compact: bool = False) -> list[dict]:
    today = today or date.today()
    if player_id is not None:
        player_id = resolve_player_data_id(db, player_id)
    # Career v3 uses fixed format references, so one profile does not need a
    # global cohort build. Recent/season scores retain their complete cohorts.
    selected_id = player_id if not recent_only else None
    def build():
        return (_build_population(db, scope, recent_only, today, selected_id) if selected_id
                else _build_population(db, scope, recent_only, today))
    if not use_cache:
        return _selected_population(build(),
                                    full_members_only, player_id, compact)
    # Only readers of the same engine, scope and date share a build. The global
    # cache lock is never held across SQL, scoring, or waiting for another read.
    bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
    # A new import must not fill a new CDN URL with a still-warm older cohort.
    key = (bind, scope, bool(recent_only), today.isoformat(), REQUEST_CATALOG_REVISION.get(), selected_id,
           impact_model_version("recent" if recent_only else "career"))
    with _LOCK:
        saved = _CACHE.get(key)
        if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
            result = saved[1]
            build_lock = None
        else:
            build_lock = _BUILD_LOCKS.setdefault(key, Lock())
    if build_lock is None:
        return _selected_population(result, full_members_only, player_id, compact)

    with build_lock:
        with _LOCK:
            saved = _CACHE.get(key)
            if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
                result = saved[1]
                generation = None
            else:
                generation = _CACHE_GENERATION
        if generation is not None:
            result = build()
            with _LOCK:
                if generation == _CACHE_GENERATION:
                    if len(_CACHE) > 24:
                        _CACHE.clear()
                    _CACHE[key] = (time.monotonic(), result)
        # Keep the same per-key lock while readers wait on it. At most the ten
        # format/context keys per serving engine normally live in this map.
    return _selected_population(result, full_members_only, player_id, compact)
