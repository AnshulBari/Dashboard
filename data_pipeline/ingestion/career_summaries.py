"""Identity-validated full-career snapshots; never add them to catalog totals."""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from backend.providers.career_stats import validate_format


def name_key(value) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(value or "")) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", plain.casefold()).strip()


def country_key(value) -> str:
    key = name_key(value)
    return {"usa": "united states of america", "united states": "united states of america",
            "uae": "united arab emirates", "hong kong china": "hong kong", "swaziland": "eswatini",
            "czech republic": "czechia", "turkey": "turkiye", "st helena": "saint helena",
            "sthelena": "saint helena", "turks and caicos island": "turks and caicos islands"}.get(key, key)


def birthday(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(value), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _initials_match(alias: str, full_name: str) -> bool:
    original = str(alias).split()
    actual = name_key(full_name).split()
    if len(original) < 2 or len(actual) < 2:
        return False
    surname = name_key(original[-1]).replace(" ", "")
    for size in range(1, min(3, len(actual) - 1) + 1):
        if "".join(actual[-size:]) != surname:
            continue
        prefixes = original[:-1]
        if all(token.replace(".", "").isupper() and len(token.replace(".", "")) <= 8 for token in prefixes):
            initials = "".join(name_key(token).replace(" ", "") for token in prefixes)
            actual_initials = "".join(token[0] for token in actual[:-size])
            return actual_initials.startswith(initials)
    return False


def identity_matches(plan: dict, payload: dict) -> bool:
    """A candidate is not an identity match merely because its surname matches.

    Use stable register IDs, exact complete aliases with country checks, matching
    published name/birth date evidence, or full published initials plus country.
    If several profiles satisfy this check, the caller must hold all for review.
    """
    if str(payload.get("source_player_id")) not in {str(i) for i in plan.get("source_candidates", [])}:
        return False
    identity = payload.get("identity", {})
    names = {name_key(identity.get("name")), name_key(identity.get("full_name"))} - {""}
    aliases = {name_key(value) for value in plan.get("aliases", []) if value}
    expected_country = country_key(plan.get("country"))
    countries = {country_key(value) for value in plan.get("nationalities", []) if value}
    if expected_country:
        countries.add(expected_country)
    actual_country = country_key(identity.get("country"))
    country_agrees = not countries or actual_country in countries
    if plan.get("method") in {"register_id", "existing_icc_id"}:
        return country_agrees
    actual_dob = birthday(identity.get("date_of_birth"))
    if names & aliases and country_agrees:
        shared = names & aliases
        complete_alias = any(name_key(value) in shared and len(str(value).split()) > 1
                             and not all(token.replace('.', '').isupper() and len(token.replace('.', '')) <= 8
                                         for token in str(value).split()[:-1])
                             for value in plan.get("aliases", []) if value)
        if countries or complete_alias:
            return True
    for evidence in [*plan.get("icc_evidence", []), *plan.get("wiki_evidence", [])]:
        expected_names = {name_key(evidence.get("name")), name_key(evidence.get("full_name"))} - {""}
        if names & expected_names and actual_dob and actual_dob == birthday(evidence.get("dob")):
            return True
    # This path is only a candidate check. The reviewed resolution stage requires
    # exactly one surviving profile and retains the corroborating full name.
    return bool(countries) and country_agrees and any(
        _initials_match(alias, identity.get("full_name") or "") for alias in plan.get("aliases", []))


RECORD_FIELDS = (
    "player_id", "format", "scope", "source", "source_player_id", "source_url", "source_name", "source_country",
    "source_checked_at", "data_updated_at", "first_match_date", "last_match_date", "fingerprint", "matches", "batting_innings",
    "not_outs", "runs", "balls_faced", "highest_score", "fours", "sixes", "fifties", "hundreds",
    "bowling_innings", "balls_bowled", "runs_conceded", "wickets", "maidens", "best_bowling", "four_wickets",
    "five_wickets", "missing_fields", "impact_ready",
)


def snapshot_rows(player_id: str, payload: dict) -> list[dict]:
    checked = datetime.fromisoformat(payload["checked_at"])
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    records = []
    imported_at = datetime.now(timezone.utc).isoformat()
    for record in payload["formats"]:
        validate_format(record)
        bat, bowl = record["batting"], record["bowling"]
        records.append({
            "player_id": str(player_id), "format": record["format"], "scope": record["scope"],
            "source": record.get("source", payload["source"]),
            "source_player_id": record.get("source_player_id", payload["source_player_id"]),
            "source_url": record.get("source_url", payload["source_url"]),
            "source_name": payload["identity"].get("full_name") or payload["identity"]["name"],
            "source_country": payload["identity"].get("country"),
            "source_checked_at": checked.isoformat(), "data_updated_at": imported_at,
            "first_match_date": record.get("first_match_date"), "last_match_date": record.get("last_match_date"), "fingerprint": payload["fingerprint"],
            "matches": record["matches"], "batting_innings": bat["innings"], "bowling_innings": bowl["innings"],
            **{key: bat.get(key) for key in ("not_outs", "runs", "balls_faced", "highest_score", "fours", "sixes", "fifties", "hundreds")},
            **{key: bowl.get(key) for key in ("balls_bowled", "runs_conceded", "wickets", "maidens", "best_bowling", "four_wickets", "five_wickets")},
            "missing_fields": json.dumps(record.get("missing_fields", [])), "impact_ready": record["impact_ready"],
        })
    return records


def save_snapshots(db, rows: list[dict]) -> int:
    """Bounded bulk UPSERT, with freshness independent of actual data revision."""
    total = 0
    assignments = ", ".join(
        ("data_updated_at = CASE WHEN player_career_records.fingerprint <> excluded.fingerprint "
         "THEN excluded.data_updated_at ELSE player_career_records.data_updated_at END") if field == "data_updated_at"
        else ("first_match_date = COALESCE(excluded.first_match_date, player_career_records.first_match_date)" if field == "first_match_date"
              else f"{field} = excluded.{field}")
        for field in RECORD_FIELDS if field not in {"player_id", "format"}
    )
    for start in range(0, len(rows), 80):
        batch = rows[start:start + 80]
        params = {f"{field}_{i}": row[field] for i, row in enumerate(batch) for field in RECORD_FIELDS}
        values = ", ".join("(" + ", ".join(f":{field}_{i}" for field in RECORD_FIELDS) + ")" for i in range(len(batch)))
        db.execute(text(f"INSERT INTO player_career_records ({', '.join(RECORD_FIELDS)}) VALUES {values} "
                        f"ON CONFLICT (player_id, format) DO UPDATE SET {assignments}"), params)
        total += len(batch)
    return total


SYNC_IDENTITY_FIELDS = (
    "player_id", "source_player_id", "source_name", "source_url", "identity_method", "identity_evidence",
    "last_checked_at", "last_success_at", "last_match_date", "next_check_at", "last_error", "attempts",
)


def _sync_identity_row(player_id: str, payload: dict, evidence: dict, now: datetime) -> dict:
    last_match = max((record.get("last_match_date") or "" for record in payload["formats"]), default="") or None
    active = last_match and last_match >= (now.date() - timedelta(days=365)).isoformat()
    next_check = now + timedelta(days=1 if active else 30)
    # There are no credentials in identity evidence, only stable IDs/names/dates.
    return {
        "player_id": str(player_id), "source_player_id": payload["source_player_id"],
        "source_name": payload["identity"].get("name"), "source_url": payload["source_url"],
        "identity_method": evidence["method"], "identity_evidence": json.dumps(evidence),
        "last_checked_at": now.isoformat(), "last_success_at": now.isoformat(),
        "last_match_date": last_match, "next_check_at": next_check.isoformat(), "last_error": None, "attempts": 0,
    }


def save_sync_identities(db, identities: list[tuple[str, dict, dict]], *, now=None) -> int:
    """UPSERT verified identities in bounded batches in the caller's transaction.

    Repeated catalog aliases may resolve to one career owner. Last input wins,
    matching sequential saves without PostgreSQL's duplicate-conflict error.
    """
    now = now or datetime.now(timezone.utc)
    rows = list({str(pid): _sync_identity_row(pid, payload, evidence, now)
                 for pid, payload, evidence in identities}.values())
    assignments = ", ".join(f"{field} = excluded.{field}" for field in SYNC_IDENTITY_FIELDS if field != "player_id")
    for start in range(0, len(rows), 80):
        batch = rows[start:start + 80]
        params = {f"{field}_{i}": row[field] for i, row in enumerate(batch) for field in SYNC_IDENTITY_FIELDS}
        values = ", ".join("(" + ", ".join(f":{field}_{i}" for field in SYNC_IDENTITY_FIELDS) + ")" for i in range(len(batch)))
        db.execute(text(f"INSERT INTO career_sync_players ({', '.join(SYNC_IDENTITY_FIELDS)}) VALUES {values} "
                        f"ON CONFLICT (player_id) DO UPDATE SET {assignments}"), params)
    return len(rows)


def save_sync_identity(db, player_id: str, payload: dict, evidence: dict, *, now=None) -> None:
    save_sync_identities(db, [(player_id, payload, evidence)], now=now)
