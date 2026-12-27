"""Match published ICC biographies without inferring technique from statistics."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date
from functools import lru_cache
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.player_roles_snapshot import PLAYER_ROLES_SNAPSHOT
from backend.services.match_classification import official_match_clause


ROLE_CODES = {
    "batsman": "batsman", "batter": "batsman",
    "bowler": "bowler", "all rounder": "allrounder", "allrounder": "allrounder",
    "wicket keeper": "wicketkeeper", "wicketkeeper": "wicketkeeper",
    "wicket keeper batter": "wicketkeeper", "wicketkeeper batter": "wicketkeeper",
    "wicket keeper batsman": "wicketkeeper", "wicketkeeper batsman": "wicketkeeper",
    "batting allrounder": "allrounder", "batting all rounder": "allrounder",
    "bowling allrounder": "allrounder", "bowling all rounder": "allrounder",
}
ROLE_LABELS = {
    "batsman": "Batter", "bowler": "Bowler",
    "allrounder": "All-rounder", "wicketkeeper": "Wicketkeeper",
}
ROLE_DETAILS = {
    "batting allrounder": "batting_allrounder", "batting all rounder": "batting_allrounder",
    "bowling allrounder": "bowling_allrounder", "bowling all rounder": "bowling_allrounder",
}
DETAIL_LABELS = {"batting_allrounder": "Batting Allrounder", "bowling_allrounder": "Bowling Allrounder"}
CAREER_ROLE_EVIDENCE_SQL = text("""
    WITH identities AS (
        SELECT id FROM players
        WHERE id = :pid OR (:icc_id <> '' AND icc_id = :icc_id)
    ), career_positions AS (
        SELECT DISTINCT s.match_id, s.innings_id, s.batting_position
        FROM identities p
        JOIN match_batting_summary s ON s.player_id = p.id
        JOIN matches m ON m.id = s.match_id
        WHERE s.batting_position BETWEEN 1 AND 11
          /* official_match_scope */
          AND m.match_date <= :today AND COALESCE(m.is_live, false) = false
    )
    SELECT COUNT(*) AS innings, AVG(1.0 * batting_position) AS average_position
    FROM career_positions
