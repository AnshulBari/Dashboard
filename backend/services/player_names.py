"""Persist published name variants without inventing player identities."""
from __future__ import annotations

import json
import re
import unicodedata
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text


def clean_player_name(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if not value or len(value) > 300 or re.search(r"[<>\x00-\x1f]", value):
        return None
    return None if value.casefold() in {"unknown", "not available", "not recorded", "n/a", "player"} else value


def compact_name(value):
    plain = "".join(char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]", "", plain.casefold())


def name_alias_rows(player_id, names, *, source_id=None):
    """Per-player namespaces let genuine namesakes retain the same alias text."""
    unique = {}
    for name in names:
        cleaned = clean_player_name(name)
        if cleaned and compact_name(cleaned):
            unique.setdefault(compact_name(cleaned), cleaned)
    return [{"id": str(uuid5(NAMESPACE_URL, f"https://crease.app/players/{player_id}/names/{key}")),
             "player_id": str(player_id), "source": f"pname:{player_id}",
             "source_id": str(source_id) if source_id is not None else None,
             "name_variant": name, "confidence": 1.0}
            for key, name in unique.items()]


def save_name_aliases(db, rows):
    fields = ("id", "player_id", "source", "source_id", "name_variant", "confidence")
    # Duplicate aliases from multiple source payloads are benign; they are not
    # an instruction to change an existing alias's owner.
    rows = list({row["id"]: row for row in rows}.values())
    for start in range(0, len(rows), 80):
        batch = rows[start:start + 80]
        params = {f"{key}_{i}": row[key] for i, row in enumerate(batch) for key in fields}
        values = ", ".join("(" + ", ".join(f":{key}_{i}" for key in fields) + ")" for i in range(len(batch)))
        db.execute(text(f"INSERT INTO player_name_mappings ({', '.join(fields)}) VALUES {values} ON CONFLICT DO NOTHING"), params)
    return len(rows)


def decoded_fields(value):
    return json.loads(value) if isinstance(value, str) else (value or {})
