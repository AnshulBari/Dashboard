"""Readable published names without fuzzy matches or invented expansions."""

import re

from backend.player_names_snapshot import PUBLISHED_NAMES


_INITIALS = re.compile(r"^(?:[A-Z]\.?\s*){1,4}\s+\S")


def player_display_name(player_id, name: str | None, full_name: str | None = None) -> str | None:
    """Prefer an expanded catalog name, then an identity-verified ICC name.

    UUID lookup prevents a namesake or shared initials from borrowing somebody
    else's name. Unmatched records retain their recorded name; there is no
    surname/initial inference and no database write.
    """
    expanded = str(full_name or "").strip()
    if expanded and not _INITIALS.match(expanded):
        return expanded
    return PUBLISHED_NAMES.get(str(player_id)) or expanded or str(name or "").strip() or None


def attach_player_full_name(record: dict) -> dict:
    record["full_name"] = player_display_name(record.get("id"), record.get("name"), record.get("full_name"))
    return record
