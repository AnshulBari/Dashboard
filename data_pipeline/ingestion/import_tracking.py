"""Durable review records for rejected scorecards; never store delivery data."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256


MAX_REVIEW_ATTEMPTS = 4


def review_due(db, external_id, raw, *, now=None):
    now = now or datetime.now(timezone.utc)
    row = db.execute(
        "SELECT fingerprint, attempts, next_retry_at, resolved_at FROM scorecard_import_reviews "
        "WHERE external_id = ?", (external_id,),
    ).fetchone()
    if not row or row[3] is not None or row[0] != sha256(raw).hexdigest():
        return True
    if row[1] >= MAX_REVIEW_ATTEMPTS:
        return False
    retry_at = row[2]
    if isinstance(retry_at, str):
        retry_at = datetime.fromisoformat(retry_at)
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    return now >= retry_at


def record_review(db, external_id, raw, reason, *, now=None):
    now = now or datetime.now(timezone.utc)
    fingerprint = sha256(raw).hexdigest()
    row = db.execute(
        "SELECT fingerprint, attempts, first_seen_at, resolved_at FROM scorecard_import_reviews "
        "WHERE external_id = ?", (external_id,),
    ).fetchone()
    same_revision = bool(row and row[0] == fingerprint and row[3] is None)
    attempts = row[1] + 1 if same_revision else 1
    first_seen = row[2] if same_revision else now.isoformat()
    next_retry = now + timedelta(minutes=min(15 * 2 ** (attempts - 1), 360))
    db.execute(
        "INSERT INTO scorecard_import_reviews "
        "(external_id, fingerprint, attempts, reason, first_seen_at, last_seen_at, next_retry_at, resolved_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, NULL) ON CONFLICT (external_id) DO UPDATE SET "
        "fingerprint = excluded.fingerprint, attempts = excluded.attempts, reason = excluded.reason, "
        "first_seen_at = excluded.first_seen_at, last_seen_at = excluded.last_seen_at, "
        "next_retry_at = excluded.next_retry_at, resolved_at = NULL",
        (external_id, fingerprint, attempts, str(reason)[:500], first_seen, now.isoformat(), next_retry.isoformat()),
    )


def resolve_review(db, external_id):
    db.execute(
        "UPDATE scorecard_import_reviews SET resolved_at = ? WHERE external_id = ? AND resolved_at IS NULL",
        (datetime.now(timezone.utc).isoformat(), external_id),
    )


def create_sqlite_review_table(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS scorecard_import_reviews ("
        "external_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, attempts INTEGER NOT NULL, "
        "reason TEXT NOT NULL, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, "
        "next_retry_at TEXT NOT NULL, resolved_at TEXT)"
    )
