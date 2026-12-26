"""Preview/apply published professional names and explicitly reviewed aliases.

Reuses previously validated source snapshots; no provider requests, fuzzy merges,
scorecard rewrites or arithmetic changes. Apply is transactional and backed up.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.orm import Session

from backend.services.career_records import clear_schema_cache
from backend.services.player_names import clean_player_name, compact_name, decoded_fields, name_alias_rows, save_name_aliases
from data_pipeline.ingestion.career_summaries import RECORD_FIELDS, SYNC_IDENTITY_FIELDS, birthday, identity_matches, save_snapshots
from data_pipeline.ingestion.profile_metadata import save_profiles_metadata

REFERENCE = ROOT / "data/reference/player-name-resolutions.json"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def verified_names(player, queue, records, snapshot):
    """Consume a retained verified binding, never infer a new one from initials."""
    if not snapshot or not queue:
        return None
    identity = snapshot.get("identity") or {}
    professional = clean_player_name(identity.get("name"))
    legal = clean_player_name(identity.get("full_name"))
    source, sid = snapshot.get("source"), str(snapshot.get("source_player_id"))
    if not professional or compact_name(queue.get("source_name")) != compact_name(professional):
        return None
    evidence = decoded_fields(queue.get("identity_evidence"))
    expected_source = evidence.get("source_provider") or ("ICC" if "icc-cricket.com" in queue.get("source_url", "") else "Cricbuzz")
    if source != expected_source or str(queue.get("source_player_id")) != sid or not identity_matches(evidence, snapshot):
        return None
    # The snapshot must be an already imported career source, not a portrait or
    # a search candidate. Full-name agreement checks its retained source record.
    imported = [r for r in records if r["source"] == source and str(r["source_player_id"]) == sid]
    if not imported or not any(compact_name(r.get("source_name")) in {compact_name(professional), compact_name(legal)} for r in imported):
        return None
    previous_dob, source_dob = birthday(player.get("date_of_birth")), birthday(identity.get("date_of_birth"))
    if previous_dob and source_dob and previous_dob != source_dob:
        return None
    if not snapshot.get("source_url", "").startswith(("https://www.cricbuzz.com/", "https://www.icc-cricket.com/")):
        return None
    return {"display_name": professional, "legal_name": legal}


def name_payload(names, source, sid, url, checked):
    return {"profile_fields": names, "checked_at": checked,
            "profile_fields_source": {"source": source, "source_player_id": str(sid),
                "source_url": url, "representation": "profile", "name_identity_verified": True,
                "name_review": "published-names-v1"}}


def validate_links(db, reference, players, records, existing):
    blocked = set(reference["blocked_player_ids"])
    approved = reference["approved_links"]
    aliases = {item["alias_player_id"] for item in approved}
    destinations = {item["canonical_player_id"] for item in approved}
    if aliases & destinations or len(aliases) != len(approved):
        raise ValueError("Identity links must be unique and flat")
    copies = []
    for item in approved:
        alias, canonical = item["alias_player_id"], item["canonical_player_id"]
        if alias == canonical or alias in blocked or canonical in blocked or alias not in players or canonical not in players:
            raise ValueError("Missing or held reviewed identity")
        if alias in existing and existing[alias] != canonical:
            raise ValueError("An existing reviewed link has a different target")
        if canonical in existing:
            raise ValueError("Canonical identity cannot itself be an alias")
        group = [r for r in records if str(r["player_id"]) in {alias, canonical}]
        for row in group:
            if str(row["source_player_id"]) != str(item["source_ids"].get(row["source"])):
                raise ValueError(f"Reviewed source binding changed: {item['display_name']}")
        canonical_formats = {r["format"] for r in group if str(r["player_id"]) == canonical}
        legacy_formats = {r[0] for r in db.execute(text("""SELECT format FROM player_batting_stats WHERE player_id IN (:a,:c)
            UNION SELECT format FROM player_bowling_stats WHERE player_id IN (:a,:c)"""), {"a": alias, "c": canonical})}
        for fmt in legacy_formats - canonical_formats:
            candidates = [r for r in group if r["format"] == fmt]
            if not candidates:
                raise ValueError(f"Full career source missing for reviewed group: {item['display_name']} {fmt}")
            selected = dict(candidates[0]); selected["player_id"] = canonical
            for key in ("missing_fields",):
                if not isinstance(selected[key], str):
                    selected[key] = json.dumps(selected[key])
            copies.append({key: selected[key] for key in RECORD_FIELDS})
        # Shared physical innings may occur twice but must agree before linking.
        for table, fields in (("match_batting_summary", ("runs", "balls", "fours", "sixes", "is_not_out")),
                              ("match_bowling_summary", ("wickets", "balls_bowled", "runs_conceded", "maidens"))):
            conflict = " OR ".join(f"a.{key} IS DISTINCT FROM c.{key}" for key in fields)
            # IS DISTINCT FROM is supported by PostgreSQL and modern SQLite.
            count = db.execute(text(f"""SELECT COUNT(*) FROM {table} a JOIN {table} c
                ON a.match_id=c.match_id AND a.innings_id=c.innings_id
                WHERE a.player_id=:a AND c.player_id=:c AND ({conflict})"""), {"a": alias, "c": canonical}).scalar()
            if count:
                raise ValueError(f"Conflicting original innings: {item['display_name']}")
    return copies


def build_plan(db, reference):
    players = {str(row["id"]): dict(row) for row in db.execute(text("SELECT id,canonical_name,full_name,country,date_of_birth FROM players")).mappings()}
    queue = {str(row["player_id"]): dict(row) for row in db.execute(text("SELECT * FROM career_sync_players")).mappings()}
    records = [dict(row) for row in db.execute(text("SELECT * FROM player_career_records")).mappings()]
    by_player = {}
    for record in records:
        by_player.setdefault(str(record["player_id"]), []).append(record)
    blocked = set(reference["blocked_player_ids"]) | {str(row[0]) for row in db.execute(text("SELECT player_id FROM player_identity_reviews"))}
    items, reasons = {}, Counter()
    for pid, player in players.items():
        if pid in blocked:
            reasons["identity_under_review"] += 1
            continue
        binding = queue.get(pid)
        if not binding:
            reasons["no_verified_source_binding"] += 1
            continue
        evidence = decoded_fields(binding.get("identity_evidence"))
        provider = evidence.get("source_provider") or ("ICC" if "icc-cricket.com" in binding.get("source_url", "") else "Cricbuzz")
        # Both values were persisted when this exact identity passed the career
        # importer: the queue retains the professional name, career rows the
        # legal full name. Reusing these avoids opening 5,000 source-cache files.
        primary = next((r for r in by_player.get(pid, []) if r["source"] == provider
                        and str(r["source_player_id"]) == str(binding["source_player_id"])), None)
        snapshot = ({"source": provider, "source_player_id": str(binding["source_player_id"]),
            "source_url": primary["source_url"], "checked_at": str(primary["source_checked_at"]),
            "identity": {"name": binding["source_name"], "full_name": primary["source_name"],
                         "country": primary["source_country"], "date_of_birth": str(player.get("date_of_birth") or "")}}
                    if primary else None)
        names = verified_names(player, binding, by_player.get(pid, []), snapshot)
        if not names:
            reasons["source_requires_review_or_cache_unavailable"] += 1
            continue
        items[pid] = name_payload(names, provider, binding["source_player_id"], snapshot["source_url"], snapshot.get("checked_at"))
    # Nine independent reviews can also approve a professional name where an
    # old alias queue lacked the correct binding. Only exact reviewed UUIDs.
    for decision in reference["display_names"]:
        pid = decision["player_id"]
        if pid in blocked or pid not in players:
            raise ValueError("Reviewed name target is missing or held")
        selected = next((r for r in by_player.get(pid, []) if str(r["source_player_id"]) == str(decision["source_ids"].get(r["source"]))), None)
        if not selected:
            raise ValueError(f"Reviewed name has no agreeing career source: {decision['display_name']}")
        existing_names = items.get(pid, {}).get("profile_fields", {})
        legal = existing_names.get("legal_name") or selected.get("source_name")
        items[pid] = name_payload({"display_name": decision["display_name"], "legal_name": legal},
            selected["source"], selected["source_player_id"], selected["source_url"], str(selected["source_checked_at"]))
    existing = {str(r[0]): str(r[1]) for r in db.execute(text("SELECT alias_player_id,canonical_player_id FROM player_identity_links"))}
    copies = validate_links(db, reference, players, records, existing)
    aliases = [row for pid, _ in items.items() for row in name_alias_rows(pid, [players[pid].get("full_name")])]
    for decision in reference["display_names"]:
        aliases.extend(name_alias_rows(decision["player_id"], decision["aliases"]))
    for decision in reference["approved_links"]:
        alias, target = decision["alias_player_id"], decision["canonical_player_id"]
        items[alias] = items[target]
        aliases.extend(name_alias_rows(target, [players[alias]["canonical_name"], *decision["aliases"]]))
        aliases.extend(name_alias_rows(alias, [players[alias]["canonical_name"], *decision["aliases"]]))
    return {"items": list(items.items()), "aliases": aliases, "copies": copies,
            "links": reference["approved_links"], "skipped": dict(reasons),
            "name_changes": sum(players[pid]["full_name"] != payload["profile_fields"]["display_name"] for pid, payload in items.items())}


def backup(db, plan, path):
    ids = [pid for pid, _ in plan["items"]]
    original = {}
    for table, column in (("players", "id"), ("player_profile_records", "player_id"),
                          ("player_name_mappings", "player_id"), ("career_sync_players", "player_id"),
                          ("player_career_records", "player_id"), ("player_identity_links", "alias_player_id")):
        statement = text(f"SELECT * FROM {table} WHERE {column} IN :ids").bindparams(bindparam("ids", expanding=True))
        original[table] = [dict(row) for row in db.execute(statement, {"ids": ids}).mappings()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(original, default=str, ensure_ascii=False), encoding="utf-8")


def apply_plan(db, plan):
    changed = save_profiles_metadata(db, plan["items"])
    save_name_aliases(db, plan["aliases"])
    if plan["copies"]:
        save_snapshots(db, plan["copies"])
    cast = "CAST(:evidence AS json)" if db.get_bind().dialect.name == "postgresql" else ":evidence"
    for decision in plan["links"]:
        alias, canonical = decision["alias_player_id"], decision["canonical_player_id"]
        db.execute(text(f"""INSERT INTO player_identity_links(alias_player_id,canonical_player_id,evidence,created_at)
            VALUES (:alias,:canonical,{cast},:now) ON CONFLICT(alias_player_id) DO NOTHING"""),
            {"alias": alias, "canonical": canonical, "evidence": json.dumps(decision),
             "now": datetime.now(timezone.utc).isoformat()})
        # Keep one existing verified queue binding. If the data owner has none,
        # transfer the exact retained alias binding before removing duplicates.
        remaining = ", ".join(SYNC_IDENTITY_FIELDS[1:])
        db.execute(text(f"""INSERT INTO career_sync_players(player_id,{remaining})
            SELECT :canonical,{remaining} FROM career_sync_players WHERE player_id=:alias
            ON CONFLICT(player_id) DO NOTHING"""), {"alias": alias, "canonical": canonical})
        db.execute(text("DELETE FROM career_sync_players WHERE player_id=:alias"), {"alias": alias})
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg2://", 1))
    clear_schema_cache()
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        plan = build_plan(db, read_json(REFERENCE))
        report = {"checked_at": now.isoformat(), "applied": args.apply, "verified_name_records": len(plan["items"]),
                  "display_name_changes": plan["name_changes"], "reviewed_identity_links": len(plan["links"]),
                  "copied_full_source_formats": len(plan["copies"]), "skipped": plan["skipped"]}
        if args.apply:
            path = ROOT / "data/processed" / f"crease-player-names-backup-{now.strftime('%Y%m%dT%H%M%S')}.json"
            backup(db, plan, path)
            report["metadata_changes"] = apply_plan(db, plan)
            db.commit()
            report["backup"] = str(path.relative_to(ROOT))
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
    engine.dispose()


if __name__ == "__main__":
    main()
