"""Offline quality reports preserve unknowns and reviewed serving identities."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.models import entities  # noqa: F401
from backend.services.career_quality import accounting_issues, career_quality_snapshot
from backend.services.career_records import clear_schema_cache
from backend.utils.database import Base

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    clear_schema_cache()
    with Session(engine) as session:
        yield session
    clear_schema_cache()
    engine.dispose()


def player(db, *, name="Professional Name", country="India", icc=None):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name,country,icc_id) VALUES(:id,:name,:country,:icc)"),
               {"id": pid, "name": name, "country": country, "icc": icc})
    return pid


def source(db, pid, fmt="ODI", sid=None, **changes):
    data = {"player_id": pid, "format": fmt, "scope": "ipl" if fmt == "T20" else "international",
            "source": "Published", "source_player_id": sid or pid, "source_url": "https://private.invalid/token=secret",
            "source_name": "Different Legal Name", "source_country": "India", "source_checked_at": NOW.isoformat(),
            "data_updated_at": NOW.isoformat(), "last_match_date": "2026-12-01", "fingerprint": "hash",
            "matches": 20, "batting_innings": 20, "not_outs": 2, "runs": 1000, "balls_faced": 1000,
            "bowling_innings": 15, "balls_bowled": 900, "runs_conceded": 600, "wickets": 30,
            "missing_fields": "[]", "impact_ready": True, **changes}
    columns = ",".join(data)
    values = ",".join(f":{column}" for column in data)
    db.execute(text(f"INSERT INTO player_career_records({columns}) VALUES({values})"), data)


def card(db, pid, fmt="Test", *, innings=1, date="2003-01-01", live=False, result="win"):
    tid = db.execute(text("SELECT id FROM teams WHERE canonical_name='India'")).scalar()
    if not tid:
        tid = str(uuid4())
        db.execute(text("INSERT INTO teams(id,canonical_name,short_name) VALUES(:id,'India','IND')"), {"id": tid})
    mid, iid = str(uuid4()), str(uuid4())
    db.execute(text("INSERT INTO matches(id,match_date,format,is_live,result_type) VALUES(:id,:date,:fmt,:live,:result)"),
               {"id": mid, "date": date, "fmt": fmt, "live": live, "result": result})
    db.execute(text("INSERT INTO innings(id,match_id,innings_number,batting_team_id,bowling_team_id) VALUES(:id,:mid,:number,:tid,:tid)"),
               {"id": iid, "mid": mid, "number": innings, "tid": tid})
    db.execute(text("""INSERT INTO match_batting_summary(id,player_id,match_id,innings_id,batting_team_id,runs,balls,is_not_out)
        VALUES(:id,:pid,:mid,:iid,:tid,10,20,false)"""), {"id": str(uuid4()), "pid": pid, "mid": mid, "iid": iid, "tid": tid})
    return mid


def enqueue(db, pid, *, days=0, last_match="2026-12-01"):
    db.execute(text("""INSERT INTO career_sync_players(player_id,source_player_id,source_name,source_url,
        identity_method,identity_evidence,last_checked_at,last_success_at,last_match_date,next_check_at,attempts,last_error)
        VALUES(:pid,'private-provider-id','Private Queue Name','https://private.invalid','reviewed',
        '{"credential":"identity-secret"}',:now,:success,:last_match,:now,2,'password=provider-secret')"""),
               {"pid": pid, "now": NOW.isoformat(), "success": (NOW - timedelta(days=days)).isoformat(), "last_match": last_match})


def codes(report):
    return report["summary"]["counts"]


def test_unknown_values_zero_dismissals_and_split_test_innings_are_legal():
    assert accounting_issues({"format": "Test", "matches": 10, "batting_innings": 20,
                              "not_outs": 20, "runs": 100, "balls_faced": None,
                              "bowling_innings": 20, "wickets": 0}) == []
    assert accounting_issues({"format": "ODI", "matches": None, "batting_innings": None,
                              "not_outs": None, "runs": 100}) == []
    # A stumping off a wide is credited to the bowler without a legal ball.
    assert accounting_issues({"format": "ODI", "matches": 1, "bowling_innings": 1,
                              "balls_bowled": 0, "wickets": 1}) == []


@pytest.mark.parametrize("row,expected", [
    ({"not_outs": 4, "batting_innings": 3}, "not_outs_exceed_innings"),
    ({"format": "ODI", "matches": 1, "batting_innings": 2}, "innings_exceed_match_capacity"),
    ({"bowling_innings": 2, "wickets": 21}, "wickets_exceed_innings_capacity"),
    ({"runs": 10, "fours": 3, "sixes": None}, "boundary_runs_exceed_runs"),
    ({"runs": 90, "hundreds": 1}, "milestone_runs_exceed_runs"),
    ({"runs": -1}, "invalid_count"),
    ({"wickets": 1.5}, "invalid_count"),
    ({"balls_faced": float("nan")}, "invalid_count"),
])
def test_only_known_impossible_accounting_is_flagged(row, expected):
    assert expected in {item["code"] for item in accounting_issues(row)}


def test_missing_formats_require_historical_regulation_scorecards(db):
    pid = player(db)
    source(db, pid, "ODI")
    card(db, pid, "Test", innings=4)
    card(db, pid, "T20I", innings=3)  # super over
    card(db, pid, "T20I", live=True)
    card(db, pid, "T20I", date="2027-01-01")
    card(db, pid, "T20I", result="scheduled")
    report = career_quality_snapshot(db, now=NOW)
    missing = [row for row in report["findings"] if row["code"] == "missing_full_career_format"]
    assert [(row["player_id"], row["format"], row["evidence_matches"]) for row in missing] == [(pid, "Test", 1)]
    assert report["summary"]["errors"] == 0
    assert "unverified_career_identity" not in codes(report)


def test_empty_full_member_alias_is_informational_not_a_missing_career(db):
    canonical = player(db, icc="123")
    empty_alias = player(db, name="Full Professional Name", icc="123")
    source(db, canonical)
    report = career_quality_snapshot(db, now=NOW)
    assert report["summary"]["empty_metadata_aliases_resolved"] == 1
    assert "missing_full_career_format" not in codes(report)
    assert "unverified_career_identity" not in codes(report)
    assert report["impact"]["scopes"]["International"]["all"]["total"] == 1
    assert all(row["player_id"] != empty_alias for row in report["findings"])


def test_reviewed_match_classification_is_distinct_from_missing_careers(db):
    pid = player(db)
    match_id = card(db, pid, "T20I")
    report = career_quality_snapshot(db, now=NOW, match_classification_reviews=[
        {"match_id": match_id, "status": "non_international", "evidence": "private credential=secret"}])
    assert codes(report)["match_classification_disputed"] == 1
    assert "missing_full_career_format" not in codes(report)
    assert "unverified_career_identity" not in codes(report)
    assert report["findings"] == [{"code": "match_classification_disputed", "severity": "warning",
                                    "match_id": match_id, "classification": "non_international"}]
    assert "credential" not in json.dumps(report)


def test_stored_classification_reviews_are_consumed_without_evidence_leaks(db):
    pid = player(db)
    match_id = card(db, pid, "T20I")
    # Compatible with both the additive schema and pre-migration test installs.
    db.execute(text("""CREATE TABLE IF NOT EXISTS match_classification_reviews
        (match_id TEXT PRIMARY KEY, scope TEXT, reason TEXT, evidence JSON, reviewed_at TEXT)"""))
    db.execute(text("""INSERT INTO match_classification_reviews(match_id,scope,reason,evidence,reviewed_at)
        VALUES(:id,'unofficial_t20','private reason','{"token":"private-evidence"}',:now)"""),
               {"id": match_id, "now": NOW.isoformat()})
    clear_schema_cache()
    report = career_quality_snapshot(db, now=NOW)
    assert codes(report)["match_classification_disputed"] == 1
    assert "missing_full_career_format" not in codes(report)
    assert "private-evidence" not in json.dumps(report)


def test_reviewed_alias_source_snapshots_are_selected_not_added_or_conflicted(db):
    canonical, alias = player(db), player(db)
    source(db, canonical, sid="same-provider-id")
    source(db, alias, sid="same-provider-id", runs=9000)
    source(db, alias, "Test", sid="same-provider-id")
    db.execute(text("""INSERT INTO player_identity_links(alias_player_id,canonical_player_id,evidence,created_at)
        VALUES(:alias,:canonical,'{}',:now)"""), {"alias": alias, "canonical": canonical, "now": NOW.isoformat()})
    card(db, alias, "Test")
    report = career_quality_snapshot(db, now=NOW)
    assert "unresolved_source_alias" not in codes(report)
    assert "missing_full_career_format" not in codes(report)
    assert report["summary"]["reviewed_aliases"] == 1
    assert report["summary"]["selected_serving_format_records"] == 2
    assert report["impact"]["scopes"]["ODI"]["all"]["total"] == 1


def test_unlinked_shared_provider_owner_is_reported_without_name_matching(db):
    first, second = player(db), player(db)
    source(db, first, sid="shared")
    source(db, second, sid="shared")
    report = career_quality_snapshot(db, now=NOW)
    assert codes(report)["unresolved_source_alias"] == 2
    assert report["summary"]["errors"] == 0


def test_held_identities_are_excluded_from_served_scores_and_not_zeroed(db):
    pid = player(db)
    source(db, pid)
    card(db, pid)
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES(:id,'private reason','{}',:now)"),
               {"id": pid, "now": NOW.isoformat()})
    report = career_quality_snapshot(db, now=NOW)
    assert codes(report)["identity_held_for_review"] == 1
    assert "missing_full_career_format" not in codes(report)
    assert report["impact"]["scopes"]["International"]["all"]["total"] == 0


def test_freshness_uses_existing_policy_and_never_leaks_retry_details(db):
    recent, old = player(db), player(db)
    source(db, recent)
    source(db, old)
    enqueue(db, recent, days=5)
    enqueue(db, old, days=32, last_match="2001-01-01")
    report = career_quality_snapshot(db, now=NOW)
    assert report["summary"]["stale_source_owners"] == 1
    assert report["freshness"]["freshness"]["recent_stale"] == 1
    assert report["freshness"]["freshness"]["older_or_unknown_stale"] == 0
    rendered = json.dumps(report)
    assert all(secret not in rendered for secret in ("provider-secret", "identity-secret", "token=secret", "Different Legal Name", "Private Queue Name", "https://"))


def test_missing_metrics_are_unrated_and_distribution_counts_are_disjoint(db):
    established, provisional, unknown = player(db), player(db), player(db)
    source(db, established, matches=60, batting_innings=60, balls_faced=3000, bowling_innings=0,
           balls_bowled=0, wickets=0, runs_conceded=0)
    source(db, provisional, matches=3, batting_innings=3, balls_faced=100, bowling_innings=0,
           balls_bowled=0, wickets=0, runs_conceded=0)
    source(db, unknown, balls_faced=None, balls_bowled=None, runs_conceded=None)
    report = career_quality_snapshot(db, now=NOW)
    distribution = report["impact"]["scopes"]["International"]["all"]
    assert (distribution["rated"], distribution["provisional"], distribution["unrated"]) == (1, 1, 1)
    assert sum(distribution[field] for field in ("rated", "provisional", "unrated")) == distribution["total"]
    assert sum(distribution["score_bands"].values()) == distribution["scored"] == 2


def test_findings_are_deterministic_bounded_and_reads_never_write(db):
    pid = player(db)
    card(db, pid)
    source(db, pid, not_outs=21, runs=-1)
    statements = []

    def capture(connection, cursor, statement, parameters, context, many):
        statements.append(statement.strip().split()[0].upper())

    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        first = career_quality_snapshot(db, now=NOW, detail_limit=1)
        second = career_quality_snapshot(db, now=NOW, detail_limit=1)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
    assert first == second
    assert first["summary"]["details_truncated"] is True
    assert len(first["findings"]) == 1 and first["summary"]["findings"] > 1
    assert set(statements) <= {"SELECT", "WITH", "PRAGMA"}


def test_query_count_does_not_grow_per_player(db):
    source(db, player(db))
    career_quality_snapshot(db, now=NOW)  # warm serving's metadata cache
    counts = []

    def capture(*args):
        counts.append(1)

    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        career_quality_snapshot(db, now=NOW)
        small = len(counts)
        for _ in range(20):
            source(db, player(db))
        counts.clear()
        career_quality_snapshot(db, now=NOW)
        assert len(counts) == small
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)


def test_legacy_schema_without_optional_tables_and_exposures_still_audits():
    engine = create_engine("sqlite://")
    with Session(engine) as legacy:
        legacy.execute(text("CREATE TABLE players(id TEXT,canonical_name TEXT,country TEXT)"))
        legacy.execute(text("CREATE TABLE player_batting_stats(id TEXT,player_id TEXT,format TEXT,period TEXT,matches INTEGER,innings INTEGER,runs INTEGER)"))
        legacy.execute(text("CREATE TABLE player_bowling_stats(id TEXT,player_id TEXT,format TEXT,period TEXT,matches INTEGER,innings INTEGER,wickets INTEGER)"))
        legacy.execute(text("INSERT INTO players VALUES('person','Legacy Name','India')"))
        legacy.execute(text("INSERT INTO player_batting_stats VALUES('bat','person','Test','career',10,20,500)"))
        report = career_quality_snapshot(legacy, now=NOW)
    engine.dispose()
    clear_schema_cache()
    assert report["status"] == "incomplete"
    assert report["summary"]["errors"] == 0
    assert report["impact"]["scopes"]["Test"]["all"]["unrated"] == 1
    assert "career_freshness_schema_missing" in report["checks_skipped"]


def test_empty_schema_is_not_reported_as_healthy():
    engine = create_engine("sqlite://")
    with Session(engine) as empty:
        report = career_quality_snapshot(empty, now=NOW)
    engine.dispose()
    assert report["status"] == "not_configured" and report["impact"] is None


def test_cli_sanitizes_database_errors(monkeypatch, tmp_path, capsys):
    main = runpy.run_path(str(Path(__file__).parents[1] / "scripts/audit_career_quality.py"))["main"]
    import backend.services.career_quality as quality

    def fail(*args, **kwargs):
        raise RuntimeError("postgresql://user:credential@private-host; password=secret")

    monkeypatch.setattr(quality, "career_quality_snapshot", fail)
    path = tmp_path / "report.json"
    assert main(["--output", str(path), "--as-of", "2026-12-27"]) == 2
    assert json.loads(path.read_text())["reason"] == "career_quality_audit_failed"
    assert "credential" not in path.read_text() + capsys.readouterr().out


def test_cli_does_not_create_missing_sqlite_database(monkeypatch, tmp_path, capsys):
    main = runpy.run_path(str(Path(__file__).parents[1] / "scripts/audit_career_quality.py"))["main"]
    database_path = tmp_path / "must-not-be-created.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database_path.as_posix()}")
    assert main(["--as-of", "2026-12-27"]) == 2
    assert not database_path.exists()
    assert "unavailable" in capsys.readouterr().out
