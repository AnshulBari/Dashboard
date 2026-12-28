"""Audit and explicitly backfill the rolling international scorecard window.

The inventory is read-only. Local annual Cricsheet archives are the denominator,
not an independent list of all official fixtures. IPL records are outside this
backfill. Preview imports roll back; apply imports require an existing backup.
No deliveries are written to the serving database.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.player_statistics import window_bounds
from backend.utils.validation import FULL_MEMBER_TEAMS
from data_pipeline.pipeline.player_identity import canonical_player_name
from data_pipeline.pipeline.scorecards import compute_innings_totals, compute_scorecard_from_json

MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_MATCH_BYTES = 4 * 1024 * 1024
MAX_MATCHES = 6000
SOURCE_ROOT = "https://cricsheet.org/downloads/"
NUMBERED_JSON = re.compile(r"[0-9]+\.json\Z", re.ASCII)


def digest_file(path):
    digest = sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_format(info):
    teams = info.get("teams", [])
    if (info.get("gender") != "male" or info.get("team_type") != "international"
            or len(teams) != 2 or len(set(teams)) != 2
            or not set(teams).intersection(FULL_MEMBER_TEAMS)):
        return None
    return {"T20": "T20I", "T20I": "T20I", "ODI": "ODI", "Test": "Test"}.get(info.get("match_type"))


def validate_archive(path):
    path = Path(path)
    if path.stat().st_size > MAX_ARCHIVE_BYTES or not is_zipfile(path):
        raise ValueError(f"Not a bounded Cricsheet ZIP archive: {path}")
    with ZipFile(path) as archive:
        entries = [entry for entry in archive.infolist() if NUMBERED_JSON.fullmatch(Path(entry.filename).name)]
        if not entries or len(entries) > MAX_MATCHES:
            raise ValueError(f"Unexpected source match count: {path}")
        if len({Path(entry.filename).stem for entry in entries}) != len(entries):
            raise ValueError(f"Duplicate numeric match IDs in {path}")
        if any(entry.file_size > MAX_MATCH_BYTES for entry in entries):
            raise ValueError(f"Oversized source match in {path}")
        return len(entries), max(entry.file_size for entry in entries)


def download_year(year, directory):
    """Make one ordinary request; access/rate-limit failures stop acquisition."""
    import httpx

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{year}_male_json.zip"
    temporary = path.with_suffix(".download")
    url = SOURCE_ROOT + path.name
    metadata = {"url": url, "checked_at": datetime.now(timezone.utc).isoformat()}
    try:
        with httpx.stream("GET", url, timeout=30, follow_redirects=True) as response:
            metadata.update(status_code=response.status_code, content_type=response.headers.get("content-type"))
            if response.status_code in {401, 403, 429}:
                raise ValueError(f"Source acquisition paused after HTTP {response.status_code}: {url}")
            response.raise_for_status()
            size = 0
            with temporary.open("wb") as output:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_ARCHIVE_BYTES:
                        raise ValueError("Source archive exceeds download limit")
                    output.write(chunk)
        count, largest = validate_archive(temporary)
        metadata.update(bytes=size, match_count=count, max_match_bytes=largest,
                        sha256=digest_file(temporary))
        temporary.replace(path)
    except Exception as exc:
        metadata.update(acquisition_paused=True, reason=str(exc))
        (directory / "acquisition.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        temporary.unlink(missing_ok=True)
        raise
    path.with_name(f"{year}_source.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return path


def collect_sources(paths, window):
    matches, archives = {}, []
    for path in map(Path, paths):
        count, largest = validate_archive(path)
        fingerprint = digest_file(path)
        metadata_path = path.with_name(path.name.replace("_male_json.zip", "_source.json"))
        metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path != path and metadata_path.exists() else {}
        if metadata.get("sha256") and metadata["sha256"] != fingerprint:
            raise ValueError(f"Archive differs from its acquisition metadata: {path}")
        fact = {"path": str(path), "url": metadata.get("url", SOURCE_ROOT + path.name),
                "sha256": fingerprint, "bytes": path.stat().st_size, "match_count": count,
                "max_match_bytes": largest, "source_checked_at": metadata.get("checked_at"),
                "source_status_code": metadata.get("status_code"),
                "local_modified_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()}
        archives.append(fact)
        with ZipFile(path) as archive:
            for entry in archive.infolist():
                if not NUMBERED_JSON.fullmatch(Path(entry.filename).name):
                    continue
                raw = archive.read(entry)
                data = json.loads(raw)
                info = data["info"]
                fmt = source_format(info)
                dates = info.get("dates", [])
                if not fmt or not dates or not window["start"] <= dates[0] <= window["end"]:
                    continue
                if dates[-1] > window["end"]:
                    continue  # A multi-day match still in progress is not a completed card.
                batting, bowling = compute_scorecard_from_json(data)
                totals = compute_innings_totals(data)
                registry = info.get("registry", {}).get("people", {})
                needed = set(name for roster in info.get("players", {}).values() for name in roster)
                needed.update(name for _, name in (*batting, *bowling))
                needed.update(info.get("player_of_match", [])[:1])
                needed.update(row["fielder"] for row in batting.values() if row["fielder"] in registry)
                mid = Path(entry.filename).stem
                row = {"external_id": mid, "match_date": dates[0], "format": fmt,
                       "teams": info["teams"], "revision": int(data["meta"]["revision"]),
                       "fingerprint": sha256(raw).hexdigest(), "source_path": str(path),
                       "source_member": entry.filename, "source_url": fact["url"],
                       "source_checked_at": fact["source_checked_at"],
                       "people": {name: registry.get(name) for name in sorted(needed)},
                       "expected": {"innings_count": len(totals), "batting_count": len(batting),
                           "bowling_count": len(bowling), "innings_runs": sum(r["total_runs"] for r in totals),
                           "innings_wickets": sum(r["total_wickets"] for r in totals),
                           "batting_runs": sum(r["runs"] for r in batting.values()),
                           "batting_balls": sum(r["balls"] for r in batting.values()),
                           "bowling_wickets": sum(r["wickets"] for r in bowling.values()),
                           "bowling_balls": sum(r["balls"] for r in bowling.values()),
                           "bowling_runs": sum(r["runs"] for r in bowling.values())}}
                if mid in matches and matches[mid]["fingerprint"] != row["fingerprint"]:
                    raise ValueError(f"Conflicting source content for match {mid}")
                matches[mid] = row
    return [matches[mid] for mid in sorted(matches)], archives


def read_catalog(database_url, window):
    """Export a bounded, read-only snapshot; never include credentials or balls."""
    from sqlalchemy import create_engine, text

    engine = create_engine(database_url, connect_args={"connect_timeout": 8})
    try:
        with engine.connect() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout TO '12s'"))
            params = {"start": window["start"], "end": window["end"]}
            rows = [dict(r) for r in db.execute(text("""SELECT m.id,m.external_id,m.match_date,m.format,
                m.result_type,m.is_live,m.total_innings,m.total_deliveries,
                ta.canonical_name team_a,tb.canonical_name team_b,
                EXISTS(SELECT 1 FROM match_classification_reviews r WHERE r.match_id=m.id) classification_review,
                (SELECT COUNT(*) FROM innings i WHERE i.match_id=m.id) innings_count,
                (SELECT COUNT(*) FROM match_batting_summary b WHERE b.match_id=m.id) batting_count,
                (SELECT COUNT(*) FROM match_bowling_summary b WHERE b.match_id=m.id) bowling_count,
                src.revision import_revision,src.fingerprint import_fingerprint
                FROM matches m LEFT JOIN teams ta ON ta.id=m.team_a_id LEFT JOIN teams tb ON tb.id=m.team_b_id
                LEFT JOIN crease_ingest.scorecard_imports src ON src.external_id=m.external_id
                WHERE m.match_date BETWEEN :start AND :end ORDER BY m.match_date,m.external_id"""), params).mappings()]
            for table, fields in (("innings", "SUM(total_runs) innings_runs,SUM(total_wickets) innings_wickets"),
                    ("match_batting_summary", "SUM(runs) batting_runs,SUM(balls) batting_balls"),
                    ("match_bowling_summary", "SUM(wickets) bowling_wickets,SUM(balls_bowled) bowling_balls,SUM(runs_conceded) bowling_runs")):
                totals = {str(r["match_id"]): dict(r) for r in db.execute(text(
                    f"SELECT c.match_id,{fields} FROM {table} c JOIN matches m ON m.id=c.match_id "
                    "WHERE m.match_date BETWEEN :start AND :end GROUP BY c.match_id"), params).mappings()}
                for row in rows:
                    row.update({k: v for k, v in totals.get(str(row["id"]), {}).items() if k != "match_id"})
            queries = {
                "teams": "SELECT id,canonical_name FROM teams", "players": "SELECT id,canonical_name FROM players",
                "mappings": "SELECT player_id,source_id,name_variant FROM player_name_mappings WHERE source='cricsheet'",
                "scorecard_ids": "SELECT source_id,player_id FROM crease_ingest.scorecard_player_ids",
                "identity_reviews": "SELECT player_id,reason FROM player_identity_reviews",
                "classification_reviews": "SELECT m.external_id,r.match_id,r.reason,r.scope FROM match_classification_reviews r JOIN matches m ON m.id=r.match_id",
            }
            result = {key: [dict(r) for r in db.execute(text(sql)).mappings()] for key, sql in queries.items()}
            result.update(matches=rows, window=window, checked_at=datetime.now(timezone.utc).isoformat())
            return json.loads(json.dumps(result, default=str))
    finally:
        engine.dispose()


def identity_indexes(catalog):
    names, source_ids, established = defaultdict(set), defaultdict(set), defaultdict(set)
    for row in catalog["players"]:
        names[row["canonical_name"]].add(str(row["id"]))
    for row in [*catalog.get("mappings", []), *catalog.get("scorecard_ids", [])]:
        if row.get("source_id"):
            source_ids[row["source_id"]].add(str(row["player_id"]))
            established[str(row["player_id"])].add(row["source_id"])
    return names, source_ids, established


def build_inventory(source_rows, archives, catalog, window):
    existing = {row["external_id"]: row for row in catalog["matches"]}
    excluded = {row["external_id"] for row in catalog.get("classification_reviews", [])}
    held = {str(row["player_id"]) for row in catalog.get("identity_reviews", [])}
    teams = Counter(row["canonical_name"] for row in catalog["teams"])
    names, source_ids, established = identity_indexes(catalog)
    rows, manifest = [], []
    new_players = {}
    for source in source_rows:
        row = dict(source)
        old = existing.get(row["external_id"])
        mismatch = {key: {"expected": value, "actual": old.get(key)}
                    for key, value in row["expected"].items()
                    if old and (old.get(key) or 0) != value}
        if old and (old["format"] != row["format"] or str(old["match_date"]) != row["match_date"]
                    or {old["team_a"], old["team_b"]} != set(row["teams"])):
            mismatch["fixture_metadata"] = {"expected": row["teams"], "actual": [old["team_a"], old["team_b"]]}
        status = ("reviewed_exclusion" if row["external_id"] in excluded else "missing_match" if not old
                  else "existing_incomplete" if mismatch else "existing_complete")
        issues, proposed = [], []
        for team in row["teams"]:
            if teams[team] != 1:
                issues.append({"code": "missing_team" if not teams[team] else "ambiguous_team", "team": team})
        for name, source_id in row.pop("people").items():
            owners = source_ids[source_id] if source_id else set()
            candidates = owners or names[canonical_player_name(name)] or names[name]
            if not source_id:
                issues.append({"code": "missing_player_registry_id", "name": name})
            elif len(candidates) > 1:
                issues.append({"code": "ambiguous_player", "name": name, "source_id": source_id, "player_ids": sorted(candidates)})
            elif candidates:
                pid = next(iter(candidates))
                if pid in held:
                    issues.append({"code": "held_composite_identity", "name": name, "source_id": source_id, "player_id": pid})
                if established[pid] - {source_id}:
                    issues.append({"code": "conflicting_player_registry_id", "name": name, "source_id": source_id, "player_id": pid})
            else:
                proposed.append({"name": name, "source_id": source_id})
                if status == "missing_match":
                    new_players[source_id] = name
        row.update(status=status, mismatches=mismatch, identity_issues=issues, proposed_players=proposed,
                   import_eligible=status == "missing_match" and not issues)
        rows.append(row)
        manifest.append({"source": "cricsheet", "external_id": row["external_id"], "match_date": row["match_date"],
                         "format": row["format"], "team_a": row["teams"][0], "team_b": row["teams"][1],
                         "status": "review" if status in {"reviewed_exclusion", "existing_incomplete"}
                         or (status == "missing_match" and issues) else "available",
                         "expected_innings": min(row["expected"]["innings_count"], 4 if row["format"] == "Test" else 2),
                         "fingerprint": row["fingerprint"],
                         "source_url": row["source_url"], "checked_at": row["source_checked_at"]})
    scope = {"start": window["start"], "end": window["end"]}
    archive_version = sha256(json.dumps({"window": scope, "archives": sorted(a["sha256"] for a in archives)}, sort_keys=True).encode()).hexdigest()
    counts = Counter(row["status"] for row in rows)
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "catalog_checked_at": catalog.get("checked_at"),
            "window": window, "scope": "Men's internationals involving at least one ICC Full Member; IPL unchanged",
            "coverage_basis": "Published Cricsheet source archives only; no independent official fixture census",
            "limitations": ["The source withholds some Afghanistan matches and may omit other fixtures.",
                            "A complete source inventory does not establish coverage of every official fixture."],
            "archives": archives, "archive_version": archive_version,
            "summary": {"source_matches": len(rows), "by_format": dict(Counter(row["format"] for row in rows)),
                        **counts, "safe_missing_matches": sum(row["import_eligible"] for row in rows),
                        "missing_by_format": dict(Counter(row["format"] for row in rows if row["status"] == "missing_match")),
                        "missing_matches_requiring_review": sum(row["status"] == "missing_match" and not row["import_eligible"] for row in rows),
                        "review_missing_fixture_ids": [row["external_id"] for row in rows if row["status"] == "missing_match" and not row["import_eligible"]],
                        "existing_complete_with_held_identities": sum(row["status"] == "existing_complete" and any(
                            issue["code"] == "held_composite_identity" for issue in row["identity_issues"]) for row in rows),
                        "latest_source_match": max((row["match_date"] for row in rows), default=None),
                        "catalog_classification_reviews": len(excluded), "catalog_identity_reviews": len(held),
                        "proposed_new_players": [{"source_id": sid, "name": name} for sid, name in sorted(new_players.items())]},
            "matches": rows, "manifest_rows": manifest}


def import_batch(report, database_url, *, apply=False, backup=None, cursor_path=None, limit=20, max_seconds=45, importer=None):
    """Use the established transactional importer for new matches only."""
    if not 1 <= limit <= 20 or not 1 <= max_seconds <= 55:
        raise ValueError("Batches must be 1..20 matches and 1..55 seconds")
    if apply and (backup is None or not Path(backup).is_file() or Path(backup).stat().st_size == 0):
        raise ValueError("Apply requires an existing nonempty database backup file")
    cursor = None
    if cursor_path and Path(cursor_path).exists():
        cursor = json.loads(Path(cursor_path).read_text(encoding="utf-8"))
        if cursor.get("archive_version") != report["archive_version"]:
            raise ValueError("Resume cursor belongs to a different window or archive version")
    last_id = cursor.get("last_external_id") if cursor else None
    selected = [row for row in report["matches"] if row["import_eligible"] and (not last_id or row["external_id"] > last_id)]
    selected.sort(key=lambda row: row["external_id"])
    if not selected:
        return {"mode": "apply" if apply else "preview", "counts": {}, "remaining": 0}
    track_run = importer is None and apply
    if importer is None:
        from data_pipeline.ingestion.scheduled_scorecards import import_postgres
        importer = import_postgres
    with TemporaryDirectory(prefix="crease-recent-backfill-") as directory:
        batch = Path(directory) / "selected.zip"
        with ZipFile(batch, "w") as output:
            for row in selected:
                with ZipFile(row["source_path"]) as source:
                    raw = source.read(row["source_member"])
                if sha256(raw).hexdigest() != row["fingerprint"]:
                    raise ValueError("Source changed after inventory; rebuild the inventory")
                output.writestr(row["external_id"] + ".json", raw)
        tracking = {}
        if track_run:
            from data_pipeline.ingestion import job_tracking
            from data_pipeline.ingestion.scheduled_scorecards import _tracking_transaction
            job_name = 'completed-scorecards-recent-backfill'
            run_id = _tracking_transaction(database_url, lambda db: job_tracking.started(db, 'backfill', job_name=job_name))
            tracking = {'run_id': run_id, 'job_name': job_name}
        try:
            counts = importer(database_url, [batch], apply=apply, eligible_only=True, track_reviews=True,
                              refresh_analytics=True, limit=limit, max_seconds=max_seconds, analytics_budget=60, **tracking)
        except Exception as exc:
            if tracking:
                try:
                    _tracking_transaction(database_url, lambda db: job_tracking.failed(
                        db, run_id, type(exc).__name__, job_name=job_name))
                except Exception:
                    pass  # Preserve the import failure if recording it also fails.
            raise
    if counts.get("busy"):
        return {"mode": "apply" if apply else "preview", "counts": counts, "remaining": len(selected)}
    last_id = counts.get("next_after") or selected[-1]["external_id"]
    remaining = sum(row["external_id"] > last_id for row in selected)
    result = {"mode": "apply" if apply else "preview", "counts": counts, "last_external_id": last_id, "remaining": remaining}
    if apply:
        result["backup"] = {"path": str(backup), "sha256": digest_file(backup)}
        if cursor_path:
            Path(cursor_path).parent.mkdir(parents=True, exist_ok=True)
            Path(cursor_path).write_text(json.dumps({"archive_version": report["archive_version"], "window": report["window"],
                "last_external_id": last_id, "updated_at": datetime.now(timezone.utc).isoformat()}, indent=2), encoding="utf-8")
    return result


def apply_manifest(database_url, rows):
    """Persist reviewed metadata only; root schema migration and backup precede this."""
    from contextlib import closing
    import psycopg2
    from data_pipeline.ingestion.scheduled_scorecards import PostgresStatements
    from data_pipeline.ingestion.source_manifest import upsert_manifest_rows

    with closing(psycopg2.connect(database_url, connect_timeout=8)) as connection:
        with connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout TO '12s'")
            cursor.execute("SELECT external_id FROM crease_ingest.scorecard_import_reviews WHERE resolved_at IS NULL")
            reviews = {row[0] for row in cursor.fetchall()}
            checked = [{**row, "status": "review" if row["external_id"] in reviews else row["status"]} for row in rows]
            return upsert_manifest_rows(PostgresStatements(cursor), checked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    parser.add_argument("--directory", type=Path, default=Path("data/raw/recent-window"))
    parser.add_argument("--download", action="store_true", help="Acquire each window year once; stop on denied or limited access")
    parser.add_argument("--catalog", type=Path, help="Use a previously exported read-only catalog snapshot")
    parser.add_argument("--output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview-import", action="store_true", help="Run a bounded importer batch and roll it back")
    mode.add_argument("--apply", action="store_true", help="Commit a bounded batch of clear new matches")
    parser.add_argument("--backup", type=Path, help="Existing database backup required for apply")
    parser.add_argument("--apply-manifest", action="store_true", help="With --apply, also record reviewed source metadata")
    parser.add_argument("--cursor", type=Path, help="Apply-only resume state, bound to window and source digests")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--max-seconds", type=int, default=45)
    args = parser.parse_args()
    if args.apply_manifest and not args.apply:
        parser.error("--apply-manifest requires --apply and its database backup")
    from dotenv import load_dotenv
    load_dotenv(".env")
    window = window_bounds(args.as_of)
    years = range(int(window["start"][:4]), int(window["end"][:4]) + 1)
    paths = args.sources or [args.directory / f"{year}_male_json.zip" for year in years]
    if args.download:
        if args.sources:
            parser.error("--download uses the annual directory; omit explicit sources")
        paths = [download_year(year, args.directory) for year in years]
    catalog = json.loads(args.catalog.read_text(encoding="utf-8")) if args.catalog else read_catalog(os.environ["DATABASE_URL"], window)
    if catalog.get("window", {}).get("start") != window["start"] or catalog.get("window", {}).get("end") != window["end"]:
        raise ValueError("Catalog snapshot belongs to a different selected window")
    rows, archives = collect_sources(paths, window)
    report = build_inventory(rows, archives, catalog, window)
    if args.preview_import or args.apply:
        report["import"] = import_batch(report, os.environ["DATABASE_URL"], apply=args.apply, backup=args.backup,
            cursor_path=args.cursor, limit=args.limit, max_seconds=args.max_seconds)
    if args.apply_manifest and not report["import"]["counts"].get("busy"):
        report["manifest_rows_written"] = apply_manifest(os.environ["DATABASE_URL"], report["manifest_rows"])
    output = args.output or Path(f"data/processed/recent-window-inventory-{args.as_of.isoformat()}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), **report["summary"], **({"import": report["import"]} if "import" in report else {})}))


if __name__ == "__main__":
    main()
