"""Verified profile facts. No provider calls on a public request."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import text

from backend.services.career_records import metadata_available
from backend.services.player_names import clean_player_name, name_alias_rows, save_name_aliases

FIELDS = {"role", "role_detail", "batting_style", "bowling_style", "bowling_type", "date_of_birth", "display_name", "legal_name"}
PLAYER_FIELDS = {"role", "batting_style", "bowling_style", "bowling_type", "date_of_birth"}


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def _priority(source, field):
    # A reviewed national-board correction takes precedence over a conflicting
    # syndicated birth date. The binding itself is verified before import.
    if field == "date_of_birth" and source.get("source") == "PCB" and source.get("review_reference"):
        return 4
    if field in {"display_name", "legal_name"} and source.get("representation") == "search":
        return 0
    if source.get("representation") == "catalog":
        return 1
    return (3 if source.get("source") == "Cricbuzz" else 2) if field in {"role_detail", "display_name"} else (3 if source.get("source") == "ICC" else 2)


def merge_profile(existing, payload, *, now=None):
    """Lower-detail catalogs may fill gaps, but cannot erase a verified subtype."""
    now = now or datetime.now(timezone.utc).isoformat()
    fields = dict(_json((existing or {}).get("fields")))
    sources = dict(_json((existing or {}).get("field_sources")))
    incoming = dict(payload.get("profile_fields", {}))
    identity = payload.get("identity") or {}
    incoming.setdefault("display_name", identity.get("name"))
    incoming.setdefault("legal_name", identity.get("full_name"))
    source = payload.get("profile_fields_source", {})
    if not source.get("source_url") or not source.get("source_player_id"):
        raise ValueError("Profile facts require published identity provenance")
    for key in FIELDS:
        value = incoming.get(key)
        field_source = source
        if key in {"display_name", "legal_name"}:
            previous = sources.get(key, {})
            locked_source = (previous.get("name_identity_verified") is True
                             and previous.get("source") == source.get("source")
                             and str(previous.get("source_player_id")) == str(source.get("source_player_id")))
            if not source.get("name_identity_verified") and not locked_source:
                continue  # A newly fetched surname/initial is not identity proof.
            value = clean_player_name(value)
            field_source = {**source, "name_identity_verified": True}
        if value is not None and value != "" and (key not in fields or _priority(source, key) >= _priority(sources.get(key, {}), key)):
            fields[key], sources[key] = value, field_source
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
    materialized = {key: value for key, value in fields.items() if key in PLAYER_FIELDS}
    if fields.get("display_name"):
        materialized["full_name"] = fields["display_name"]
    if materialized:
        db.execute(text("UPDATE players SET " + ", ".join(f"{key}=:{key}" for key in sorted(materialized)) + " WHERE id=:id"),
                   {"id": str(player_id), **materialized})
    if fields.get("display_name"):
        original = db.execute(text("SELECT canonical_name FROM players WHERE id=:id"), {"id": str(player_id)}).scalar()
        save_name_aliases(db, name_alias_rows(player_id, [original, fields["display_name"], fields.get("legal_name")],
                                            source_id=payload.get("source_player_id")))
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
    sources = ["SELECT MAX(data_updated_at) AS revision FROM player_profile_records"]
    if metadata_available(db, "review"):
        sources.append("SELECT MAX(created_at) AS revision FROM player_identity_reviews")
    if metadata_available(db, "identity_links"):
        sources.append("SELECT MAX(created_at) AS revision FROM player_identity_links")
    if metadata_available(db, "identity_splits", "anchor_player_id"):
        sources.append("SELECT MAX(created_at) AS revision FROM player_identity_splits")
    if metadata_available(db, "match_classification", "match_id"):
        sources.append("SELECT MAX(reviewed_at) AS revision FROM match_classification_reviews")
    query = "SELECT MAX(revision) FROM (" + " UNION ALL ".join(sources) + ") changes"
    return db.execute(text(query)).scalar()


def career_spans(db, player_id, scope, *, resolved=False):
    if not metadata_available(db, "career", "first_match_date"):
        return []
    from backend.services.career_records import career_ctes
    from backend.services.player_identity import resolve_player_data_id

    player_id = str(player_id) if resolved else resolve_player_data_id(db, str(player_id))
    formats = ("Test", "ODI", "T20I") if scope in {"INTL", "International"} else (scope,)
    rows = db.execute(text(f"""WITH {career_ctes(db, player_param='span_player_id')}
        SELECT format, first_match_date, last_match_date, source, source_url
        FROM career_selected_sources WHERE canonical_player_id=:span_player_id ORDER BY format"""),
        {"span_player_id": player_id}).mappings()
    return [{"format": row["format"], "first_match_date": str(row["first_match_date"]) if row["first_match_date"] else None,
             "last_match_date": str(row["last_match_date"]) if row["last_match_date"] else None,
             "source": row["source"], "source_url": row["source_url"]} for row in rows if row["format"] in formats]


def identity_review(db, player_id):
    if not metadata_available(db, "review"):
        return None
    reason = db.execute(text("SELECT reason FROM player_identity_reviews WHERE player_id=:id"), {"id": str(player_id)}).scalar()
    if not reason:
        return None
    if metadata_available(db, "identity_splits", "anchor_player_id"):
        rows = db.execute(text("""SELECT DISTINCT p.id,
            COALESCE(NULLIF(TRIM(p.full_name),''),p.canonical_name) AS name,p.country,p.role
            FROM player_identity_splits s JOIN players p ON p.id=s.canonical_player_id
            WHERE s.anchor_player_id=:id AND s.anchor_player_id<>s.canonical_player_id
              AND NOT EXISTS (SELECT 1 FROM player_identity_reviews h WHERE h.player_id=p.id)
            ORDER BY name,p.id"""), {"id": str(player_id)}).mappings().all()
        if len(rows) >= 2:
            profiles = [{**dict(row), "id": str(row["id"]), "formats": []} for row in rows]
            if metadata_available(db, "career", "format"):
                from sqlalchemy import bindparam
                statement = text("SELECT player_id,format FROM player_career_records WHERE player_id IN :ids ORDER BY format").bindparams(bindparam("ids", expanding=True))
                formats = {}
                for owner, fmt in db.execute(statement, {"ids": [profile["id"] for profile in profiles]}):
                    formats.setdefault(str(owner), []).append(fmt)
                for profile in profiles:
                    profile["formats"] = formats.get(profile["id"], [])
            return {"status": "identity_split", "message": "This historical entry combined different players. Choose the player you want to view.", "profiles": profiles}
    return {"status": "under_review", "message": reason}
