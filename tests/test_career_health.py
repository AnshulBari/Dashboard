"""Career health distinguishes normal queue work, stale facts and failed checks."""
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from backend.services.career_health import career_health_snapshot, clear_career_health_cache, unavailable_career_health

NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    clear_career_health_cache()
    with Session(engine) as session:
        yield session
    clear_career_health_cache(); engine.dispose()


def add_source(db, *, fmt="ODI", ready=True):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name) VALUES(:id,'Private Test Name')"), {"id": pid})
    db.execute(text("""INSERT INTO player_career_records
        (player_id,format,scope,source,source_player_id,source_url,source_name,source_country,
         source_checked_at,data_updated_at,fingerprint,matches,batting_innings,not_outs,runs,
         bowling_innings,wickets,missing_fields,impact_ready)
        VALUES(:id,:fmt,:scope,'Cricbuzz','secret-player-id','https://example.com/private',
        'Private Test Name','India',:now,:now,'hash',10,10,1,100,0,0,'[]',:ready)"""),
        {"id": pid, "fmt": fmt, "scope": "ipl" if fmt == "T20" else "international", "now": NOW.isoformat(), "ready": ready})
    return pid


def enqueue(db, pid, *, success=NOW, next_at=None, last_match="2026-12-01", attempts=0, error=None, attempted=NOW):
    def stamp(value):
        return value.isoformat() if isinstance(value, datetime) else value
    db.execute(text("""INSERT INTO career_sync_players
        (player_id,source_player_id,source_name,source_url,identity_method,identity_evidence,
         last_checked_at,last_success_at,last_match_date,next_check_at,last_error,attempts)
        VALUES(:id,'private-id','Private Test Name','https://example.com/private','reviewed',
        '{"secret":"must-not-leak"}',:attempted,:success,:last_match,:next_at,:error,:attempts)"""),
        {"id": pid, "success": stamp(success), "attempted": stamp(attempted), "last_match": last_match,
         "next_at": stamp(next_at or NOW + timedelta(days=1)), "error": error, "attempts": attempts})


def test_idle_schedule_does_not_look_failed_when_nothing_is_due(db):
    pid = add_source(db); enqueue(db, pid)
    result = career_health_snapshot(db, now=NOW)
    assert result["status"] == "healthy"
    assert result["queue"]["due"] == result["freshness"]["stale_owners"] == 0
    assert result["queue"]["recent_appearance"] == 1


def test_due_fresh_work_is_queued_not_a_stale_source_failure(db):
    pid = add_source(db); enqueue(db, pid, next_at=NOW - timedelta(minutes=15))
    result = career_health_snapshot(db, now=NOW)
    assert result["status"] == "queued" and result["queue"]["due"] == 1
    assert result["reasons"] == [] and result["freshness"]["stale_owners"] == 0


def test_fresh_attempt_never_hides_stale_success_or_source_failure(db):
    pid = add_source(db)
    enqueue(db, pid, success=NOW - timedelta(days=5), attempted=NOW,
            attempts=2, error="credential=super-secret; Private Test Name")
    result = career_health_snapshot(db, now=NOW)
    assert result["status"] == "attention"
    assert result["freshness"]["recent_stale"] == 1 and result["queue"]["retrying"] == 1
    assert "source_checks_stale" in result["reasons"]
    assert "source_retries_pending" in result["reasons"]
    public = json.dumps(result)
    assert all(value not in public for value in (pid, "super-secret", "Private Test Name", "must-not-leak", "https://", "private-id"))


def test_older_or_unknown_source_uses_30_days_plus_grace_not_active_policy(db):
    old = add_source(db); unknown = add_source(db)
    enqueue(db, old, success=NOW - timedelta(days=32), last_match="2013-11-14")
    enqueue(db, unknown, success=NOW - timedelta(days=34), last_match=None)
    result = career_health_snapshot(db, now=NOW)
    assert result["queue"]["older_or_unknown_appearance"] == 2
    assert result["queue"]["missing_last_match_date"] == 1
    assert result["freshness"]["older_or_unknown_stale"] == 1
    assert result["policy"]["last_appearance_does_not_assert_retirement"] is True


