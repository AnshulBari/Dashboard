"""Offline checks for durable checkpoints, quarantines and freshness metadata."""

from datetime import datetime, timedelta, timezone
import json
import sqlite3
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.models import entities  # noqa: F401
from backend.routes.catalog import router as catalog_router
from backend.utils.database import Base, get_db
from backend.main import add_edge_cache_headers
from data_pipeline.ingestion import job_tracking
from data_pipeline.ingestion import scheduled_scorecards
from data_pipeline.ingestion.import_tracking import (
    create_sqlite_review_table, record_review, resolve_review, review_due,
)


def tracking_tables(db):
    db.execute(
        "CREATE TABLE scorecard_job_state (job_name TEXT PRIMARY KEY, start_after TEXT, "
        "consecutive_failures INTEGER NOT NULL DEFAULT 0, next_retry_at TEXT, "
        "last_attempt_at TEXT, last_success_at TEXT, last_data_at TEXT, last_status TEXT, analytics_date TEXT)"
    )
    db.execute(
        "CREATE TABLE scorecard_job_runs (id TEXT PRIMARY KEY, job_name TEXT, mode TEXT, "
        "started_at TEXT, finished_at TEXT, status TEXT, counts TEXT, error_code TEXT)"
    )
    create_sqlite_review_table(db)


def test_checkpoint_changes_atomically_with_import_and_replays_without_revision_bump():
    with sqlite3.connect(':memory:') as db:
        tracking_tables(db)
        run_id = job_tracking.started(db, 'scheduled')
        db.commit()
        db.execute('BEGIN')
        job_tracking.finished(db, run_id, {'added': 1, 'next_after': '123'}, auto_cursor=True)
        assert job_tracking.state(db)[0] == '123'
        db.rollback()
        assert job_tracking.state(db)[0] is None
        assert db.execute('SELECT last_data_at FROM scorecard_job_state').fetchone()[0] is None

        job_tracking.finished(db, run_id, {'added': 1, 'next_after': '123'}, auto_cursor=True)
        db.commit()
        revision = db.execute('SELECT last_data_at FROM scorecard_job_state').fetchone()[0]
        replay_id = job_tracking.started(db, 'scheduled')
        job_tracking.finished(db, replay_id, {'unchanged': 1}, auto_cursor=True)
        assert job_tracking.state(db)[0] is None  # End of the archive wraps to the next scan.
        assert db.execute('SELECT last_data_at FROM scorecard_job_state').fetchone()[0] == revision


def test_failure_backoff_does_not_advance_cursor_or_success_timestamp():
    with sqlite3.connect(':memory:') as db:
        tracking_tables(db)
        first = job_tracking.started(db, 'scheduled')
        job_tracking.finished(db, first, {'added': 1, 'next_after': '123'}, auto_cursor=True)
        success = db.execute('SELECT last_success_at FROM scorecard_job_state').fetchone()[0]
        second = job_tracking.started(db, 'scheduled')
        job_tracking.failed(db, second, 'ArchiveUnavailable')
        cursor, failures, retry_at = job_tracking.state(db)
        assert cursor == '123'
        assert failures == 1
        assert not job_tracking.retry_due(retry_at)
        assert job_tracking.retry_due(retry_at, now=datetime.now(timezone.utc) + timedelta(hours=1))
        assert db.execute('SELECT last_success_at FROM scorecard_job_state').fetchone()[0] == success
        third = job_tracking.started(db, 'scheduled')
        job_tracking.finished(db, third, {'unchanged': 1}, auto_cursor=True)
        assert job_tracking.state(db) == (None, 0, None)


def test_overlapping_busy_job_preserves_success_and_checkpoint():
    with sqlite3.connect(':memory:') as db:
        tracking_tables(db)
        first = job_tracking.started(db, 'scheduled')
        job_tracking.finished(db, first, {'added': 1, 'next_after': '456'}, auto_cursor=True)
        before = db.execute('SELECT * FROM scorecard_job_state').fetchone()
        overlapping = job_tracking.started(db, 'scheduled')
        job_tracking.finished(db, overlapping, {'busy': 1}, auto_cursor=True)
        after = db.execute('SELECT * FROM scorecard_job_state').fetchone()
        # Only the attempted-at timestamp may change; the catalog checkpoint cannot.
        assert before[:4] == after[:4]
        assert before[5:] == after[5:]
        assert db.execute('SELECT status FROM scorecard_job_runs WHERE id = ?', (overlapping,)).fetchone() == ('busy',)


def test_review_backoff_has_a_retry_cap_and_new_source_revision_reopens_it():
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    raw = b'{"meta":{"revision":1}}'
    with sqlite3.connect(':memory:') as db:
        create_sqlite_review_table(db)
        record_review(db, '123', raw, 'totals mismatch', now=now)
        assert not review_due(db, '123', raw, now=now + timedelta(minutes=14))
        assert review_due(db, '123', raw, now=now + timedelta(minutes=15))
        for _ in range(3):
            record_review(db, '123', raw, 'totals mismatch', now=now)
        assert not review_due(db, '123', raw, now=now + timedelta(days=1))
        assert review_due(db, '123', b'{"meta":{"revision":2}}', now=now)
        resolve_review(db, '123')
        assert review_due(db, '123', raw, now=now)


