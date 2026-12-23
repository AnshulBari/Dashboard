"""Combine independently verified summary formats without adding totals."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import json
import re
import unicodedata

from backend.providers.career_stats import validate_format


def _name(value):
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(value or "")) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", plain.casefold()).strip()


def _birthday(value):
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(value), pattern).date().isoformat()
        except ValueError:
            pass
    return None


def same_career_identity(left: dict, right: dict) -> bool:
    """Published names and a complete birth date must independently agree."""
    left_names = {_name(left.get("name")), _name(left.get("full_name"))} - {""}
    right_names = {_name(right.get("name")), _name(right.get("full_name"))} - {""}
    dob = _birthday(left.get("date_of_birth"))
    return bool(left_names & right_names and dob and dob == _birthday(right.get("date_of_birth")))


def fingerprint_career(payload: dict) -> dict:
    """Verification time and an earlier digest are not statistical revisions."""
    payload["fingerprint"] = hashlib.sha256(json.dumps(
        {key: value for key, value in payload.items() if key not in {"checked_at", "fingerprint"}},
        sort_keys=True).encode()).hexdigest()
    return payload


def merge_icc_fallback(primary: dict | None, official: dict, *, expected_icc_id: str,
                       expected_icc_identity: dict, primary_source_id: str | None = None,
                       primary_source_url: str | None = None, primary_identity: dict | None = None) -> dict:
    """Fill only absent formats with ICC records, preserving each source URL.

    A missing primary response may use its retained reviewed identity solely for
    queue bookkeeping. Every actual record then carries explicit ICC provenance.
    Network failures are handled by the caller; this function never fabricates
    counts or turns unavailable formats into zeros.
    """
    if (official.get("source") != "ICC" or str(official.get("source_player_id")) != str(expected_icc_id)
            or not same_career_identity(expected_icc_identity, official.get("identity") or {})):
        raise ValueError("Published ICC fallback identity changed; held for review")
    if primary is None:
        if not primary_source_id or not primary_source_url or not primary_identity:
            raise ValueError("A missing primary summary requires its retained reviewed identity")
        result = {"source": "Cricbuzz", "source_player_id": str(primary_source_id),
                  "source_url": primary_source_url, "checked_at": official["checked_at"],
                  "identity": deepcopy(primary_identity), "formats": []}
    else:
        if not same_career_identity(primary.get("identity") or {}, official["identity"]):
            raise ValueError("Career summary providers no longer identify the same player")
        result = deepcopy(primary)
    present = {record["format"] for record in result["formats"]}
    for record in official["formats"]:
        validate_format(record)
        if record["format"] == "T20":
            raise ValueError("ICC fallback must contain international formats only")
        if record["format"] in present:
            continue
        added = deepcopy(record)
        added.update({key: official[key] for key in ("source", "source_player_id", "source_url")})
        result["formats"].append(added)
        present.add(record["format"])
        result.get("rejected_formats", {}).pop(record["format"], None)
    if not result.get("rejected_formats"):
        result.pop("rejected_formats", None)
    return fingerprint_career(result)
