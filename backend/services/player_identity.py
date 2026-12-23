"""Resolve metadata-only aliases without adding overlapping player careers."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import bindparam, text

from backend.player_identity_snapshot import PLAYER_DATA_LINKS
from backend.services.career_records import records_available

_PLAYER_FIELDS = """
    SELECT p.id, p.canonical_name, p.icc_id,
      CASE WHEN EXISTS (SELECT 1 FROM player_batting_stats s WHERE s.player_id = p.id)
             OR EXISTS (SELECT 1 FROM player_bowling_stats s WHERE s.player_id = p.id)
             OR EXISTS (SELECT 1 FROM match_batting_summary s WHERE s.player_id = p.id)
             OR EXISTS (SELECT 1 FROM match_bowling_summary s WHERE s.player_id = p.id)
             {career_presence}
           THEN 1 ELSE 0 END AS has_data
    FROM players p
"""


def _published_id(value) -> str:
    value = str(value or "").strip()
    return value if value.isdigit() and int(value) > 0 else ""


def _records(db, column: str, values: set[str]) -> dict[str, dict]:
    if not values:
        return {}
    career_presence = ("OR EXISTS (SELECT 1 FROM player_career_records s WHERE s.player_id = p.id)"
                       if records_available(db) else "")
    statement = text(_PLAYER_FIELDS.format(career_presence=career_presence) + f" WHERE p.{column} IN :values").bindparams(
        bindparam("values", expanding=True))
    rows = db.execute(statement, {"values": sorted(values)}).mappings().all()
    return {str(row["id"]): dict(row) for row in rows}


def resolve_player_data_ids(db, player_ids) -> dict[str, str]:
    """Resolve many aliases with bounded indexed queries, including short searches.

    Only entirely empty records can use a fallback. A player missing one format
    keeps their own identity, as do already-populated aliases whose aggregates
    may overlap. Exact published IDs require one data-bearing source; remaining
    reviewed register links also check both names before they may be used.
    """
    result = {str(identifier): str(identifier) for identifier in player_ids}
    valid = set()
    for identifier in result:
        try:
            UUID(identifier)
            valid.add(identifier)
        except ValueError:
            pass
    records = _records(db, "id", valid)
    empty = {identifier: row for identifier, row in records.items() if not row["has_data"]}
    if not empty:
        return result

    published = {_published_id(row["icc_id"]) for row in empty.values()} - {""}
    candidates = defaultdict(list)
    for identifier, row in _records(db, "icc_id", published).items():
        if row["has_data"]:
            candidates[_published_id(row["icc_id"])].append(identifier)
    for identifier, row in empty.items():
        matches = candidates[_published_id(row["icc_id"])]
        if len(matches) == 1:
            result[identifier] = matches[0]

    reviewed = {identifier: PLAYER_DATA_LINKS[identifier] for identifier in empty
                if result[identifier] == identifier and identifier in PLAYER_DATA_LINKS}
    donors = _records(db, "id", {row["source_id"] for row in reviewed.values()})
    for identifier, link in reviewed.items():
        original, donor = empty[identifier], donors.get(link["source_id"])
        if not donor or not donor["has_data"]:
            continue
        if original["canonical_name"] != link["name"] or donor["canonical_name"] != link["source_name"]:
            continue
        before, after = _published_id(original["icc_id"]), _published_id(donor["icc_id"])
        if before and after and before != after:
            continue
        result[identifier] = str(donor["id"])
    return result


def resolve_player_data_id(db, player_id: str) -> str:
    """Single-profile equivalent, preserving the requested ID in API responses."""
    return resolve_player_data_ids(db, [player_id])[str(player_id)]
