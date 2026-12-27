"""Preview/apply exact reviewed career gaps without altering original scorecards.

Provider acquisition is separate. This command verifies every cached identity,
imports only absent full-format records, preserves the existing refresh source,
and backs up affected rows before one transactional apply. It never unholds or
automatically merges ambiguous people or fabricates unpublished metrics.
"""
from __future__ import annotations
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.orm import Session
from backend.providers.career_merge import same_career_identity
from backend.services.player_names import name_alias_rows, save_name_aliases
from backend.services.player_statistics import player_population, clear_population_cache
from data_pipeline.ingestion.career_summaries import country_key, save_snapshots, save_sync_identities, snapshot_rows
from data_pipeline.ingestion.profile_metadata import save_profiles_metadata

DEFAULT_REFERENCE = ROOT / "data/reference/full-member-career-resolutions-2026-12-27.json"
DEFAULT_CLASSIFICATIONS = ROOT / "data/reference/full-member-african-games-2026-12-27.json"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def checked_payload(decision, cache):
    options = []
    for candidate in decision.get("source_candidates", []):
        provider, sid = candidate["source"], str(candidate["source_player_id"])
        if provider not in {"ICC", "Cricbuzz"} or not sid.isdigit():
            raise ValueError("Unsupported reviewed career source")
        path = cache / f"{provider.lower()}-{sid}.json"
        if not path.exists():
            continue
        payload = load(path)
        expected = {"name": candidate["published_name"], "full_name": candidate.get("published_full_name"),
                    "date_of_birth": candidate["date_of_birth"]}
        if (payload.get("source") != provider or str(payload.get("source_player_id")) != sid
                or not same_career_identity(expected, payload.get("identity") or {})
                or country_key(payload["identity"].get("country")) != country_key(candidate["country"])):
            raise ValueError(f"Reviewed source identity changed: {decision['catalog_name']}")
        if not payload.get("source_url", "").startswith(("https://www.cricbuzz.com/", "https://www.icc-cricket.com/")):
            raise ValueError("Missing public career provenance")
        snapshot_rows(decision["player_id"], payload)  # All supplied counts must pass invariants.
        options.append(payload)
    if len(options) != 1:
        raise ValueError(f"Exactly one reviewed cached source required: {decision['catalog_name']}")
    return options[0]


def build_plan(db, references, cache):
    players = {str(r["id"]): dict(r) for r in db.execute(text("SELECT id,canonical_name,full_name,icc_id FROM players")).mappings()}
    held = {str(r[0]) for r in db.execute(text("SELECT player_id FROM player_identity_reviews"))}
    linked = {str(r[0]) for r in db.execute(text("SELECT alias_player_id FROM player_identity_links"))}
    present = {(str(r[0]), r[1]): (r[2], str(r[3])) for r in db.execute(text("SELECT player_id,format,source,source_player_id FROM player_career_records"))}
    queue = {str(r["player_id"]): dict(r) for r in db.execute(text("SELECT * FROM career_sync_players")).mappings()}
    items, holds, skipped, seen = [], [], [], set()
    for reference in references:
        for decision in reference["decisions"]:
            if decision["action"] == "hold":
                pid = decision["player_id"]
                player = players.get(pid)
                if (not player or player["canonical_name"] != decision["catalog_name"] or pid in linked
                        or any(owner == pid for owner, _ in present) or pid in queue):
                    raise ValueError("Composite hold target changed or has a sourced identity")
                original = [proof for proof in decision.get("evidence", []) if proof.get("path") and proof.get("sha256")]
                if len(decision.get("ownership", {})) < 2 or len(original) < 2:
                    raise ValueError("Composite hold requires distinct original registry proof")
                for proof in original:
                    path = (ROOT / proof["path"]).resolve()
                    if not path.is_relative_to((ROOT / "data/raw").resolve()) or sha256(path.read_bytes()).hexdigest() != proof["sha256"]:
                        raise ValueError("Original identity evidence changed")
                holds.append(decision)
                continue
            if decision["action"] != "fill_missing_formats":
                skipped.append({"player_id": decision.get("player_id"), "reason": decision.get("reason", decision["action"])})
                continue
            pid = decision["player_id"]
            if pid in seen:
                raise ValueError("Duplicate reviewed player decision")
            seen.add(pid)
            player = players.get(pid)
            if not player or player["canonical_name"] != decision["catalog_name"] or pid in held or pid in linked:
                raise ValueError("Missing, changed, held or aliased career target")
            if not decision.get("evidence"):
                raise ValueError("Independent identity evidence is required")
            payload = checked_payload(decision, cache)
            requested = set(decision["formats"])
            published = {row["format"] for row in payload["formats"]}
            if not requested or requested - published:
                raise ValueError("The source does not publish every reviewed format")
            formats = sorted(fmt for fmt in requested if (pid, fmt) not in present)
            for fmt in requested - set(formats):
                if present[(pid, fmt)] != (payload["source"], str(payload["source_player_id"])):
                    raise ValueError("Existing source differs; this command cannot replace it")
            official_id = str(decision.get("source_ids", {}).get("ICC") or "")
            if official_id and (not official_id.isdigit() or player.get("icc_id") and str(player["icc_id"]) != official_id):
                raise ValueError("Reviewed ICC identity conflicts with the catalog")
            for override in decision.get("profile_overrides", []):
                if (override.get("field") != "date_of_birth" or override.get("source") != "PCB"
                        or not override.get("source_url", "").startswith("https://www.pcb.com.pk/")):
                    raise ValueError("Unreviewed biography override")
                datetime.strptime(override["value"], "%Y-%m-%d")
            binding = queue.get(pid)
            if binding and (str(binding["source_player_id"]) != str(payload["source_player_id"])
                            or binding["source_url"].split('/')[2] != payload["source_url"].split('/')[2]):
                raise ValueError("Existing refresh binding differs; explicit fallback review required")
            items.append({"decision": decision, "payload": payload, "formats": formats,
                          "queue_exists": bool(binding), "reference": reference.get("reviewed_at")})
    return {"items": items, "holds": holds, "skipped": skipped}


