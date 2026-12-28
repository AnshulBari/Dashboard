"""Public catalog coverage and ingestion freshness, without operational secrets."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.utils.database import get_db
from backend.services.coverage import coverage_report
from backend.services.career_records import career_revision
from backend.services.career_metadata import profile_revision
from backend.services.career_health import career_health_snapshot, unavailable_career_health
from backend.services.recent_coverage import recent_coverage_snapshot, recent_source_revision
from backend.utils.validation import format_scope_clause
from sqlalchemy.exc import SQLAlchemyError


router = APIRouter()


@router.get('/coverage')
def catalog_coverage(db: Session = Depends(get_db)):
    return coverage_report(db)


@router.get('/recent-coverage')
def catalog_recent_coverage(format: str | None = Query(default=None), db: Session = Depends(get_db)):
    scope, _, _ = format_scope_clause('format', format)
    return recent_coverage_snapshot(db, scope, scope != 'T20')


def _date(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


def _newest_revision(*values):
    dates = []
    for value in values:
        if value:
            parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
            dates.append(parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc))
    return max(dates).isoformat() if dates else None


def _metadata_exists(db):
    if db.get_bind().dialect.name == 'postgresql':
        return db.execute(text(
            "SELECT to_regclass('crease_ingest.scorecard_job_state') IS NOT NULL "
            "AND to_regclass('crease_ingest.scorecard_job_runs') IS NOT NULL "
            "AND to_regclass('crease_ingest.scorecard_import_reviews') IS NOT NULL"
        )).scalar()
    return db.execute(text(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' "
        "AND name IN ('scorecard_job_state', 'scorecard_job_runs', 'scorecard_import_reviews')"
    )).scalar() == 3


@router.get('/status')
def catalog_status(response: Response, db: Session = Depends(get_db)):
    # This public metadata changes on the 15-minute import schedule. A short
    # edge lifetime avoids a database round trip on every initial page load.
    latest = db.execute(text(
        "SELECT MAX(match_date) FROM matches WHERE COALESCE(is_live, false) = false "
        "AND match_date <= CURRENT_DATE "
        "AND result_type IN ('win', 'tie', 'draw', 'no_result', 'abandoned')"
    )).scalar()
    result = {
        'source': 'Cricsheet',
        'latest_match_date': _date(latest),
        'last_success_at': None,
        'last_attempt_at': None,
        'last_status': 'not_configured',
        'catalog_revision': _newest_revision(career_revision(db), profile_revision(db), recent_source_revision(db)),
        'pending_review': 0,
        'batch_pending': False,
        'next_retry_at': None,
        'coverage': {
            'scope': 'Men\'s internationals involving at least one of the 12 Test-playing nations, plus IPL',
            'formats': ['T20I', 'ODI', 'Test', 'T20'],
            'career_totals': 'Profiles use published full-career summaries where verified. Unverified formats are explicitly marked as partial catalog totals.',
            'advanced_analytics': 'Advanced ball-by-ball metrics have separate historical coverage and are not extended by scorecard-only updates.',
        },
        'update_schedule': 'Checks for published scorecards every 15 minutes',
        'source_delay_notice': 'Updates follow Cricsheet publication, which can lag behind live match results.',
    }
    try:
        result['career_refresh'] = career_health_snapshot(db)
    except SQLAlchemyError:
        db.rollback()
        result['career_refresh'] = unavailable_career_health()
    if not _metadata_exists(db):
        return result
    prefix = 'crease_ingest.' if db.get_bind().dialect.name == 'postgresql' else ''
    dates = db.execute(text(
        f'SELECT MAX(last_success_at), MAX(last_attempt_at) FROM {prefix}scorecard_job_state '
        "WHERE job_name = 'completed-scorecards'"
    )).one()
    revision = db.execute(text(
        f'SELECT MAX(last_data_at) FROM {prefix}scorecard_job_state'
    )).scalar()
    result.update(
        last_success_at=_date(dates[0]), last_attempt_at=_date(dates[1]),
        catalog_revision=_newest_revision(result['catalog_revision'], revision),
    )
    row = db.execute(text(
        f"SELECT last_status, start_after, next_retry_at FROM {prefix}scorecard_job_state "
        "WHERE job_name = 'completed-scorecards'"
    )).first()
    if row:
        result.update(last_status=row[0], batch_pending=row[1] is not None, next_retry_at=_date(row[2]))
    latest_run = db.execute(text(
        f"SELECT status FROM {prefix}scorecard_job_runs WHERE mode = 'scheduled' "
        "AND status <> 'busy' ORDER BY started_at DESC LIMIT 1"
    )).scalar()
    if latest_run:
        result['last_status'] = latest_run
    attempt = dates[1]
    if attempt:
        if isinstance(attempt, str):
            attempt = datetime.fromisoformat(attempt)
        if attempt.tzinfo is None:
            attempt = attempt.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - attempt > timedelta(minutes=45):
            result['last_status'] = 'delayed'
    result['pending_review'] = db.execute(text(
        f'SELECT COUNT(*) FROM {prefix}scorecard_import_reviews WHERE resolved_at IS NULL'
    )).scalar() or 0
    return result