def test_interrupted_run_is_visible_and_old_finished_history_is_bounded():
    with sqlite3.connect(':memory:') as db:
        tracking_tables(db)
        old = job_tracking.started(db, 'scheduled')
        db.execute(
            'UPDATE scorecard_job_runs SET started_at = ? WHERE id = ?',
            ((datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat(), old),
        )
        job_tracking.started(db, 'scheduled')
        assert db.execute('SELECT status, error_code FROM scorecard_job_runs WHERE id = ?', (old,)).fetchone() == ('failed', 'interrupted')


def test_catalog_status_is_operationally_truthful_and_never_exposes_review_details():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        raw = conn.connection.driver_connection
        tracking_tables(raw)
    app = FastAPI()
    app.middleware('http')(add_edge_cache_headers)
    app.include_router(catalog_router, prefix='/api/catalog')
    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_db] = session
    with TestClient(app) as client:
        response = client.get('/api/catalog/status')
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'public, max-age=0, must-revalidate'
        assert 's-maxage=30' in response.headers['cdn-cache-control']
        assert response.json()['last_status'] == 'not_configured'
        with engine.begin() as conn:
            raw = conn.connection.driver_connection
            run_id = job_tracking.started(raw, 'scheduled')
            job_tracking.finished(raw, run_id, {'added': 1, 'review': 1}, auto_cursor=True)
            record_review(raw, '123', b'bad', 'private diagnostic value')
        data = client.get('/api/catalog/status').json()
        assert data['last_status'] == 'partial'
        assert data['pending_review'] == 1
        assert data['catalog_revision']
        assert data['last_success_at']
        assert 'private diagnostic value' not in json.dumps(data)
        with engine.begin() as conn:
            old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            conn.execute(text('UPDATE scorecard_job_state SET last_attempt_at = :old'), {'old': old})
            raw = conn.connection.driver_connection
            backfill = job_tracking.started(raw, 'backfill', job_name='completed-scorecards-backfill')
            job_tracking.finished(raw, backfill, {'added': 1}, job_name='completed-scorecards-backfill')
        assert client.get('/api/catalog/status').json()['last_status'] == 'delayed'
    engine.dispose()


def test_source_failure_is_recorded_and_later_schedule_respects_backoff(monkeypatch):
    with sqlite3.connect(':memory:') as db:
        tracking_tables(db)
        def transaction(_url, action):
            with db:
                return action(db)
        calls = []
        def unavailable(*_args, **_kwargs):
            calls.append('download')
            raise scheduled_scorecards.ArchiveUnavailable('upstream unavailable')
        monkeypatch.setattr(scheduled_scorecards, '_tracking_transaction', transaction)
        monkeypatch.setattr(scheduled_scorecards, 'download_archive', unavailable)
        with pytest.raises(scheduled_scorecards.ArchiveUnavailable):
            scheduled_scorecards.run_scheduled_import('unused', apply=True)
        assert db.execute('SELECT status, error_code FROM scorecard_job_runs').fetchone() == ('failed', 'ArchiveUnavailable')
        assert scheduled_scorecards.run_scheduled_import('unused', apply=True) == {'retry_deferred': 1}
        assert calls == ['download']
        assert job_tracking.state(db)[0] is None


def test_preview_never_records_a_success_or_changes_checkpoint(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduled_scorecards, '_tracking_transaction', lambda *_args: pytest.fail('Preview wrote tracking state'))
    monkeypatch.setattr(scheduled_scorecards, 'download_archive', lambda *_args, **_kwargs: None)
    def preview(_url, _sources, **options):
        calls.append(options)
        return {'added': 1}
    monkeypatch.setattr(scheduled_scorecards, 'import_postgres', preview)
    assert scheduled_scorecards.run_scheduled_import('unused', apply=False) == {'added': 1}
    assert calls[0]['apply'] is False
    assert calls[0]['auto_cursor'] is False
    assert calls[0]['refresh_analytics'] is True
    assert calls[0]['refresh_daily'] is True


def test_daily_analytics_expiry_advances_cache_revision_without_a_new_match():
    with sqlite3.connect(':memory:') as db:
        tracking_tables(db)
        run_id = job_tracking.started(db, 'scheduled')
        job_tracking.finished(db, run_id, {'unchanged': 20, 'daily_analytics_refreshed': 1}, auto_cursor=True)
        row = db.execute('SELECT last_data_at, analytics_date FROM scorecard_job_state').fetchone()
        assert row[0]
        assert row[1] == datetime.now(timezone.utc).date().isoformat()
