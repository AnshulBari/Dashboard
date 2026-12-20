"""Import verified ICC technique and role metadata; no career/team totals change.

Preview and save a reviewed reference:
    python scripts/backfill_player_profiles.py --refresh
Apply that reference to DATABASE_URL (or the local SQLite default):
    python scripts/backfill_player_profiles.py --apply
The apply operation skips identities renamed since review and writes a rollback
file containing the previous values before starting its database transaction.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

from sqlalchemy import text

from backend.providers.icc_profiles import ICCProfilesProvider
from backend.services.player_profiles import index_profiles, name_key, published_fields, resolve_profile
from backend.utils.player_images import get_player_image_id


FIELDS = ("icc_id", "batting_style", "bowling_style", "bowling_type", "role")


def register_aliases():
    register = ROOT / "data/reference/cricsheet-register"
    espn_ids = defaultdict(set)
    names = defaultdict(set)
    with (register / "people.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            for field in ("key_cricinfo", "key_cricinfo_2", "key_cricinfo_3"):
                if row.get(field):
                    espn_ids[row["identifier"]].add(row[field])
            names[row["identifier"]].update((row["name"], row["unique_name"]))
    with (register / "names.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            names[row["identifier"]].add(row["name"])
    result = defaultdict(set)
    for identifier, variants in names.items():
        # Generic one-word aliases like "Cummins" can belong to someone else
        # in another provider's catalog. Keep exact complete-name variants.
        safe = {name for name in variants if len(name_key(name).split()) >= 2}
        for espn in espn_ids[identifier]:
            result[espn].update(safe)
    return result


def build_reference(db, catalog):
    profiles, names = index_profiles(catalog)
    players = [dict(row._mapping) for row in db.execute(text("""
        SELECT p.id, p.canonical_name, p.full_name, p.country, p.icc_id,
               CASE WHEN t.team_type = 'national' THEN COALESCE(NULLIF(t.country, ''), t.canonical_name)
                    ELSE NULL END AS profile_country
        FROM players p LEFT JOIN teams t ON t.id = p.team_id
    """))]
    aliases = defaultdict(set)
    for pid, variant in db.execute(text("SELECT player_id, name_variant FROM player_name_mappings")):
        aliases[str(pid)].add(variant)
    teams = defaultdict(set)
    nationalities = defaultdict(set)
    for row in db.execute(text("""
        WITH represented AS (
            SELECT player_id, batting_team_id AS team_id FROM match_batting_summary
            UNION SELECT player_id, bowling_team_id FROM match_bowling_summary
            UNION SELECT player_id, team_id FROM player_team_affiliations
            UNION SELECT id, team_id FROM players WHERE team_id IS NOT NULL
        )
        SELECT r.player_id, t.canonical_name, t.country, t.team_type
        FROM represented r JOIN teams t ON t.id = r.team_id
    """)):
        teams[str(row.player_id)].add(row.canonical_name)
        if row.team_type == "national":
            nationalities[str(row.player_id)].add(row.country or row.canonical_name)
    registered = register_aliases()
    result = {}
    unresolved = []
    for player in players:
        pid = str(player["id"])
        espn = get_player_image_id(player["canonical_name"], player["full_name"], pid)
        variants = aliases[pid] | registered.get(espn, set())
        matched = resolve_profile(player, variants, profiles, names, teams[pid], nationalities[pid])
        if matched is None:
            unresolved.append(player["canonical_name"])
            continue
        fields = published_fields(matched)
        if len(fields) <= 1:
            continue
        result[pid] = {
            "name": player["canonical_name"], "source_name": matched["name"],
            "nationality": matched.get("nationality"), "source_updated": matched.get("last_updated"),
            **fields,
        }
    return {
        "source": "ICC official player profiles", "source_url": ICCProfilesProvider.BASE_URL,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "catalog_players": len(players), "matched_players": len(result),
        "players": dict(sorted(result.items())), "unresolved_names": sorted(unresolved),
    }


def apply_reference(db, reference):
    changes = []
    current_players = {str(row["id"]): row for row in db.execute(text("""
        SELECT id, canonical_name, icc_id, batting_style, bowling_style, bowling_type, role
        FROM players
    """)).mappings()}
    for pid, profile in reference["players"].items():
        current = current_players.get(pid)
        if not current or current["canonical_name"] != profile["name"]:
            continue
        update = {field: profile[field] for field in FIELDS
                  if profile.get(field) and profile[field] != current[field]}
        if update:
            changes.append({"id": pid, "name": current["canonical_name"],
                            "previous": {field: current[field] for field in update}, "update": update})
    backup = Path(tempfile.gettempdir()) / f"crease-player-profiles-rollback-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}.json"
    backup.write_text(json.dumps(changes, indent=2), encoding="utf-8")
    # Group identical column sets. A VALUES CTE sends each batch in one round
    # trip rather than thousands of individual updates to the remote database.
    batches = defaultdict(list)
    for change in changes:
        columns = tuple(sorted(change["update"]))
        batches[columns].append({"id": change["id"], "name": change["name"], **change["update"]})
    for columns, rows in batches.items():
        for start in range(0, len(rows), 128):
            batch = rows[start:start + 128]
            fields = ("id", "name", *columns)
            params = {f"{field}_{index}": row[field]
                      for index, row in enumerate(batch) for field in fields}
            values = ", ".join("(" + ", ".join(f":{field}_{index}" for field in fields) + ")"
                               for index in range(len(batch)))
            assignments = ", ".join(f"{column} = u.{column}" for column in columns)
            db.execute(text(f"""
                WITH updates ({', '.join(fields)}) AS (VALUES {values})
                UPDATE players SET {assignments} FROM updates u
                WHERE CAST(players.id AS TEXT) = u.id AND players.canonical_name = u.name
            """), params)
    db.commit()
    return {"updated": len(changes), "rollback_file": str(backup)}


def main():
    load_dotenv(ROOT / ".env")
    from backend.utils.database import SessionLocal, engine, init_db
    if engine.dialect.name == "sqlite":
        init_db()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--catalog-path", type=Path)
    parser.add_argument("--reference", type=Path, default=ROOT / "data/reference/player_profiles.json")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.refresh or args.catalog_path:
            catalog = (json.loads(args.catalog_path.read_text(encoding="utf-8"))["players"]
                       if args.catalog_path else ICCProfilesProvider().fetch_catalog())
            reference = build_reference(db, catalog)
            args.reference.write_text(json.dumps(reference, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        else:
            reference = json.loads(args.reference.read_text(encoding="utf-8"))
        report = {key: reference[key] for key in ("catalog_players", "matched_players", "fetched_at")}
        report.update({field: sum(bool(row.get(field)) for row in reference["players"].values())
                       for field in ("batting_style", "bowling_style", "role")})
        if args.apply:
            report.update(apply_reference(db, reference))
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
