"""Match published ICC biographies without inferring technique from statistics."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any


ROLE_CODES = {
    "batsman": "batsman", "batter": "batsman",
    "bowler": "bowler", "all rounder": "allrounder", "allrounder": "allrounder",
    "wicket keeper": "wicketkeeper", "wicketkeeper": "wicketkeeper",
    "wicket keeper batter": "wicketkeeper", "wicketkeeper batter": "wicketkeeper",
}
ROLE_LABELS = {
    "batsman": "Batter", "bowler": "Bowler",
    "allrounder": "All-rounder", "wicketkeeper": "Wicketkeeper",
}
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
    code = ROLE_CODES.get(name_key(value))
    return ROLE_LABELS.get(code) if code else None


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
    return result
