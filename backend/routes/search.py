"""Lightweight search-as-you-type suggestions from catalog metadata."""

from __future__ import annotations

import time
from threading import RLock
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.services.tournaments import (
    COMPETITION_ALIASES,
    normalize_search_text,
    rank_competition_candidates,
)
from backend.utils.database import get_db
from backend.utils.player_images import get_player_image_url
from backend.utils.validation import FULL_MEMBER_TEAMS, validate_format_scope
from backend.services.player_identity import identity_ctes, normalized_player_name
from backend.services.career_records import metadata_available


router = APIRouter()
_EDITION_CACHE: dict = {}
_EDITION_LOCK = RLock()


def _like_literal(value: str) -> str:
    """Treat wildcard input literally, while keeping all values bound."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _players(db: Session, query: str, scope: str) -> list[dict]:
    term = query.casefold()
    params = {
        "term": term,
        "contains": f"%{_like_literal(term)}%",
        "prefix": f"{_like_literal(term)}%",
        "normalized": normalized_player_name(term),
        "normalized_contains": f"%{_like_literal(normalized_player_name(term))}%",
        "normalized_prefix": f"{_like_literal(normalized_player_name(term))}%",
    }
    members = ", ".join(f":member_{index}" for index in range(len(FULL_MEMBER_TEAMS)))
    params.update({f"member_{index}": team for index, team in enumerate(FULL_MEMBER_TEAMS)})
    # Retired people remain searchable. Only separated composite anchors are
    # omitted; their existing bookmarks continue to show the profile chooser.
    split_filter = ("WHERE NOT EXISTS (SELECT 1 FROM player_identity_splits s WHERE s.anchor_player_id=named.id)"
                    if metadata_available(db, "identity_splits", "anchor_player_id") else "")
    unsupported_format = '0'
    if split_filter and scope in {'Test','ODI','T20I'} and metadata_available(db,'career','format'):
        params['requested_format']=scope
        # Source-proven split profiles have a complete, explicit format list.
        # Keep autocomplete light: these are indexed probes in the same query.
        unsupported_format = """CASE WHEN EXISTS (
            SELECT 1 FROM player_identity_splits s WHERE s.canonical_player_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM player_career_records r
                WHERE r.player_id=p.id AND r.format=:requested_format)
            THEN 1 ELSE 0 END"""
    # No form, career, delivery or scorecard tables are needed to suggest a
    # name. Retired players remain searchable, and source aliases resolve to
    # one canonical player instead of appearing as duplicate suggestions.
    # Where unlinked initial/name variants both exist (JE Root/Joe Root), rank
    # readable names first on ties without guessing that their IDs are equal.
    rows = db.execute(text(f"""
        WITH {identity_ctes(db)}, alias_matches AS (
          SELECT im.canonical_player_id AS player_id,
            MIN(CASE WHEN LOWER(name_variant) = :term THEN 0
                     WHEN :normalized <> '' AND LOWER(REPLACE(REPLACE(name_variant,'.',''),' ','')) = :normalized THEN 0
                     WHEN LOWER(name_variant) LIKE :prefix ESCAPE '\\' THEN 1
                     WHEN :normalized <> '' AND LOWER(REPLACE(REPLACE(name_variant,'.',''),' ','')) LIKE :normalized_prefix ESCAPE '\\' THEN 1
                     ELSE 2 END) AS relevance
          FROM player_name_mappings a JOIN player_identity_map im ON im.player_id=a.player_id
          WHERE LOWER(name_variant) LIKE :contains ESCAPE '\\'
             OR (:normalized <> '' AND LOWER(REPLACE(REPLACE(name_variant,'.',''),' ','')) LIKE :normalized_contains ESCAPE '\\')
          GROUP BY im.canonical_player_id
        ), matched AS (
          SELECT im.canonical_player_id AS player_id,
            MIN(CASE WHEN LOWER(p.canonical_name)=:term OR LOWER(COALESCE(p.full_name,''))=:term OR am.relevance=0
                       OR (:normalized <> '' AND (LOWER(REPLACE(REPLACE(p.canonical_name,'.',''),' ',''))=:normalized
                         OR LOWER(REPLACE(REPLACE(COALESCE(p.full_name,''),'.',''),' ',''))=:normalized)) THEN 0
                     WHEN LOWER(p.canonical_name) LIKE :prefix ESCAPE '\\' OR LOWER(COALESCE(p.full_name,'')) LIKE :prefix ESCAPE '\\'
                       OR am.relevance=1 OR (:normalized <> '' AND
                         (LOWER(REPLACE(REPLACE(p.canonical_name,'.',''),' ','')) LIKE :normalized_prefix ESCAPE '\\'
                          OR LOWER(REPLACE(REPLACE(COALESCE(p.full_name,''),'.',''),' ','')) LIKE :normalized_prefix ESCAPE '\\')) THEN 1
                     ELSE 2 END) AS relevance
          FROM players p JOIN player_identity_map im ON im.player_id=p.id
          LEFT JOIN alias_matches am ON am.player_id=im.canonical_player_id
          WHERE LOWER(p.canonical_name) LIKE :contains ESCAPE '\\'
             OR LOWER(COALESCE(p.full_name,'')) LIKE :contains ESCAPE '\\' OR am.player_id IS NOT NULL
             OR (:normalized <> '' AND (LOWER(REPLACE(REPLACE(p.canonical_name,'.',''),' ','')) LIKE :normalized_contains ESCAPE '\\'
                 OR LOWER(REPLACE(REPLACE(COALESCE(p.full_name,''),'.',''),' ','')) LIKE :normalized_contains ESCAPE '\\'))
          GROUP BY im.canonical_player_id
        ), named AS (
          SELECT p.id, p.canonical_name AS name, p.full_name, p.role, p.is_active,
            COALESCE(CASE WHEN p.country IN ({members}) THEN p.country END,
              (SELECT nt.canonical_name FROM player_team_affiliations a
               JOIN teams nt ON nt.id = a.team_id
               WHERE a.player_id = p.id AND a.format IN ('Test', 'ODI', 'T20I')
                 AND nt.canonical_name IN ({members})
               ORDER BY a.is_current DESC, nt.canonical_name LIMIT 1),
              CASE WHEN LOWER(COALESCE(p.country, '')) NOT IN ('', 'unknown')
                     AND LOWER(p.country) NOT LIKE '% xi' THEN p.country END,
              (SELECT nt.canonical_name FROM player_team_affiliations a
               JOIN teams nt ON nt.id = a.team_id
               WHERE a.player_id = p.id AND a.format IN ('Test', 'ODI', 'T20I')
                 AND LOWER(nt.canonical_name) NOT LIKE '% xi'
               ORDER BY a.is_current DESC, nt.canonical_name LIMIT 1),
              CASE WHEN t.canonical_name IN ({members}) THEN t.canonical_name END) AS national_team,
            matched.relevance, {unsupported_format} AS unsupported_format
          FROM matched JOIN players p ON p.id=matched.player_id LEFT JOIN teams t ON t.id = p.team_id
        )
        SELECT * FROM named
        {split_filter}
        ORDER BY relevance,
          CASE WHEN national_team IN ({members}) THEN 0 ELSE 1 END,
          CASE WHEN is_active THEN 0 ELSE 1 END,
          CASE WHEN (
            (SUBSTR(COALESCE(full_name, name), 2, 1) = ' ' AND
             SUBSTR(COALESCE(full_name, name), 1, 1) = UPPER(SUBSTR(COALESCE(full_name, name), 1, 1))) OR
            (SUBSTR(COALESCE(full_name, name), 3, 1) = ' ' AND
             SUBSTR(COALESCE(full_name, name), 1, 2) = UPPER(SUBSTR(COALESCE(full_name, name), 1, 2))) OR
            (SUBSTR(COALESCE(full_name, name), 4, 1) = ' ' AND
             SUBSTR(COALESCE(full_name, name), 1, 3) = UPPER(SUBSTR(COALESCE(full_name, name), 1, 3)))
          ) THEN 1 ELSE 0 END,
          LOWER(COALESCE(full_name, name)), id
        LIMIT 5
    """), params).fetchall()
    result = []
    for row in rows:
        item = dict(row._mapping)
        player_id = str(item["id"])
        # Selecting an IPL suggestion does not make the franchise view the
        # player's default profile, matching the rest of the dashboard.
        suffix = f"?{urlencode({'format': scope})}" if scope not in {"International", "T20"} and not item.get('unsupported_format') else ""
        role = {"batsman": "Batter", "bowler": "Bowler", "allrounder": "All-rounder",
                "wicketkeeper": "Wicketkeeper"}.get(item.get("role"), "Player")
        subtitle = f"{item['national_team']} · {role}" if item.get("national_team") else role
        result.append({
            "id": player_id, "kind": "player", "label": item.get("full_name") or item["name"],
            "subtitle": subtitle, "href": f"/players/{player_id}{suffix}",
            "image_url": get_player_image_url(item["name"], item.get("full_name"), player_id),
        })
    return result


def _edition_candidates(db: Session) -> list[dict]:
    """Cache small edition metadata on remote engines, never query results."""
    bind = db.get_bind()
    cacheable = bind.dialect.name != "sqlite"
    now = time.monotonic()
    if cacheable:
        with _EDITION_LOCK:
            saved = _EDITION_CACHE.get(bind)
            if saved and now - saved[0] < 300:
                return saved[1]
    # Only edition metadata is returned. DISTINCT season IDs is bounded by the
    # catalog's match metadata and avoids fetching any match or player stats.
    rows = db.execute(text("""
        SELECT c.id, c.name, c.short_name, c.format,
               s.id AS season_id, s.name AS season_name, 1 AS match_count
        FROM competitions c JOIN seasons s ON s.competition_id = c.id
        JOIN (SELECT DISTINCT season_id FROM matches WHERE season_id IS NOT NULL) played
          ON played.season_id = s.id
    """)).fetchall()
    candidates = [dict(row._mapping) for row in rows]
    if cacheable:
        with _EDITION_LOCK:
            if len(_EDITION_CACHE) >= 8:
                _EDITION_CACHE.clear()
            _EDITION_CACHE[bind] = (now, candidates)
    return candidates


def _competitions(db: Session, query: str) -> list[dict]:
    candidates = _edition_candidates(db)
    ranked = rank_competition_candidates(candidates, query, 3)
    # Offer familiar abbreviations before the final character is typed (e.g.
    # "cw" -> CWC), using the same alias vocabulary as Enter-to-search.
    normalized = normalize_search_text(query)
    if not ranked and len(normalized) >= 2:
        aliases = [alias for alias in COMPETITION_ALIASES if alias.startswith(normalized)]
        if aliases:
            ranked = rank_competition_candidates(candidates, min(aliases, key=len), 3)
    return [{
        "id": f"{row['id']}:{row['season_id']}", "kind": "competition",
        "label": f"{row['name']} {row['season_name']}",
        "subtitle": f"{row['format']} · {row['season_name']} edition",
        "href": f"/competitions/{row['id']}?{urlencode({'season': row['season_id']})}",
        "image_url": None,
    } for row in ranked]


@router.get("/suggestions")
def search_suggestions(
    q: str = Query(..., min_length=2, max_length=100),
    format: str = Query("International"),
    db: Session = Depends(get_db),
):
    """Suggest at most five canonical players and three tournament editions."""
    scope = validate_format_scope(format)
    query = q.strip()
    if len(query) < 2:
        return {"query": query, "suggestions": []}
    players = _players(db, query, scope)
    competitions = _competitions(db, query)
    normalized = normalize_search_text(query)
    # Explicit tournament aliases should not be displaced by incidental player
    # substrings ("IPL" also occurs inside the surname "Shipley").
    explicit_tournament = any(normalized == alias or normalized.startswith(f"{alias} ")
                              for alias in COMPETITION_ALIASES)
    return {"query": query, "suggestions": competitions + players if explicit_tournament else players + competitions}