def backup(db, plan, destination):
    ids = [item["decision"]["player_id"] for item in plan["items"]] + [decision["player_id"] for decision in plan.get("holds", [])]
    saved = {}
    for table, key in (("players", "id"), ("player_career_records", "player_id"), ("career_sync_players", "player_id"),
                       ("player_profile_records", "player_id"), ("player_name_mappings", "player_id"), ("player_identity_reviews", "player_id")):
        query = text(f"SELECT * FROM {table} WHERE {key} IN :ids").bindparams(bindparam("ids", expanding=True))
        saved[table] = [dict(r) for r in db.execute(query, {"ids": ids}).mappings()]
    if plan.get("classifications"):
        query = text("SELECT * FROM match_classification_reviews WHERE match_id IN :ids").bindparams(bindparam("ids", expanding=True))
        saved["match_classification_reviews"] = [dict(r) for r in db.execute(query, {"ids": [row["match_id"] for row in plan["classifications"]]}).mappings()]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(saved, default=str, ensure_ascii=False), encoding="utf-8")


def apply_plan(db, plan):
    rows, metadata, identities, aliases = [], [], [], []
    for item in plan["items"]:
        decision, payload = item["decision"], deepcopy(item["payload"])
        pid = decision["player_id"]
        rows.extend(row for row in snapshot_rows(pid, payload) if row["format"] in item["formats"])
        payload.setdefault("profile_fields", {})
        payload["profile_fields"].update(display_name=payload["identity"]["name"], legal_name=payload["identity"].get("full_name"))
        payload["profile_fields_source"] = {**payload.get("profile_fields_source", {}), "source": payload["source"],
            "source_player_id": payload["source_player_id"], "source_url": payload["source_url"],
            "representation": "profile", "name_identity_verified": True,
            "review_reference": "full-member-career-resolutions-2026-12-27"}
        metadata.append((pid, payload))
        for override in decision.get("profile_overrides", []):
            metadata.append((pid, {"profile_fields": {override["field"]: override["value"]}, "checked_at": payload["checked_at"],
                "profile_fields_source": {**{k: override[k] for k in ("source", "source_player_id", "source_url")},
                    "representation": "profile", "review_reference": "full-member-career-resolutions-2026-12-27"}}))
        aliases.extend(name_alias_rows(pid, [decision["catalog_name"], payload["identity"]["name"], payload["identity"].get("full_name"), *decision.get("aliases", [])]))
        evidence = {"method": "reviewed_name_dob_country", "source_provider": payload["source"],
            "source_candidates": [payload["source_player_id"]], "country": payload["identity"].get("country"),
            "aliases": [decision["catalog_name"], payload["identity"]["name"], payload["identity"].get("full_name")],
            "review_reference": "data/reference/full-member-career-resolutions-2026-12-27.json",
            "identity_evidence": decision["evidence"], "metadata_issues": decision.get("metadata_issues", []),
            "primary_birth_overrides": decision.get("profile_overrides", [])}
        if not item["queue_exists"]:
            identities.append((pid, payload, evidence))
        official_id = decision.get("source_ids", {}).get("ICC")
        if official_id:
            db.execute(text("UPDATE players SET icc_id=:icc WHERE id=:id AND icc_id IS NULL"), {"icc": str(official_id), "id": pid})
    if rows:
        save_snapshots(db, rows)
    changed = save_profiles_metadata(db, metadata)
    save_name_aliases(db, aliases)
    if identities:
        save_sync_identities(db, identities)
    evidence_bind = "CAST(:evidence AS json)" if db.get_bind().dialect.name == "postgresql" else ":evidence"
    for decision in plan.get("holds", []):
        db.execute(text(f"""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
            VALUES (:id,:reason,{evidence_bind},:now) ON CONFLICT(player_id) DO NOTHING"""),
            {"id": decision["player_id"], "reason": f"These records combine more than one player named {decision['catalog_name']}. Career totals and Career Impact are unavailable until their records can be separated.", "evidence": json.dumps(decision),
             "now": datetime.now(timezone.utc).isoformat()})
    for decision in plan.get("classifications", []):
        db.execute(text(f"""INSERT INTO match_classification_reviews(match_id,reason,scope,evidence,reviewed_at)
            VALUES (:id,:reason,:scope,{evidence_bind},:now) ON CONFLICT(match_id) DO NOTHING"""),
            {"id": decision["match_id"], "reason": decision["reason"], "scope": decision["scope"],
             "evidence": json.dumps(decision["evidence"]), "now": datetime.now(timezone.utc).isoformat()})
    return {"career_formats_written": len(rows), "metadata_profiles_changed": changed, "refresh_identities_added": len(identities),
            "composite_reviews": len(plan.get("holds", [])), "classification_reviews": len(plan.get("classifications", []))}


