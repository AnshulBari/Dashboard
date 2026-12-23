"""Preview/apply identity-checked public career snapshots independently of matches.

All network acquisition is resumable and performed separately from this command.
This import requires a candidate identity plan and cached, validated provider
payloads. It never adds provider totals to match-derived totals, merges players,
or writes the legacy statistics/baseline tables. Run without --apply first.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import text, bindparam

from backend.services.player_identity import resolve_player_data_ids
from backend.providers.career_merge import merge_icc_fallback, fingerprint_career, same_career_identity
from data_pipeline.ingestion.career_summaries import (
    birthday, identity_matches, save_snapshots, save_sync_identities, snapshot_rows,
)


def _load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def resolve_cached(player, evidence, cb_folder, icc_folder):
    candidates = [p for sid in evidence.get("source_candidates", [])
                  if evidence.get("source_provider") != "ICC" and (p := _load(cb_folder / (str(sid) + ".json"))) and identity_matches(evidence, p)]
    if len(candidates) > 1:
        # Birth dates are useful corroboration for namesakes, rather than a
        # reason to discard an otherwise unique published identity: public
        # crosswalk metadata itself contains incomplete/conflicting dates.
        dates = {birthday(row.get("dob")) for row in [*evidence.get("icc_evidence", []),
                                                       *evidence.get("wiki_evidence", [])]} - {None}
        corroborated = [p for p in candidates if birthday(p["identity"].get("date_of_birth")) in dates]
        if len(corroborated) != 1:
            return None, None, "ambiguous published identities"
        candidates = corroborated
    cb = candidates[0] if candidates else None
    icc_ids = {str(e["id"]) for e in evidence.get("icc_evidence", [])}
    if player.get("icc_id"):
        icc_ids.add(str(player["icc_id"]))
    official = []
    for sid in sorted(icc_ids):
        payload = _load(icc_folder / (sid + ".json"))
        if payload is None:
            continue
        icc_evidence = {**evidence, "source_candidates": [sid], "source_provider": "ICC",
                        "method": "existing_icc_id" if str(player.get("icc_id")) == sid else "icc_alias_country",
                        # Candidate ICC metadata must not corroborate itself.
                        "icc_evidence": []}
        if (cb and same_career_identity(cb["identity"], payload["identity"])) or (not cb and identity_matches(icc_evidence, payload)):
            official.append((payload, icc_evidence))
    if len(official) > 1:
        return None, None, "ambiguous ICC identities"
    if cb is None:
        return (*official[0], None) if official else (None, None, "no verified complete summary available")
    payload, reviewed = deepcopy(cb), deepcopy(evidence)
    if official:
        fallback, _ = official[0]
        present = {record["format"] for record in payload["formats"]}
        if any(record["format"] not in present for record in fallback["formats"]):
            payload = merge_icc_fallback(payload, fallback, expected_icc_id=fallback["source_player_id"],
                                         expected_icc_identity=fallback["identity"])
            reviewed["fallback_icc_id"] = fallback["source_player_id"]
            reviewed["fallback_icc_identity"] = fallback["identity"]
    return fingerprint_career(payload), reviewed, None


def build_import(db, plan, cb_folder, icc_folder):
    players = {str(r["id"]): dict(r) for r in db.execute(text(
        "SELECT id, canonical_name, full_name, country, icc_id FROM players")).mappings()}
    owners = resolve_player_data_ids(db, players)
    selections, unresolved, seen = {}, [], {}
    for pid, player in players.items():
        evidence = plan.get("players", {}).get(pid)
        if evidence is None:
            # An existing exact ICC ID can still provide an international career
            # even when the independent Cricbuzz identity search found no match.
            evidence = {"name": player["canonical_name"], "aliases": [player["canonical_name"], player["full_name"]],
                        "country": player["country"], "source_candidates": [], "method": "unresolved"}
        if evidence.get("name") != player["canonical_name"]:
            unresolved.append({"id": pid, "name": player["canonical_name"], "reason": "catalog identity changed since review"})
            continue
        payload, reviewed, error = resolve_cached(player, evidence, cb_folder, icc_folder)
        if error:
            unresolved.append({"id": pid, "name": player["canonical_name"], "reason": error})
            continue
        owner = owners[pid]
        # All fields/counts pass validation before any database mutation.
        rows = snapshot_rows(owner, payload)
        if owner in selections:
            previous = selections[owner][0]
            common = {r["format"]: r for r in previous["formats"]}
            if any(r[part] != common[r["format"]][part] or r["matches"] != common[r["format"]]["matches"]
                   for r in payload["formats"] if r["format"] in common for part in ("batting", "bowling")):
                unresolved.append({"id": pid, "name": player["canonical_name"], "reason": "canonical owner has conflicting sourced totals"})
                continue
            if len(previous["formats"]) >= len(payload["formats"]):
                seen[pid] = owner
                continue
        selections[owner] = (payload, reviewed, rows)
        seen[pid] = owner
    return players, selections, seen, unresolved


def reconcile_held_sources(db, verified_owner_ids, verified_format_keys=None):
    """Initial backfill review only: withdraw overlays that failed final review.

    The caller has already backed up both overlay tables. Scheduled refreshes
    deliberately never call this function or withdraw a last-good record.
    """
    held = [str(pid) for pid in db.execute(text("SELECT player_id FROM career_sync_players")).scalars()
            if str(pid) not in verified_owner_ids]
    if held:
        for table in ("player_career_records", "career_sync_players"):
            db.execute(text(f"DELETE FROM {table} WHERE player_id IN :ids").bindparams(
                bindparam("ids", expanding=True)), {"ids": held})
    if verified_format_keys is not None:
        # A preliminary candidate may have supplied another person's format.
        # Final review must not leave that earlier format silently selected.
        stale = [(str(pid), fmt) for pid, fmt in db.execute(text("SELECT player_id,format FROM player_career_records"))
                 if (str(pid), fmt) not in verified_format_keys]
        for pid, fmt in stale:
            db.execute(text("DELETE FROM player_career_records WHERE player_id=:id AND format=:fmt"), {"id": pid, "fmt": fmt})
    return held


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--icc-cache-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--reconcile-held", action="store_true",
                        help="Withdraw previously imported overlays that failed the final identity review; backed up first")
    parser.add_argument("--migrate", action="store_true", help="Apply the additive schema migration before import")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    from backend.utils.database import SessionLocal
    from backend.services.career_records import clear_schema_cache, records_available
    with SessionLocal() as db:
        if args.migrate:
            if not args.apply:
                parser.error("--migrate requires --apply")
            db.connection().exec_driver_sql((ROOT / "database/migrations/20261223_full_career_summaries.sql").read_text())
            db.commit()
            clear_schema_cache()
        players, selections, seen, unresolved = build_import(db, _load(args.plan), args.cache_dir, args.icc_cache_dir)
        rows = [row for _, _, batch in selections.values() for row in batch]
        legacy_formats = {}
        for pid, fmt in db.execute(text("""SELECT player_id, format FROM player_batting_stats WHERE period='career'
            UNION SELECT player_id, format FROM player_bowling_stats WHERE period='career'""")):
            legacy_formats.setdefault(str(pid), set()).add(fmt)
        complete_owners = {pid for pid, (_, _, batch) in selections.items()
                           if legacy_formats.get(pid, set()).issubset({row["format"] for row in batch})}
        report = {"checked_at": datetime.now(timezone.utc).isoformat(), "applied": False,
                  "catalog_players": len(players), "verified_catalog_identities": len(seen),
                  "canonical_career_owners": len(selections), "format_records": len(rows),
                  "all_known_formats_verified_owners": len(complete_owners),
                  "all_known_formats_verified_catalog_identities": sum(owner in complete_owners for owner in seen.values()),
                  "formats": dict(Counter(row["format"] for row in rows)),
                  "sources": dict(Counter(row["source"] for row in rows)),
                  "unknown_metrics_records": sum(bool(json.loads(row["missing_fields"])) for row in rows),
                  "unverified_format_owners": [
                      {"id": pid, "name": players[pid]["canonical_name"],
                       "formats": sorted(legacy_formats.get(pid, set()) - {row["format"] for row in batch})}
                      for pid, (_, _, batch) in selections.items() if pid not in complete_owners],
                  "unresolved": unresolved}
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
        if args.apply:
            if not records_available(db):
                raise RuntimeError("Apply the additive career migration before importing snapshots")
            backup = Path(tempfile.gettempdir()) / f"crease-career-backup-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}.json"
            backup.write_text(json.dumps({table: [dict(r) for r in db.execute(text(f"SELECT * FROM {table}")).mappings()]
                                          for table in ("player_career_records", "career_sync_players")}, default=str), encoding="utf-8")
            if args.reconcile_held:
                report["withdrawn_unverified_overlays"] = reconcile_held_sources(
                    db, selections, {(row["player_id"], row["format"]) for row in rows})
            save_snapshots(db, rows)
            save_sync_identities(db, [(pid, value[0], value[1]) for pid, value in selections.items()])
            db.commit()
            report.update(applied=True, backup_file=str(backup))
            args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items()
                          if key not in {"unresolved", "unverified_format_owners", "withdrawn_unverified_overlays"}}))
        print(f"Held for verification: {len(unresolved)}. Detailed report: {args.report}")


if __name__ == "__main__":
    main()
