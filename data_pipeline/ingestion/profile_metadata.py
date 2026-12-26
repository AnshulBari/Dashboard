"""Bulk persistence of already identity-verified public player biographies.

The caller must verify every (player_id, payload) identity before calling this
helper. It does not resolve names or fetch providers, and it never commits the
caller's transaction. Missing fields retain the last verified value through the
same merge policy used by scheduled individual profile refreshes.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json

from sqlalchemy import bindparam, text

from backend.services.career_metadata import merge_profile, metadata_available
from backend.services.player_names import name_alias_rows, save_name_aliases


BATCH_SIZE = 80
PROFILE_COLUMNS = ("player_id", "fields", "field_sources", "fingerprint", "source_checked_at", "data_updated_at")
PLAYER_FIELDS = ("role", "batting_style", "bowling_style", "bowling_type", "date_of_birth", "full_name")


def _dialect(db):
    bind = db.get_bind() if hasattr(db, "get_bind") else db.engine
    return bind.dialect.name


def _upsert(db, rows, *, postgres):
    params = {f"{key}_{i}": row[key] for i, row in enumerate(rows) for key in PROFILE_COLUMNS}
    casts = {"player_id": "uuid", "fields": "json", "field_sources": "json",
             "source_checked_at": "timestamptz", "data_updated_at": "timestamptz"} if postgres else {}

    def parameter(key, i):
        value = f":{key}_{i}"
        return f"CAST({value} AS {casts[key]})" if key in casts else value

    values = ", ".join("(" + ", ".join(parameter(key, i) for key in PROFILE_COLUMNS) + ")"
                       for i in range(len(rows)))
    assignments = ", ".join(f"{key}=excluded.{key}" for key in PROFILE_COLUMNS if key != "player_id")
    db.execute(text(f"INSERT INTO player_profile_records ({', '.join(PROFILE_COLUMNS)}) VALUES {values} "
                    f"ON CONFLICT (player_id) DO UPDATE SET {assignments}"), params)


def _materialize(db, rows, *, postgres):
    params = {f"{key}_{i}": row.get(key) for i, row in enumerate(rows) for key in ("player_id", *PLAYER_FIELDS)}
    if postgres:
        # A VALUES-derived UUID/date otherwise becomes text when every bound
        # value in a column is a string or NULL. Cast explicitly at the source.
        values = ", ".join("(" + ", ".join(
            f"CAST(:player_id_{i} AS uuid)" if key == "player_id" else
            f"CAST(:date_of_birth_{i} AS date)" if key == "date_of_birth" else f":{key}_{i}"
            for key in ("player_id", *PLAYER_FIELDS)) + ")" for i in range(len(rows)))
        assignments = ", ".join(f"{key}=COALESCE(v.{key}, p.{key})" for key in PLAYER_FIELDS)
        db.execute(text(f"UPDATE players AS p SET {assignments} FROM (VALUES {values}) "
                        f"AS v(player_id, {', '.join(PLAYER_FIELDS)}) WHERE p.id=v.player_id"), params)
    else:
        # CASE works on SQLite versions predating UPDATE FROM. SQLite batches
        # are capped at 64 below, keeping repeated binds below older limits.
        assignments = ", ".join(f"{key}=CASE id " + " ".join(
            f"WHEN :player_id_{i} THEN COALESCE(:{key}_{i}, {key})" for i in range(len(rows))) + f" ELSE {key} END"
            for key in PLAYER_FIELDS)
        identifiers = ", ".join(f":player_id_{i}" for i in range(len(rows)))
        db.execute(text(f"UPDATE players SET {assignments} WHERE id IN ({identifiers})"), params)


def save_profiles_metadata(db, items: list[tuple[str, dict]]) -> int:
    """Merge in memory, then save at most 80 unique players per pair of writes.

    Returns the number of unique profiles whose verified fields/provenance
    changed. Replays still refresh source_checked_at but retain data_updated_at.
    Multiple payloads for one player merge in input order, preserving richer
    detail without PostgreSQL duplicate-conflict errors. Identity verification
    remains the caller's responsibility.
    """
    incoming = [(str(pid), payload) for pid, payload in items if payload.get("profile_fields")]
    if not incoming or not metadata_available(db):
        return 0
    identifiers = list(dict.fromkeys(pid for pid, _ in incoming))
    query = text(f"SELECT {', '.join(PROFILE_COLUMNS)} FROM player_profile_records "
                 "WHERE player_id IN :player_ids").bindparams(bindparam("player_ids", expanding=True))
    existing = {str(row["player_id"]): dict(row)
                for row in db.execute(query, {"player_ids": identifiers}).mappings()}
    now = datetime.now(timezone.utc).isoformat()
    merged = {}
    # Validate and merge every payload before the first write so an invalid
    # provenance record cannot leave a partly applied batch in this transaction.
    for pid, payload in incoming:
        merged[pid] = {"player_id": pid, **merge_profile(merged.get(pid, existing.get(pid)), payload, now=now)}
    changed = 0
    for pid, row in merged.items():
        old = existing.get(pid)
        if old and old["fingerprint"] == row["fingerprint"]:
            row["data_updated_at"] = old["data_updated_at"]
        else:
            changed += 1
    rows = list(merged.values())
    postgres = _dialect(db) == "postgresql"
    batch_size = BATCH_SIZE if postgres else 64
    named = [row for row in rows if json.loads(row["fields"]).get("display_name")]
    original_names = {}
    if named:
        names_query = text("SELECT id, canonical_name FROM players WHERE id IN :player_ids").bindparams(bindparam("player_ids", expanding=True))
        original_names = {str(row["id"]): row["canonical_name"]
                          for row in db.execute(names_query, {"player_ids": [row["player_id"] for row in named]}).mappings()}
    aliases = []
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        _upsert(db, batch, postgres=postgres)
        materialized = []
        for row in batch:
            fields = json.loads(row["fields"])
            materialized.append({"player_id": row["player_id"], **fields, "full_name": fields.get("display_name")})
            if fields.get("display_name"):
                aliases.extend(name_alias_rows(row["player_id"], [original_names.get(row["player_id"]), fields["display_name"], fields.get("legal_name")]))
        _materialize(db, materialized, postgres=postgres)
    if aliases:
        save_name_aliases(db, aliases)
    return changed