def checked_classifications(db, reference):
    decisions = reference.get("classification_import_actions", [])
    seen = set()
    for decision in decisions:
        if (decision.get("action") != "quarantine_official_statistics" or decision.get("scope") != "unofficial_t20"
                or not decision.get("evidence", {}).get("sources") or decision["match_id"] in seen):
            raise ValueError("Unreviewed or repeated match scope decision")
        seen.add(decision["match_id"])
        row = db.execute(text("""SELECT m.external_id,m.format,m.match_date,ta.canonical_name AS team_a,tb.canonical_name AS team_b
            FROM matches m JOIN teams ta ON ta.id=m.team_a_id JOIN teams tb ON tb.id=m.team_b_id
            WHERE m.id=:id"""), {"id": decision["match_id"]}).mappings().first()
        if (not row or str(row["external_id"]) != str(decision["expected_external_id"])
                or row["format"] != decision["expected_original_format"]
                or str(row["match_date"]) != decision["expected_match_date"]
                or {row["team_a"], row["team_b"]} != set(decision["expected_team_names"])):
            raise ValueError("Original fixture changed since classification review")
    return decisions


def impact_summary(db, ids):
    return [{"player_id": pid, "name": row.get("name"), "impact": row.get("impact_score"),
             "coverage": row.get("career_coverage"), "runs": row.get("career_runs"), "wickets": row.get("career_wickets")}
            for pid in ids for row in player_population(db, "International", player_id=pid, use_cache=False)]


def original_record_signature(db):
    return {table: list(db.execute(text(f"SELECT {columns} FROM {table}")).one())
        for table, columns in (("players", "COUNT(*)"), ("matches", "COUNT(*)"),
            ("match_batting_summary", "COUNT(*), SUM(runs), SUM(balls)"),
            ("match_bowling_summary", "COUNT(*), SUM(wickets), SUM(balls_bowled)"),
            ("player_batting_stats", "COUNT(*), SUM(runs)"), ("player_bowling_stats", "COUNT(*), SUM(wickets)"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, action="append")
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "crease-full-member-career-profiles")
    parser.add_argument("--classifications", type=Path, default=DEFAULT_CLASSIFICATIONS)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", type=Path, default=ROOT / "data/processed/full-member-careers-2026-12-27.json")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg2://", 1))
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        plan = build_plan(db, [load(path) for path in args.reference or [DEFAULT_REFERENCE]], args.cache)
        plan["classifications"] = checked_classifications(db, load(args.classifications)) if args.classifications.exists() else []
        report = {"checked_at": now.isoformat(), "applied": args.apply, "reviewed_players": len(plan["items"]),
            "missing_formats": sum(len(item["formats"]) for item in plan["items"]), "skipped": plan["skipped"],
            "composite_review_decisions": [{"player_id": decision["player_id"], "name": decision["catalog_name"], "reason": decision["reason"]} for decision in plan.get("holds", [])],
            "classification_reviews": len(plan["classifications"]),
            "decisions": [{"player_id": item["decision"]["player_id"], "name": item["payload"]["identity"]["name"], "formats": item["formats"]} for item in plan["items"]]}
        if args.apply:
            ids = [item["decision"]["player_id"] for item in plan["items"]]
            backup(db, plan, ROOT / "data/processed" / f"crease-full-member-careers-backup-{now:%Y%m%dT%H%M%S}.json")
            original = original_record_signature(db)
            report["before"] = impact_summary(db, ids)
            report.update(apply_plan(db, plan))
            if original_record_signature(db) != original:
                raise ValueError("Original record invariants changed; apply rolled back")
            report["original_records_unchanged"] = True
            db.commit()
            clear_population_cache()
            report["after"] = impact_summary(db, ids)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, default=str, indent=2), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key not in {"before", "after", "decisions", "skipped", "composite_review_decisions"}}))
    engine.dispose()


if __name__ == "__main__":
    main()
