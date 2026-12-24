"""Normalize explicitly published biography and career-date metadata.

Provider representations use different date conventions: ICC detail is day
first, ICC catalog is month first, and Cricbuzz uses an English month or ISO.
There is deliberately no ambiguous generic slash-date parser. Missing metadata
is not inferred from scores, catalog appearances, age text or team membership.
"""
from __future__ import annotations

from datetime import datetime
import html
import re


ROLE_CODES = {
    "batsman": "batsman", "batter": "batsman", "batting specialist": "batsman",
    "opening batter": "batsman", "top order batter": "batsman", "middle order batter": "batsman",
    "bowler": "bowler", "bowling specialist": "bowler",
    "allrounder": "allrounder", "all rounder": "allrounder",
    "batting allrounder": "allrounder", "batting all rounder": "allrounder",
    "bowling allrounder": "allrounder", "bowling all rounder": "allrounder",
    "wicketkeeper": "wicketkeeper", "wicket keeper": "wicketkeeper",
    "wk batsman": "wicketkeeper", "wk batter": "wicketkeeper",
    "wicketkeeper batsman": "wicketkeeper", "wicket keeper batsman": "wicketkeeper",
    "wicketkeeper batter": "wicketkeeper", "wicket keeper batter": "wicketkeeper",
}
ROLE_DETAILS = {
    "batting allrounder": "batting_allrounder", "batting all rounder": "batting_allrounder",
    "bowling allrounder": "bowling_allrounder", "bowling all rounder": "bowling_allrounder",
}
UNKNOWN = {"", "unknown", "n a", "na", "none", "not available", "not recorded"}


def clean_text(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(re.sub(r"<[^>]*>", "", html.unescape(value)).split())
    return text if text and len(text) <= 200 else None


def _key(value) -> str:
    return re.sub(r"[^a-z]+", " ", (clean_text(value) or "").casefold()).strip()


def published_date(value, *, convention: str) -> str | None:
    """Parse a whole published date with the provider's explicit convention."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    formats = {
        "icc_profile": ("%d/%m/%Y", "%Y-%m-%d"),
        "icc_catalog": ("%m/%d/%Y", "%Y-%m-%d"),
        "cricbuzz": ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y"),
    }
    if convention not in formats:
        raise ValueError("An explicit provider date convention is required")
    for pattern in formats[convention]:
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            pass
    return None


def career_span(first_match_date: str | None, last_match_date: str | None, *, birth_date=None) -> tuple[dict, list[str]]:
    """Retain only supported dates; an invalid debut cannot create an era."""
    issues = []
    if first_match_date and last_match_date and first_match_date > last_match_date:
        first_match_date = None
        issues.append("debut_after_last_match")
    if first_match_date and birth_date and first_match_date < birth_date:
        first_match_date = None
        issues.append("debut_before_birth_date")
    return {"first_match_date": first_match_date, "last_match_date": last_match_date}, issues


def _profile_fields(*, role, role_detail=None, batting_style=None, bowling_style=None,
                    birth_value=None, date_convention):
    fields, issues = {}, []
    role_key, detail_key = _key(role), _key(role_detail)
    broad = ROLE_CODES.get(role_key)
    detail_broad = ROLE_CODES.get(detail_key)
    if broad and detail_broad and broad != detail_broad:
        issues.append("conflicting_published_roles")
    else:
        broad = broad or detail_broad
        if broad:
            fields["role"] = broad
            detail = ROLE_DETAILS.get(detail_key) or ROLE_DETAILS.get(role_key)
            if detail:
                fields["role_detail"] = detail
        elif role_key not in UNKNOWN or detail_key not in UNKNOWN:
            issues.append("unrecognized_published_role")
    bat = _key(batting_style)
    if bat in {"right handed", "right handed bat", "right hand bat"}:
        fields["batting_style"] = "Right-hand bat"
    elif bat in {"left handed", "left handed bat", "left hand bat"}:
        fields["batting_style"] = "Left-hand bat"
    elif bat not in UNKNOWN:
        issues.append("unrecognized_published_batting_style")
    bowl = clean_text(bowling_style)
    if _key(bowl) not in UNKNOWN:
        fields["bowling_style"] = bowl
        if re.search(r"spin|break|orthodox|chinaman", bowl, re.I):
            fields["bowling_type"] = "spin"
        elif re.search(r"fast|medium|pace|seam", bowl, re.I):
            fields["bowling_type"] = "pace"
    dob = published_date(birth_value, convention=date_convention)
    if dob:
        fields["date_of_birth"] = dob
    elif clean_text(birth_value) and (_key(birth_value) not in UNKNOWN or re.search(r"\d", birth_value)):
        issues.append("invalid_published_birth_date")
    return fields, issues


def _metadata(*, source, source_player_id, source_url, representation, role=None, role_detail=None,
              batting_style=None, bowling_style=None, birth_value=None, date_convention,
              source_updated_raw=None):
    fields, issues = _profile_fields(role=role, role_detail=role_detail,
        batting_style=batting_style, bowling_style=bowling_style,
        birth_value=birth_value, date_convention=date_convention)
    # Verification time is already at payload.checked_at. Keeping a second clock
    # inside provenance would turn identical refreshes into statistical changes.
    return {
        "profile_fields": fields,
        "profile_fields_source": {
            "source": source, "source_player_id": str(source_player_id), "source_url": source_url,
            "representation": representation, "published_role": clean_text(role),
            "published_role_detail": clean_text(role_detail),
            "published_batting_style": clean_text(batting_style),
            "published_bowling_style": clean_text(bowling_style),
            "published_date_of_birth": clean_text(birth_value),
        },
        # ICC publishes an unzoned local-looking timestamp. Do not invent UTC.
        "source_updated_raw": clean_text(source_updated_raw),
        "metadata_issues": issues,
    }


def icc_profile_metadata(profile: dict, source_player_id: str, source_url: str, *, source_updated_raw=None) -> dict:
    def item(key):
        value = profile.get(key)
        return value if isinstance(value, dict) else {}
    return _metadata(source="ICC", source_player_id=source_player_id, source_url=source_url,
        representation="profile", role=item("player_skill").get("text"),
        role_detail=item("player_skill").get("role"), batting_style=item("batting_style").get("text"),
        bowling_style=item("bowling_style").get("text"), birth_value=profile.get("dob"),
        date_convention="icc_profile", source_updated_raw=source_updated_raw or profile.get("last_updated"))


def icc_catalog_metadata(profile: dict) -> dict:
    """Normalize the official catalog's flat fields without a detail request."""
    identifier = str(profile.get("id") or "")
    if not identifier.isdigit():
        raise ValueError("ICC catalog metadata needs a published numeric identity")
    return _metadata(source="ICC", source_player_id=identifier,
        source_url=f"https://www.icc-cricket.com/players/{identifier}", representation="catalog",
        role=profile.get("skill"), batting_style=profile.get("batting_style_name"),
        bowling_style=profile.get("bowling_style_name"), birth_value=profile.get("date_of_birth"),
        date_convention="icc_catalog", source_updated_raw=profile.get("last_updated"))


def cricbuzz_profile_metadata(identity: dict, source_player_id: str, source_url: str, *, representation="profile") -> dict:
    return _metadata(source="Cricbuzz", source_player_id=source_player_id, source_url=source_url,
        representation=representation, role=identity.get("role"), batting_style=identity.get("bat"),
        bowling_style=identity.get("bowl"), birth_value=identity.get("DoBFormat"), date_convention="cricbuzz")