def test_grace_boundary_is_strict_and_never_checked_is_not_fabricated_freshness(db):
    exact = add_source(db); never = add_source(db)
    enqueue(db, exact, success=NOW - timedelta(days=4))
    enqueue(db, never, success=None)
    result = career_health_snapshot(db, now=NOW)
    assert result["freshness"]["stale_owners"] == 0
    assert result["queue"]["never_successful"] == 1
    assert "source_checks_never_succeeded" in result["reasons"]


def test_sources_without_queue_identity_and_queue_without_sources_are_reported(db):
    unmonitored = add_source(db)
    queue_only = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name) VALUES(:id,'Queue Only')"), {"id": queue_only})
    enqueue(db, queue_only)
    result = career_health_snapshot(db, now=NOW)
    assert result["coverage"]["verified_owners_without_refresh_identity"] == 1
    assert result["queue"]["without_source_records"] == 1
    assert result["status"] == "attention"
    assert unmonitored not in json.dumps(result)


def test_coverage_counts_source_owners_and_unique_legacy_formats_without_summing_aliases(db):
    pid = add_source(db, ready=False); enqueue(db, pid)
    for table, fields in (("player_batting_stats", "matches,innings,runs"), ("player_bowling_stats", "matches,innings,wickets")):
        db.execute(text(f"INSERT INTO {table}(id,player_id,format,period,{fields}) VALUES(:id,:pid,'Test','career',5,5,10)"),
                   {"id": str(uuid4()), "pid": pid})
    result = career_health_snapshot(db, now=NOW)
    assert result["coverage"]["catalog_entries"] == 1
    assert result["coverage"]["verified_career_owners"] == 1
    assert result["coverage"]["legacy_only_format_records"] == 1  # batting+bowling are one Test format
    assert result["coverage"]["records_marked_not_impact_ready"] == 1
    assert result["coverage"]["formats"] == {"Test": 0, "ODI": 1, "T20I": 0, "T20": 0}


def test_missing_schema_is_not_configured_not_a_false_healthy_zero(db):
    engine = create_engine("sqlite://")
    with Session(engine) as empty:
        result = career_health_snapshot(empty, now=NOW)
    engine.dispose()
    assert result["status"] == "not_configured"
    assert result["queue"] is result["coverage"] is None


def test_empty_installed_schema_is_empty_not_failed(db):
    result = career_health_snapshot(db, now=NOW)
    assert result["status"] == "empty" and result["reasons"] == []


def test_sqlite_mixed_orm_and_iso_timestamps_compare_as_instants(db):
    pid = add_source(db)
    enqueue(db, pid, next_at="2026-12-24 23:00:00.000000", success="2026-12-20 23:00:00.000000")
    result = career_health_snapshot(db, now=NOW)
    assert result["queue"]["due"] == 0 and result["freshness"]["stale_owners"] == 0


def test_cache_is_bounded_and_returned_snapshots_cannot_mutate_each_other(db):
    pid = add_source(db); enqueue(db, pid)
    selects = []
    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def query(_conn, _cursor, statement, _parameters, _context, _many):
        selects.append(statement)
    first = career_health_snapshot(db)
    count = len(selects)
    second = career_health_snapshot(db)
    assert count == 3 and len(selects) == count
    first["coverage"]["formats"]["ODI"] = 999
    assert second["coverage"]["formats"]["ODI"] == 1
    assert all(not q.lstrip().upper().startswith(("UPDATE", "DELETE", "INSERT", "ALTER")) for q in selects)


def test_explicit_clock_bypasses_cache_and_unavailable_fallback_has_no_exception(db):
    pid = add_source(db); enqueue(db, pid)
    assert career_health_snapshot(db, now=NOW)["status"] == "healthy"
    assert career_health_snapshot(db, now=NOW + timedelta(days=5))["status"] == "attention"
    assert unavailable_career_health(now=NOW)["status"] == "unavailable"
