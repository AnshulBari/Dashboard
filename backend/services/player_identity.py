"""Resolve reviewed player identities without rewriting original scorecards."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import bindparam, text

from backend.player_identity_snapshot import PLAYER_DATA_LINKS
from backend.services.career_records import records_available, metadata_available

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


def normalized_player_name(value: str) -> str:
    """Normalize punctuation only for lookup against already verified names."""
    return str(value or "").casefold().replace(".", "").replace(" ", "")


def literal_player_pattern(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _records(db, column: str, values: set[str]) -> dict[str, dict]:
    if not values:
        return {}
    career_presence = ("OR EXISTS (SELECT 1 FROM player_career_records s WHERE s.player_id = p.id)"
                       if records_available(db) else "")
    held_filter = (" AND p.id NOT IN (SELECT player_id FROM player_identity_reviews)"
                   if metadata_available(db, "review") else "")
    statement = text(_PLAYER_FIELDS.format(career_presence=career_presence) + f" WHERE p.{column} IN :values" + held_filter).bindparams(
        bindparam("values", expanding=True))
    rows = db.execute(statement, {"values": sorted(values)}).mappings().all()
    return {str(row["id"]): dict(row) for row in rows}


def identity_ctes(db) -> str:
    """One bounded, portable canonical map, shared by every statistics scope.

    Stored links are explicitly reviewed and flat. A self-link, dangling target,
    cycle or unflattened chain fails closed instead of following an arbitrary
    person. Held identities cannot bypass review through a stale link. Without
    the additive schema, this remains the legacy id-to-itself map.
    """
    if not metadata_available(db, "identity_links", "alias_player_id"):
        return """reviewed_player_links AS (
            SELECT id AS alias_player_id, id AS canonical_player_id FROM players WHERE 1=0
        ), player_identity_map AS (
            SELECT id AS player_id, id AS canonical_player_id FROM players
        )"""
    held = ("AND NOT EXISTS (SELECT 1 FROM player_identity_reviews h "
            "WHERE h.player_id=l.alias_player_id OR h.player_id=l.canonical_player_id)"
            if metadata_available(db, "review") else "")
    return f"""reviewed_player_links AS (
        SELECT l.alias_player_id, l.canonical_player_id
        FROM player_identity_links l
        JOIN players a ON a.id=l.alias_player_id JOIN players c ON c.id=l.canonical_player_id
        WHERE l.alias_player_id <> l.canonical_player_id
          AND NOT EXISTS (SELECT 1 FROM player_identity_links n WHERE n.alias_player_id=l.canonical_player_id)
          {held}
    ), player_identity_map AS (
        SELECT p.id AS player_id, COALESCE(l.canonical_player_id,p.id) AS canonical_player_id
        FROM players p LEFT JOIN reviewed_player_links l ON l.alias_player_id=p.id
    )"""


def _explicit_links(db, identifiers: set[str]) -> dict[str, str]:
    if not identifiers or not metadata_available(db, "identity_links", "alias_player_id"):
        return {}
    statement = text(f"""WITH {identity_ctes(db)}
        SELECT alias_player_id, canonical_player_id FROM reviewed_player_links
        WHERE alias_player_id IN :values""").bindparams(bindparam("values", expanding=True))
    return {str(row[0]): str(row[1]) for row in db.execute(statement, {"values": sorted(identifiers)})}


def resolve_player_data_ids(db, player_ids) -> dict[str, str]:
    """Resolve many aliases with bounded indexed queries, including short searches.

    Explicit reviewed links apply to populated aliases. Only entirely empty,
    unheld records can use the older fallback. A player missing one format keeps
    their own identity. Exact published IDs require one canonical data-bearing
    source; reviewed register links also check both names before use.
    """
    result = {str(identifier): str(identifier) for identifier in player_ids}
    valid = set()
    for identifier in result:
        try:
            UUID(identifier)
            valid.add(identifier)
        except ValueError:
            pass
    explicit = _explicit_links(db, valid)
    result.update(explicit)
    records = _records(db, "id", valid - set(explicit))
    empty = {identifier: row for identifier, row in records.items() if not row["has_data"]}
    if not empty:
        return result

    published = {_published_id(row["icc_id"]) for row in empty.values()} - {""}
    candidates = defaultdict(set)
    published_records = _records(db, "icc_id", published)
    published_links = _explicit_links(db, set(published_records))
    for identifier, row in published_records.items():
        if row["has_data"]:
            candidates[_published_id(row["icc_id"])].add(published_links.get(identifier, identifier))
    for identifier, row in empty.items():
        matches = candidates[_published_id(row["icc_id"])]
        if len(matches) == 1:
            result[identifier] = next(iter(matches))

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
    # Empty historical fallbacks can point at a newly reviewed alias. Flatten
    # that final hop through the same explicit, cycle-safe identity contract.
    final_links = {**explicit, **_explicit_links(db, {target for target in result.values()} - set(explicit))}
    return {identifier: final_links.get(target, target) for identifier, target in result.items()}


def resolve_player_data_id(db, player_id: str) -> str:
    """Single-profile equivalent, returning the reviewed canonical data owner."""
    return resolve_player_data_ids(db, [player_id])[str(player_id)]
