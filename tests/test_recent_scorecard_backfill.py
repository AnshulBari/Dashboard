"""Bounded source-backed inventories and explicit backfill transactions."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import pytest
from sqlalchemy import create_engine

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from data_pipeline.ingestion.completed_scorecards import import_sources
from data_pipeline.ingestion.import_tracking import create_sqlite_review_table
from data_pipeline.ingestion.scorecard_totals import initialize_career_totals
from data_pipeline.ingestion.source_manifest import record_source_manifest, source_manifest_rows, upsert_manifest_rows

spec = importlib.util.spec_from_file_location("recent_backfill", Path(__file__).parents[1] / "scripts/backfill_recent_scorecards.py")
backfill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backfill)


def match(day="2026-07-01", teams=None, people=None):
    teams = teams or ["India", "Namibia"]
    return {"meta": {"revision": 1}, "info": {
        "dates": [day], "gender": "male", "team_type": "international", "match_type": "T20",
        "balls_per_over": 6, "teams": teams, "players": {teams[0]: ["A", "B"], teams[1]: ["C"]},
        "registry": {"people": people or {"A": "a", "B": "b", "C": "c"}},
        "outcome": {"winner": teams[0], "by": {"runs": 4}}},
        "innings": [{"team": teams[0], "overs": [{"over": 0, "deliveries": [{
            "batter": "A", "non_striker": "B", "bowler": "C", "runs": {"batter": 4, "extras": 0, "total": 4}}]}]}]}


def archive(path, matches):
    with ZipFile(path, "w") as output:
        for mid, payload in matches.items():
            output.writestr(f"{mid}.json", json.dumps(payload))
        output.writestr("README.txt", "Synthetic source for tests")
    return path


def catalog():
    return {"checked_at": "2026-12-27T00:00:00+00:00", "matches": [],
            "teams": [{"id": "india", "canonical_name": "India"}, {"id": "namibia", "canonical_name": "Namibia"}],
            "players": [{"id": "p-a", "canonical_name": "A"}, {"id": "p-b", "canonical_name": "B"},
                        {"id": "p-c", "canonical_name": "C"}],
            "scorecard_ids": [{"source_id": letter, "player_id": f"p-{letter}"} for letter in "abc"],
            "mappings": [], "identity_reviews": [], "classification_reviews": []}


def test_annual_sources_cover_exact_calendar_window_and_associate_opponents(tmp_path):
    first = match("2025-06-27")
    outside = match("2025-06-26")
    women = match(); women["info"]["gender"] = "female"
    club = match(); club["info"].update(team_type="club", event={"name": "Indian Premier League"})
    unfinished = match("2026-12-26"); unfinished["info"]["dates"].append("2026-12-28")
    paths = [archive(tmp_path / "2025_male_json.zip", {"101": first, "102": outside}),
             archive(tmp_path / "2026_male_json.zip", {"201": match(), "202": women, "203": club,
                                                       "204": match(teams=["Namibia", "Nepal"]), "205": unfinished})]
    window = backfill.window_bounds(date(2026, 12, 27))
    rows, facts = backfill.collect_sources(paths, window)
    assert window["start"] == "2025-06-27"
    assert [row["external_id"] for row in rows] == ["101", "201"]
    assert all(row["format"] == "T20I" for row in rows)
    assert len(facts) == 2 and facts[0]["match_count"] == 2
    assert all(len(fact["sha256"]) == 64 for fact in facts)
    assert facts[0]["source_checked_at"] is None  # Local file mtime is not source freshness.
    fake = tmp_path / "blocked.zip"; fake.write_text("<!DOCTYPE html>Access denied")
    with pytest.raises(ValueError, match="ZIP"):
        backfill.collect_sources([fake], window)


def test_inventory_verifies_totals_quarantines_holds_and_identifies_new_ids(tmp_path):
    path = archive(tmp_path / "2026_male_json.zip", {"101": match(), "102": match(),
        "103": match(people={"A": "a", "B": "new-b", "C": "c"})})
    window = backfill.window_bounds(date(2026, 12, 27))
    rows, facts = backfill.collect_sources([path], window)
    db = catalog()
    db["identity_reviews"] = [{"player_id": "p-c", "reason": "Composite"}]
    db["matches"] = [{"external_id": "101", "match_date": "2026-07-01", "format": "T20I",
                       "team_a": "India", "team_b": "Namibia", **rows[0]["expected"]}]
    before = deepcopy(db)
    result = backfill.build_inventory(rows, facts, db, window)
    assert db == before
    assert result["summary"]["existing_complete"] == 1
    assert result["summary"]["missing_match"] == 2
    assert result["summary"]["safe_missing_matches"] == 0
    assert result["manifest_rows"][0]["status"] == "available"
    assert result["manifest_rows"][1]["status"] == "review"
    assert {issue["code"] for issue in result["matches"][2]["identity_issues"]} == {
        "held_composite_identity", "conflicting_player_registry_id"}
    db["matches"][0]["batting_runs"] = 99
    checked = backfill.build_inventory(rows, facts, db, window)
    assert checked["matches"][0]["status"] == "existing_incomplete"
    assert not checked["matches"][0]["import_eligible"]  # Never repair a legacy baseline automatically.


def test_batch_preview_backup_resume_and_source_revision_guards(tmp_path):
    source = archive(tmp_path / "2026_male_json.zip", {"101": match(), "102": match()})
    window = backfill.window_bounds(date(2026, 12, 27))
    rows, facts = backfill.collect_sources([source], window)
    report = backfill.build_inventory(rows, facts, catalog(), window)
    calls = []

    def importer(database_url, sources, **options):
        with ZipFile(sources[0]) as selected:
            calls.append((selected.namelist(), options))
        return {"added": 1, "next_after": "101"}

    cursor = tmp_path / "cursor.json"
    result = backfill.import_batch(report, "unused", cursor_path=cursor, importer=importer, limit=1)
    assert result["remaining"] == 1 and not cursor.exists()
    assert calls[-1][1]["apply"] is False
    assert calls[-1][1]["refresh_analytics"] is True
    assert calls[-1][1]["analytics_budget"] == 60
    with pytest.raises(ValueError, match="backup"):
        backfill.import_batch(report, "unused", apply=True, importer=importer)
    backup = tmp_path / "backup.json"; backup.write_text('{"verified":"backup"}')
    backfill.import_batch(report, "unused", apply=True, backup=backup, cursor_path=cursor, importer=importer, limit=1)
    assert json.loads(cursor.read_text())["last_external_id"] == "101"
    backfill.import_batch(report, "unused", backup=backup, cursor_path=cursor, importer=importer)
    assert calls[-1][0] == ["102.json"]
    changed = deepcopy(report); changed["archive_version"] = "other"
    with pytest.raises(ValueError, match="different window or archive"):
        backfill.import_batch(changed, "unused", cursor_path=cursor, importer=importer)
    source.write_bytes(b"changed after preview")
    with pytest.raises(Exception):
        backfill.import_batch(report, "unused", importer=importer)


def test_manifest_keeps_acquisition_time_separate_from_content_revision(tmp_path):
    path = archive(tmp_path / "2026_male_json.zip", {"101": match()})
    rows = source_manifest_rows([path], source_url="https://cricsheet.org/downloads/2026_male_json.zip",
                                checked_at="2026-12-27T00:00:00+00:00")
    assert rows[0]["format"] == "T20I" and rows[0]["expected_innings"] == 1
    with sqlite3.connect(":memory:") as db:
        db.execute("""CREATE TABLE scorecard_source_manifest(source TEXT,external_id TEXT,match_date TEXT,
            format TEXT,team_a TEXT,team_b TEXT,status TEXT,expected_innings INTEGER,fingerprint TEXT,
            source_url TEXT,checked_at TEXT,updated_at TEXT,PRIMARY KEY(source,external_id))""")
        upsert_manifest_rows(db, rows, now="first", table="scorecard_source_manifest")
        rows[0]["checked_at"] = "2026-12-27T01:00:00+00:00"
        upsert_manifest_rows(db, rows, now="second", table="scorecard_source_manifest")
        assert db.execute("SELECT checked_at,updated_at FROM scorecard_source_manifest").fetchone() == (rows[0]["checked_at"], "first")
        rows[0]["status"] = "review"
        upsert_manifest_rows(db, rows, now="third", table="scorecard_source_manifest")
        assert db.execute("SELECT status,updated_at FROM scorecard_source_manifest").fetchone() == ("review", "third")
        rows[0]["status"] = "available"
        upsert_manifest_rows(db, rows, now="fourth", table="scorecard_source_manifest")
        assert db.execute("SELECT status,updated_at FROM scorecard_source_manifest").fetchone() == ("review", "third")
        upsert_manifest_rows(db, rows, now="fifth", preserve_reviews=False, table="scorecard_source_manifest")
        assert db.execute("SELECT status,updated_at FROM scorecard_source_manifest").fetchone() == ("available", "fifth")
        rows[0]["checked_at"] = "2026-12-26T00:00:00+00:00"; rows[0]["status"] = "unavailable"
        upsert_manifest_rows(db, rows, now="old", table="scorecard_source_manifest")
        assert db.execute("SELECT status,updated_at FROM scorecard_source_manifest").fetchone() == ("available", "fifth")


def test_manifest_regulation_innings_and_optional_schema(tmp_path):
    tied = match()
    tied["innings"] *= 4
    test_match = deepcopy(tied)
    test_match["info"]["match_type"] = "Test"
    test_match["innings"] *= 2
    source = archive(tmp_path / "2026_male_json.zip", {"101": tied, "102": test_match})
    rows = source_manifest_rows([source], source_url="https://cricsheet.org/downloads/2026_male_json.zip",
                                checked_at="2026-12-27T00:00:00+00:00")
    assert [row["expected_innings"] for row in rows] == [2, 4]
    with sqlite3.connect(":memory:") as db:
        assert record_source_manifest(db, [source], source_url="source", checked_at="2026-12-27") == 0


def test_native_apply_publishes_data_revision_and_preview_writes_no_tracking(tmp_path, monkeypatch):
    from data_pipeline.ingestion import job_tracking, scheduled_scorecards
    source = archive(tmp_path / "2026_male_json.zip", {"101": match()})
    window = backfill.window_bounds(date(2026, 12, 27))
    rows, facts = backfill.collect_sources([source], window)
    report = backfill.build_inventory(rows, facts, catalog(), window)
    backup = tmp_path / 'backup.json'
    backup.write_text('{"backup":true}')
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE scorecard_job_state(job_name TEXT PRIMARY KEY,start_after TEXT,consecutive_failures INTEGER DEFAULT 0,next_retry_at TEXT,last_attempt_at TEXT,last_success_at TEXT,last_data_at TEXT,last_status TEXT,analytics_date TEXT)')
    db.execute('CREATE TABLE scorecard_job_runs(id TEXT PRIMARY KEY,job_name TEXT,mode TEXT,started_at TEXT,finished_at TEXT,status TEXT,counts TEXT,error_code TEXT)')
    transactions = []
    def transaction(_url, action):
        transactions.append(True)
        with db:
            return action(db)
    def importer(_url, _sources, **options):
        counts = {'added': 1}
        if options['apply']:
            job_tracking.finished(db, options['run_id'], counts, job_name=options['job_name'])
        else:
            assert 'run_id' not in options
        return counts
    monkeypatch.setattr(scheduled_scorecards, '_tracking_transaction', transaction)
    monkeypatch.setattr(scheduled_scorecards, 'import_postgres', importer)
    backfill.import_batch(report, 'unused')
    assert transactions == []
    backfill.import_batch(report, 'unused', apply=True, backup=backup)
    assert db.execute('SELECT job_name,last_data_at FROM scorecard_job_state').fetchone()[0] == 'completed-scorecards-recent-backfill'
    assert db.execute('SELECT last_data_at FROM scorecard_job_state').fetchone()[0]
    assert db.execute('SELECT status FROM scorecard_job_runs').fetchone()[0] == 'succeeded'
    db.close()


def test_manifest_preserves_valid_import_and_quarantine_in_one_transaction(tmp_path):
    database = tmp_path / "catalog.sqlite"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    bad_card = match()
    bad_card["innings"][0]["overs"][0]["deliveries"][0]["runs"]["total"] = 5
    unknown_innings = match()
    unknown_innings["innings"] = None
    bad_date = match("2026-02-30")
    source = archive(tmp_path / "matches.zip", {
        "101": match(), "102": {"info": []}, "103": bad_card,
        "104": bad_date, "105": unknown_innings,
    })
    with ZipFile(source, "a") as output:
        output.writestr("106.json", "{")

    with sqlite3.connect(database) as db:
        db.executemany("INSERT INTO teams (id,canonical_name,short_name) VALUES (?,?,?)",
                       [("india", "India", "IND"), ("namibia", "Namibia", "NAM")])
        db.execute("CREATE TABLE scorecard_imports (external_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,"
                   "fingerprint TEXT NOT NULL,analytics_version INTEGER NOT NULL DEFAULT 0)")
        db.execute("CREATE TABLE scorecard_player_ids (source_id TEXT PRIMARY KEY,player_id TEXT NOT NULL UNIQUE)")
        db.execute("CREATE TABLE scorecard_lineups (match_id TEXT NOT NULL,player_id TEXT NOT NULL,"
                   "team_id TEXT NOT NULL,PRIMARY KEY(match_id,player_id))")
        create_sqlite_review_table(db)
        initialize_career_totals(db)
        db.commit()
        db.execute("BEGIN")
        assert import_sources(db, [source], track_reviews=True) == {"added": 1, "review": 5}
        statuses = {mid: "review" for mid, in db.execute(
            "SELECT external_id FROM scorecard_import_reviews WHERE resolved_at IS NULL")}
        assert record_source_manifest(db, [source], source_url="source",
            checked_at="2026-12-27T00:00:00+00:00", statuses=statuses) == 3

    with sqlite3.connect(database) as db:
        assert db.execute("SELECT external_id FROM matches").fetchall() == [("101",)]
        assert db.execute("SELECT external_id FROM scorecard_import_reviews WHERE resolved_at IS NULL "
                          "ORDER BY external_id").fetchall() == [(str(mid),) for mid in range(102, 107)]
        assert db.execute("SELECT external_id,status,expected_innings FROM scorecard_source_manifest "
                          "ORDER BY external_id").fetchall() == [
            ("101", "available", 1), ("103", "review", 1), ("105", "review", None),
        ]


@pytest.mark.parametrize("changes", [
    {"teams": ["India"]}, {"teams": ["India", ["Namibia"]]},
    {"teams": ["India", ""]}, {"dates": "2026-07-01"},
    {"dates": ["2026-07-01", None]}, {"dates": ["2026-07-02", "2026-07-01"]},
    {"event": []},
])
def test_manifest_skips_untrustworthy_fixture_metadata(tmp_path, changes):
    invalid = match()
    invalid["info"].update(changes)
    source = archive(tmp_path / "matches.zip", {"101": match(), "102": invalid})
    rows = source_manifest_rows([source], source_url="source", checked_at="2026-12-27")
    assert [row["external_id"] for row in rows] == ["101"]
