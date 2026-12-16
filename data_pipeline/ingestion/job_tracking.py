"""Small, transactional checkpoints and operational history for scheduled imports."""

from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4


JOB_NAME = 'completed-scorecards'


def utcnow():
    return datetime.now(timezone.utc)


def state(db, job_name=JOB_NAME):
    row = db.execute(
        "SELECT start_after, consecutive_failures, next_retry_at FROM scorecard_job_state WHERE job_name = ?",
        (job_name,),
    ).fetchone()
    return row or (None, 0, None)


def retry_due(value, *, now=None):
    if value is None:
        return True
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (now or utcnow()) >= value


def started(db, mode, *, job_name=JOB_NAME):
    now = utcnow()
    # A function killed by its host cannot write its own failure record. Replays
    # are safe, and the next invocation exposes that interrupted attempt.
    db.execute(
        "UPDATE scorecard_job_runs SET status = 'failed', finished_at = ?, error_code = 'interrupted' "
        "WHERE status = 'running' AND started_at < ?",
        (now.isoformat(), (now - timedelta(minutes=10)).isoformat()),
    )
    db.execute(
        "DELETE FROM scorecard_job_runs WHERE finished_at < ? AND status <> 'running'",
        ((now - timedelta(days=30)).isoformat(),),
    )
    run_id = str(uuid4())
    db.execute(
        "INSERT INTO scorecard_job_runs (id, job_name, mode, started_at, status, counts) "
        "VALUES (?, ?, ?, ?, 'running', '{}')",
        (run_id, job_name, mode, now.isoformat()),
    )
    db.execute(
        "INSERT INTO scorecard_job_state (job_name, last_attempt_at) VALUES (?, ?) "
        "ON CONFLICT (job_name) DO UPDATE SET last_attempt_at = excluded.last_attempt_at",
        (job_name, now.isoformat()),
    )
    return run_id


def finished(db, run_id, counts, *, job_name=JOB_NAME, auto_cursor=False):
    now = utcnow().isoformat()
    status = 'busy' if counts.get('busy') else (
        'partial' if counts.get('review') or counts.get('review_deferred') else 'succeeded'
    )
    db.execute(
        "UPDATE scorecard_job_runs SET status = ?, finished_at = ?, counts = ? WHERE id = ?",
        (status, now, json.dumps(dict(counts)), run_id),
    )
    if status == 'busy':
        return
    changed = any(counts.get(key, 0) for key in ('added', 'corrected', 'analytics_refreshed', 'daily_analytics_refreshed'))
    db.execute(
        "UPDATE scorecard_job_state SET last_success_at = ?, last_status = ?, "
        "consecutive_failures = 0, next_retry_at = NULL, "
        "last_data_at = CASE WHEN ? THEN ? ELSE last_data_at END "
        "WHERE job_name = ?",
        (now, status, changed, now, job_name),
    )
    if auto_cursor:
        db.execute(
            "UPDATE scorecard_job_state SET start_after = ? WHERE job_name = ?",
            (counts.get('next_after'), job_name),
        )
    if counts.get('daily_analytics_refreshed'):
        db.execute(
            'UPDATE scorecard_job_state SET analytics_date = ? WHERE job_name = ?',
            (utcnow().date().isoformat(), job_name),
        )


def failed(db, run_id, error_code, *, job_name=JOB_NAME):
    now = utcnow()
    failures = state(db, job_name)[1] + 1
    retry_at = now + timedelta(minutes=min(15 * 2 ** min(failures - 1, 5), 360))
    db.execute(
        "UPDATE scorecard_job_runs SET status = 'failed', finished_at = ?, error_code = ? WHERE id = ?",
        (now.isoformat(), error_code, run_id),
    )
    db.execute(
        "UPDATE scorecard_job_state SET consecutive_failures = ?, next_retry_at = ?, last_status = 'failed' "
        "WHERE job_name = ?",
        (failures, retry_at.isoformat(), job_name),
    )
