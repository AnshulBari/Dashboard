"""Preview or apply reviewed identities, biography and historic career profiles.

Never rekeys scorecards or changes impact formulas. Composite names are held for
an explicit future split. All writes share one transaction with a local backup.
The public report contains counts and identity decisions, never credentials.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import NAMESPACE_URL, uuid5
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from backend.providers.career_merge import same_career_identity
from backend.providers.icc_careers import ICCCareerStatsProvider
from backend.providers.profile_metadata import icc_catalog_metadata
from backend.services.career_records import clear_schema_cache
from data_pipeline.ingestion.career_summaries import birthday, country_key, identity_matches, save_snapshots, save_sync_identities, snapshot_rows

HISTORICAL = (("2830", "Garfield Sobers"), ("1199", "Sunil Gavaskar"), ("1555", "Imran Khan"))
HISTORICAL_BIOGRAPHIES = {"2830": "4160", "1199": "3817", "1555": "3647"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def checked_candidate(decision, folder):
    for candidate in decision["source_candidates"]:
        source, identifier = candidate["source"], candidate["source_player_id"]
        payload = load(folder / (f"icc-{identifier}.json" if source == "ICC" else f"{identifier}.json"))
        if not payload:
            continue
        expected = {"name": candidate["published_name"], "full_name": candidate.get("published_full_name"),
                    "date_of_birth": candidate["date_of_birth"]}
        if payload["source"] != source or str(payload["source_player_id"]) != identifier or not same_career_identity(expected, payload["identity"]):
            raise ValueError(f"Reviewed source identity changed: {decision['catalog_name']}")
        if country_key(payload["identity"].get("country")) != country_key(candidate["country"]):
            raise ValueError(f"Reviewed country changed: {decision['catalog_name']}")
        # A reviewed name is not a license to fill an unreported format.
        snapshot_rows(decision["player_id"], payload)
        return payload
    return None


def evidence(payload):
    identity = payload["identity"]
    return {"method": "reviewed_name_dob_country", "source_provider": payload["source"],
            "source_candidates": [str(payload["source_player_id"])], "country": identity.get("country"),
            "aliases": [identity.get("name"), identity.get("full_name")],
            "icc_evidence": [{"name": identity.get("name"), "full_name": identity.get("full_name"),
                              "dob": identity.get("date_of_birth")}],
            "review_reference": "data/reference/career-identity-corrections.json"}


def reviewed_data_owner(pid, payload, players, existing_sources, original_data):
    """Only empty aliases may share a previously verified source owner."""
    if pid in original_data:
        return pid
    peers = []
    for owner, sources in existing_sources.items():
        if owner == pid or str(payload["source_player_id"]) not in sources.get(payload["source"], set()):
            continue
        candidate = players[owner]
        plan = {"source_candidates": [payload["source_player_id"]], "method": "reviewed_alias_owner",
                "aliases": [candidate["canonical_name"], candidate.get("full_name")],
                "country": payload["identity"].get("country")}
        if identity_matches(plan, payload):
            peers.append(owner)
    established = [owner for owner in peers if owner in original_data]
    chosen = established or peers
    if len(chosen) > 1:
        raise ValueError("Several existing source owners require an explicit alias review")
    return chosen[0] if chosen else pid


def profile_imports(db, cache, official_catalog, excluded):
    """Bind catalog metadata through already verified career identities, not portraits."""
    catalog = {str(row["id"]): row for row in official_catalog}
    by_name = {}
    for row in official_catalog:
        for key in (row.get("name"), row.get("full_name")):
            by_name.setdefault(str(key or "").casefold(), []).append(row)
    records = db.execute(text("SELECT DISTINCT player_id, source, source_player_id FROM player_career_records")).mappings().all()
    items, seen = [], set()
    for row in records:
        pid, source, sid = str(row["player_id"]), row["source"], str(row["source_player_id"])
        if pid in excluded or (pid, source, sid) in seen:
            continue
        seen.add((pid, source, sid))
        payload = load(cache / ("crease-career-icc-profiles" if source == "ICC" else "crease-career-source-profiles") / f"{sid}.json")
        if not payload or payload.get("source") != source or str(payload.get("source_player_id")) != sid:
            continue
        if payload.get("profile_fields"):
            items.append((pid, payload))
        identity = payload["identity"]
        candidates = [catalog[sid]] if source == "ICC" and sid in catalog else [
            candidate for name in (identity.get("name"), identity.get("full_name"))
            for candidate in by_name.get(str(name or "").casefold(), [])]
        verified = {}
        for candidate in candidates:
            metadata = icc_catalog_metadata(candidate)
            published = {"name": candidate.get("name"), "full_name": candidate.get("full_name"),
                         "date_of_birth": metadata["profile_fields"].get("date_of_birth")}
            if same_career_identity(identity, published) and country_key(identity.get("country")) == country_key(candidate.get("nationality")):
                verified[str(candidate["id"])] = metadata
        if len(verified) == 1:
            metadata = next(iter(verified.values()))
            metadata["checked_at"] = datetime.fromtimestamp((cache / "crease-icc-player-catalog.json").stat().st_mtime, timezone.utc).isoformat()
            items.append((pid, metadata))
    return items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--require-metadata-url", help="Before writing, require the deployed status API to understand identity-review metadata")
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument("--report", type=Path, default=ROOT / "docs/reports/career-enrichment-2026-12-24.json")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    url = os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg2://", 1)
    engine = create_engine(url, pool_pre_ping=True)
    review = load(ROOT / "data/reference/career-identity-corrections.json")
    catalog = load(args.cache / "crease-icc-player-catalog.json")["players"]
    decisions = review["corrections"]
    now = datetime.now(timezone.utc).isoformat()
    report = {"checked_at": now, "applied": False, "impact_model": "career-impact-v4 (unchanged)",
              "decisions": [], "unresolved_buckets": review.get("unresolved_buckets", {})}
    with Session(engine) as db:
        players = {str(row["id"]): dict(row) for row in db.execute(text("SELECT * FROM players")).mappings()}
        existing_sources = {}
        for row in db.execute(text("SELECT player_id, source, source_player_id FROM player_career_records")).mappings():
            existing_sources.setdefault(str(row["player_id"]), {}).setdefault(row["source"], set()).add(str(row["source_player_id"]))
        original_data = {str(row[0]) for row in db.execute(text("""SELECT player_id FROM player_batting_stats
            UNION SELECT player_id FROM player_bowling_stats UNION SELECT player_id FROM match_batting_summary
            UNION SELECT player_id FROM match_bowling_summary"""))}
        imports, holds, metadata, aliases = [], [], [], {}
        for decision in decisions:
            pid, action = decision["player_id"], decision["action"]
            if pid not in players or players[pid]["canonical_name"] != decision["catalog_name"]:
                raise ValueError("Catalog changed since identity review")
            expected = {key: set(values) for key, values in decision.get("expected_source_ids", {}).items()}
            approved = {}
            for candidate in decision["source_candidates"]:
                approved.setdefault(candidate["source"], set()).add(candidate["source_player_id"])
            if any(not ids.issubset(expected.get(source, set()) | approved.get(source, set()))
                   for source, ids in existing_sources.get(pid, {}).items()):
                raise ValueError(f"Unexpected current source: {decision['catalog_name']}")
            if action == "hold_composite":
                holds.append(decision)
                report["decisions"].append({"player_id": pid, "name": decision["catalog_name"], "action": "identity_review"})
                continue
            payload = checked_candidate(decision, args.cache / "crease-reviewed-identity-profiles")
            if payload is None:
                report["decisions"].append({"player_id": pid, "name": decision["catalog_name"], "action": "source_unavailable"})
                continue
            owner = reviewed_data_owner(pid, payload, players, existing_sources, original_data)
            if owner != pid:
                aliases[pid] = owner
            imports.append((owner, payload, evidence(payload), action))
            metadata.append((owner, payload))
            report["decisions"].append({"player_id": pid, "name": decision["catalog_name"], "action": action,
                                         "data_owner": owner, "formats": [row["format"] for row in payload["formats"]]})
        # Pinned historic identities are separate from modern namesakes.
        historical = []
        for identifier, display_name in HISTORICAL:
            payload = load(args.cache / "crease-reviewed-identity-profiles" / f"icc-{identifier}.json")
            if not payload:
                raise ValueError("Fetch reviewed official historical profiles before running this command")
            known = load(args.cache / "crease-impact-historical-controls" / f"icc-{identifier}.json")
            if (payload.get("source") != "ICC" or str(payload.get("source_player_id")) != identifier
                    or not known or not same_career_identity(payload["identity"], known["identity"])):
                raise ValueError(f"Historical identity requires review: {display_name}")
            owners = [pid for pid, player in players.items() if str(player.get("icc_id") or "") == identifier]
            if len(owners) > 1:
                raise ValueError("Ambiguous historical catalog owner")
            pid = owners[0] if owners else str(uuid5(NAMESPACE_URL, f"https://crease.app/identity/icc/{identifier}"))
            historical.append((pid, identifier, display_name, payload, not owners))
            imports.append((pid, payload, evidence(payload), "historical_profile"))
            metadata.append((pid, payload))
            biography = load(args.cache / "crease-reviewed-identity-profiles" / f"{HISTORICAL_BIOGRAPHIES[identifier]}.json")
            if biography and same_career_identity(payload["identity"], biography["identity"]):
                # This source provides granular allrounder roles only. Its
                # incomplete historical delivery totals never replace ICC.
                metadata.append((pid, biography))
        excluded = {decision["player_id"] for decision in decisions}
        metadata = profile_imports(db, args.cache, catalog, excluded) + metadata
        report.update(reviewed_career_imports=len(imports), composite_entries_held=len(holds),
                      metadata_payloads=len(metadata), metadata_players=len({pid for pid, _ in metadata}),
                      historical_profiles=[{"player_id": pid, "name": name, "new": new} for pid, _, name, _, new in historical])
        if args.apply:
            if args.require_metadata_url:
                response = httpx.get(args.require_metadata_url, timeout=40, params={"verify_metadata": now})
                response.raise_for_status()
                live = response.json().get("career_refresh", {})
                if "identity_reviews" not in (live.get("coverage") or {}):
                    raise ValueError("The deployed API is not ready for the metadata import; no writes applied")
            from data_pipeline.ingestion.profile_metadata import save_profiles_metadata
            backup_folder = ROOT / "data/processed"
            backup_folder.mkdir(parents=True, exist_ok=True)
            tables = set(inspect(db.connection()).get_table_names())
            backup = {table: [dict(row) for row in db.execute(text(f"SELECT * FROM {table}")).mappings()]
                      for table in ("players", "player_career_records", "career_sync_players", "player_profile_records", "player_identity_reviews") if table in tables}
            (backup_folder / f"crease-metadata-backup-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.json").write_text(json.dumps(backup, default=str), encoding="utf-8")
            if engine.dialect.name != "postgresql":
                raise ValueError("Apply the equivalent local additive schema before SQLite imports")
            db.execute(text((ROOT / "database/migrations/20261224_career_profile_metadata.sql").read_text(encoding="utf-8")))
            clear_schema_cache()
            for decision in holds:
                db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
                    VALUES(:id,:reason,:evidence,:now) ON CONFLICT(player_id) DO UPDATE SET reason=excluded.reason,evidence=excluded.evidence"""),
                    {"id": decision["player_id"], "reason": "Career totals withheld: catalog match records combine different players sharing a name.",
                     "evidence": json.dumps(decision), "now": now})
            for pid, identifier, display_name, payload, new in historical:
                if new:
                    db.execute(text("""INSERT INTO players(id,canonical_name,full_name,country,icc_id,is_active,created_at,updated_at)
                        VALUES(:id,:name,:full_name,:country,:icc,false,:now,:now)"""),
                        {"id": pid, "name": display_name, "full_name": payload["identity"].get("full_name"),
                         "country": payload["identity"].get("country"), "icc": identifier, "now": now})
            for pid, payload, _, action in imports:
                if action == "replace_identity":
                    decision = next(item for item in decisions if aliases.get(item["player_id"], item["player_id"]) == pid)
                    correct = {}
                    for candidate in decision["source_candidates"]:
                        correct.setdefault(candidate["source"], set()).add(candidate["source_player_id"])
                    wrong_source = any(not values.issubset(correct.get(source, set()))
                                       for source, values in existing_sources.get(pid, {}).items())
                    if wrong_source:
                        db.execute(text("DELETE FROM player_career_records WHERE player_id=:id"), {"id": pid})
                        db.execute(text("DELETE FROM player_profile_records WHERE player_id=:id"), {"id": pid})
                        db.execute(text("""UPDATE players SET role=NULL,batting_style=NULL,bowling_style=NULL,
                            bowling_type=NULL,date_of_birth=NULL WHERE id=:id"""), {"id": pid})
                if action != "historical_profile":
                    decision = next(item for item in decisions if aliases.get(item["player_id"], item["player_id"]) == pid)
                    icc = next((candidate["source_player_id"] for candidate in decision["source_candidates"] if candidate["source"] == "ICC"), None)
                    db.execute(text("UPDATE players SET icc_id=:icc,full_name=:name,country=:country WHERE id=:id"),
                               {"id": pid, "icc": icc, "name": payload["identity"].get("name"), "country": payload["identity"].get("country")})
                save_snapshots(db, snapshot_rows(pid, payload))
            for alias, owner in aliases.items():
                decision = next(item for item in decisions if item["player_id"] == alias)
                icc = next((candidate["source_player_id"] for candidate in decision["source_candidates"] if candidate["source"] == "ICC"), None)
                if not icc:
                    raise ValueError("An empty catalog alias requires its reviewed published ICC link")
                db.execute(text("UPDATE players SET icc_id=:icc WHERE id=:alias OR id=:owner"), {"icc": icc, "alias": alias, "owner": owner})
                db.execute(text("DELETE FROM player_career_records WHERE player_id=:id"), {"id": alias})
                db.execute(text("DELETE FROM career_sync_players WHERE player_id=:id"), {"id": alias})
            report["linked_empty_aliases"] = aliases
            save_sync_identities(db, [(pid, payload, identity) for pid, payload, identity, _ in imports])
            report["metadata_changed"] = save_profiles_metadata(db, metadata)
            db.commit()
            report["applied"] = True
        report["decision_counts"] = dict(Counter(item["action"] for item in report["decisions"]))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key not in {"decisions", "unresolved_buckets"}}, default=str))
    engine.dispose()


if __name__ == "__main__":
    main()
