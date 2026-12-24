"""Verified profile facts. No provider calls on a public request."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import text

from backend.services.career_records import metadata_available

FIELDS = {"role", "role_detail", "batting_style", "bowling_style", "bowling_type", "date_of_birth"}


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def _priority(source, field):
    if source.get("representation") == "catalog":
        return 1
    return (3 if source.get("source") == "Cricbuzz" else 2) if field == "role_detail" else (3 if source.get("source") == "ICC" else 2)


def merge_profile(existing, payload, *, now=None):
    """Lower-detail catalogs may fill gaps, but cannot erase a verified subtype."""
    now = now or datetime.now(timezone.utc).isoformat()
    fields = dict(_json((existing or {}).get("fields")))
    sources = dict(_json((existing or {}).get("field_sources")))
    incoming = payload.get("profile_fields", {})
    source = payload.get("profile_fields_source", {})
    if not source.get("source_url") or not source.get("source_player_id"):
        raise ValueError("Profile facts require published identity provenance")
    for key in FIELDS:
        value = incoming.get(key)
        if value is not None and value != "" and (key not in fields or _priority(source, key) >= _priority(sources.get(key, {}), key)):
            fields[key], sources[key] = value, source
    fingerprint = hashlib.sha256(json.dumps([fields, sources], sort_keys=True).encode()).hexdigest()
    return {"fields": json.dumps(fields, sort_keys=True), "field_sources": json.dumps(sources, sort_keys=True),
            "fingerprint": fingerprint, "source_checked_at": payload.get("checked_at") or now,
            "data_updated_at": (existing or {}).get("data_updated_at") if (existing or {}).get("fingerprint") == fingerprint else now}


def save_profile_metadata(db, player_id, payload):
    if not payload.get("profile_fields") or not metadata_available(db):
        return False
    old = db.execute(text("SELECT * FROM player_profile_records WHERE player_id=:id"), {"id": str(player_id)}).mappings().first()
    row = {"player_id": str(player_id), **merge_profile(old, payload)}
    db.execute(text("""INSERT INTO player_profile_records
        (player_id, fields, field_sources, fingerprint, source_checked_at, data_updated_at)
        VALUES (:player_id,:fields,:field_sources,:fingerprint,:source_checked_at,:data_updated_at)
        ON CONFLICT (player_id) DO UPDATE SET fields=excluded.fields, field_sources=excluded.field_sources,
        fingerprint=excluded.fingerprint, source_checked_at=excluded.source_checked_at, data_updated_at=excluded.data_updated_at"""), row)
    fields = _json(row["fields"])
    # Existing role filters read players. Keep the broad published role there;
    # subtype and per-field provenance remain in the additive metadata record.
    materialized = {key: value for key, value in fields.items() if key != "role_detail"}
    if materialized:
        db.execute(text("UPDATE players SET " + ", ".join(f"{key}=:{key}" for key in sorted(materialized)) + " WHERE id=:id"),
                   {"id": str(player_id), **materialized})
    return old is None or old["fingerprint"] != row["fingerprint"]


def profile_metadata(db, player_id):
    if not metadata_available(db):
        return {}
    row = db.execute(text("SELECT fields, field_sources, source_checked_at FROM player_profile_records WHERE player_id=:id"),
                     {"id": str(player_id)}).mappings().first()
    if not row:
        return {}
    fields, sources = _json(row["fields"]), _json(row["field_sources"])
    return {**fields, "profile_field_sources": sources,
            "profile_checked_at": str(row["source_checked_at"]),
            "profile_source_url": next((source["source_url"] for source in sources.values() if source.get("source_url")), None)}


def profile_revision(db):
    if not metadata_available(db):
        return None
    query = "SELECT MAX(data_updated_at) FROM player_profile_records"
    if metadata_available(db, "review"):
        query = "SELECT MAX(revision) FROM (SELECT MAX(data_updated_at) AS revision FROM player_profile_records UNION ALL SELECT MAX(created_at) AS revision FROM player_identity_reviews) changes"
    return db.execute(text(query)).scalar()


def career_spans(db, player_id, scope):
    if not metadata_available(db, "career", "first_match_date"):
        return []
    formats = ("Test", "ODI", "T20I") if scope in {"INTL", "International"} else (scope,)
    rows = db.execute(text("""SELECT format, first_match_date, last_match_date, source, source_url
        FROM player_career_records WHERE player_id=:id ORDER BY format"""), {"id": str(player_id)}).mappings()
    return [{"format": row["format"], "first_match_date": str(row["first_match_date"]) if row["first_match_date"] else None,
             "last_match_date": str(row["last_match_date"]) if row["last_match_date"] else None,
             "source": row["source"], "source_url": row["source_url"]} for row in rows if row["format"] in formats]


def identity_review(db, player_id):
    if not metadata_available(db, "review"):
        return None
    reason = db.execute(text("SELECT reason FROM player_identity_reviews WHERE player_id=:id"), {"id": str(player_id)}).scalar()
    return {"status": "under_review", "message": reason} if reason else None