""")
COUNTRY_ALIASES = {
    "usa": "united states of america", "united states": "united states of america",
    "uae": "united arab emirates", "west indies women": "west indies",
}


def name_key(value: Any) -> str:
    value = "".join(c for c in unicodedata.normalize("NFKD", str(value or ""))
                    if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def country_key(value: Any) -> str:
    key = name_key(value)
    return COUNTRY_ALIASES.get(key, key)


def role_label(value: str | None) -> str | None:
    if detail := ROLE_DETAILS.get(name_key(value)):
        return DETAIL_LABELS[detail]
    code = ROLE_CODES.get(name_key(value))
    return ROLE_LABELS.get(code) if code else None


@lru_cache(maxsize=1)
def _published_role_details() -> dict[str, dict]:
    """Reviewed, identity-bound subtypes; profile requests never call a provider."""
    return {identifier: row for identifier, row in PLAYER_ROLES_SNAPSHOT["players"].items()
            if identifier.isdigit() and row.get("role_detail") in DETAIL_LABELS}


def profile_role_fields(db: Session, player: dict) -> dict:
    """Choose a profile's primary skill independently of its selected format.

    Retain the broad stored role for list filters. Published allrounder subtypes
    take precedence. Otherwise, five or more completed career batting positions
    supply a conservative presentation fallback: top-six batters are batting
    allrounders; lower-order batters are bowling allrounders. This uses every
    catalog format, not current form, runs, wickets or the selected tab. Without
    that evidence the broad All-rounder label stays unknown rather than guessed.
    """
    code = ROLE_CODES.get(name_key(player.get("role")))
    identifier = str(player.get("icc_id") or "")
    fields = {
        "role_label": role_label(player.get("role")),
        "role_detail": None,
        "primary_skill": "bowling" if code == "bowler" else "batting" if code in {"batsman", "wicketkeeper"} else None,
        "role_source": "published" if code and player.get("profile_field_sources", {}).get("role") else "catalog_role" if code else None,
        "role_source_url": player.get("profile_field_sources", {}).get("role", {}).get("source_url"),
    }
    if code != "allrounder":
        return fields

    detail = ROLE_DETAILS.get(name_key(player.get("role_detail"))) or ROLE_DETAILS.get(name_key(player.get("role")))
    if not detail and (published := _published_role_details().get(identifier)):
        detail = published["role_detail"]
        fields.update(role_source="published", role_source_url=published["source_url"])
    if not detail:
        evidence = db.execute(text(str(CAREER_ROLE_EVIDENCE_SQL).replace("/* official_match_scope */", official_match_clause(db, "m"))),
            {"pid": player["id"], "icc_id": identifier if identifier.isdigit() else "",
             "today": date.today().isoformat()}).mappings().one()
        if evidence["innings"] >= 5 and evidence["average_position"] is not None:
            detail = "batting_allrounder" if evidence["average_position"] <= 6 else "bowling_allrounder"
            fields.update(role_source="catalog", role_source_url=None)
    if detail:
        fields.update(role_detail=detail, role_label=DETAIL_LABELS[detail],
                      primary_skill="bowling" if detail == "bowling_allrounder" else "batting")
    return fields


def index_profiles(rows: list[dict]) -> tuple[dict[str, dict], dict[str, set[str]]]:
    profiles = {}
    names: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        identifier = str(row.get("id") or "")
        if not identifier.isdigit():
            continue
        profiles[identifier] = row
        for field in ("name", "full_name"):
            if key := name_key(row.get(field)):
                names[key].add(identifier)
    return profiles, names


def resolve_profile(
    player: dict, variants: set[str], profiles: dict[str, dict],
    names: dict[str, set[str]], teams: set[str], nationalities: set[str],
) -> dict | None:
    """Require an exact identity alias and reject unresolved namesakes.

    Actual represented teams disambiguate shared names. No surname, initials,
    edit-distance, or statistical guessing is used to create a match.
    """
    candidates = set()
    for value in {player.get("canonical_name"), player.get("full_name")} | variants:
        if value:
            candidates.update(names.get(name_key(value), set()))
    countries = {country_key(value) for value in nationalities if value}
    if countries:
        candidates = {identifier for identifier in candidates
                      if country_key(profiles[identifier].get("nationality")) in countries}
    if preferred := country_key(player.get("profile_country")):
        candidates = {identifier for identifier in candidates
                      if country_key(profiles[identifier].get("nationality")) == preferred}
    existing = str(player.get("icc_id") or "")
    if existing in candidates:
        return profiles[existing]
    if len(candidates) > 1:
        represented = {name_key(value) for value in teams if value}
        overlap = {}
        for identifier in candidates:
            published = {name_key(team.get("name"))
                         for team in profiles[identifier].get("teams_played_for", [])}
            overlap[identifier] = len(represented & published)
        best = max(overlap.values(), default=0)
        if best:
            candidates = {identifier for identifier, count in overlap.items() if count == best}
    if len(candidates) != 1:
        return None
    return profiles[next(iter(candidates))]


def published_fields(profile: dict) -> dict:
    """Keep only published technique and role fields; empty values stay unknown."""
    result = {"icc_id": str(profile["id"])}
    batting = {
        "right handed": "Right-hand bat", "left handed": "Left-hand bat",
        "right hand bat": "Right-hand bat", "left hand bat": "Left-hand bat",
    }.get(name_key(profile.get("batting_style_name")))
    if batting:
        result["batting_style"] = batting
    bowling = str(profile.get("bowling_style_name") or "").strip()
    if bowling and name_key(bowling) not in {"unknown", "n a", "na", "none", "not available"}:
        result["bowling_style"] = bowling
        if re.search(r"spin|break|orthodox", bowling, re.I):
            result["bowling_type"] = "spin"
        elif re.search(r"fast|medium", bowling, re.I):
            result["bowling_type"] = "pace"
    if role := ROLE_CODES.get(name_key(profile.get("skill"))):
        result["role"] = role
        # Preserve provider granularity in reviewed references without changing
        # the broad role codes used by existing filters and aggregate models.
        if detail := ROLE_DETAILS.get(name_key(profile.get("skill"))):
            result["role_detail"] = detail
    return result
