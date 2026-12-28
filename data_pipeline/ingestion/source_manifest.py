"""Record compact source coverage without retaining raw delivery data.

Acquisition time is independent of the content revision used for cache keys.
The caller owns the transaction, source acquisition and import review decisions.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from data_pipeline.ingestion.completed_scorecards import _scope, _source_matches
from data_pipeline.ingestion.scorecard_scope import table_available


STATUSES = {"available", "review", "pending", "unavailable"}
_FIELDS = ("match_date", "format", "team_a", "team_b", "status", "expected_innings",
           "fingerprint", "source_url")


def _source_metadata(raw):
    """Extract only trustworthy fixture metadata from an individual member.

    The importer owns quarantine decisions. An unparseable fixture must not
    abort the batch when the manifest is recorded after those decisions.
    Malformed scorecard details do not prevent retaining known metadata.
    """
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("info"), dict):
            return None
        info = data["info"]
        teams = info["teams"]
        if not isinstance(teams, list) or any(not isinstance(team, str) or not team.strip() for team in teams):
            return None
        fmt, _ = _scope(info)
        dates = info.get("dates")
        if not fmt or not isinstance(dates, list) or not dates or any(not isinstance(day, str) for day in dates):
            return None
        dates = [date.fromisoformat(day).isoformat() for day in dates]
        if dates != sorted(dates):
            return None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    innings = data.get("innings", [])
    expected = min(len(innings), 4 if fmt == "Test" else 2) if isinstance(innings, list) else None
    return {"match_date": dates[0], "last_date": dates[-1], "format": fmt,
            "team_a": teams[0], "team_b": teams[1], "expected_innings": expected}


def source_manifest_rows(sources, *, source_url, checked_at, statuses=None, since=None, until=None):
    """Index only explicitly supplied source matches; never infer absent fixtures."""
    statuses = statuses or {}
    rows = {}
    for path in map(Path, sources):
        for external_id, raw in _source_matches(path):
            metadata = _source_metadata(raw)
            if (metadata is None or (since and metadata["match_date"] < since)
                    or (until and metadata["last_date"] > until)):
                continue
            status = statuses.get(external_id, "available")
            if status not in STATUSES:
                raise ValueError(f"Unsupported source manifest status: {status}")
            row = {"source": "cricsheet", "external_id": external_id,
                   **{key: value for key, value in metadata.items() if key != "last_date"}, "status": status,
                   "fingerprint": sha256(raw).hexdigest(), "source_url": source_url,
                   "checked_at": checked_at}
            if external_id in rows and rows[external_id]["fingerprint"] != row["fingerprint"]:
                raise ValueError(f"Conflicting source manifest match: {external_id}")
            rows[external_id] = row
    return [rows[mid] for mid in sorted(rows)]


def upsert_manifest_rows(db, rows, *, now=None, preserve_reviews=True, table="public.scorecard_source_manifest"):
    """Batch metadata upserts; unchanged acquisitions advance checked_at only.

An identical-source review remains held unless a caller explicitly requests its
release. The public table name is fixed in production; the unqualified name is
accepted for the SQLite test adapter.
"""
    if table not in {"public.scorecard_source_manifest", "scorecard_source_manifest"}:
        raise ValueError("Unexpected manifest table")
    now = now or datetime.now(timezone.utc).isoformat()
    rows = list(rows)
    columns = ("source", "external_id", *_FIELDS, "checked_at", "updated_at")
    effective_status = ("CASE WHEN retained.status IN ('review','unavailable') "
                        "AND excluded.status='available' AND retained.fingerprint=excluded.fingerprint "
                        "THEN retained.status ELSE excluded.status END") if preserve_reviews else "excluded.status"
    before = ",".join(f"retained.{field}" for field in _FIELDS)
    after = ",".join(effective_status if field == "status" else f"excluded.{field}" for field in _FIELDS)
    updates = ",".join(f"{field}={effective_status if field == 'status' else f'excluded.{field}'}" for field in _FIELDS)
    for start in range(0, len(rows), 50):
        batch = rows[start:start + 50]
        for row in batch:
            if row["status"] not in STATUSES or not row.get("checked_at"):
                raise ValueError("Manifest rows need a valid status and acquisition timestamp")
        values = ",".join("(" + ",".join("?" for _ in columns) + ")" for _ in batch)
        params = tuple(value for row in batch for value in (row.get(column) if column != "updated_at" else now for column in columns))
        db.execute(f"INSERT INTO {table} AS retained ({','.join(columns)}) VALUES {values} "
                   f"ON CONFLICT (source,external_id) DO UPDATE SET {updates},checked_at=excluded.checked_at,"
                   f"updated_at=CASE WHEN ({before}) IS DISTINCT FROM ({after}) "
                   "THEN excluded.updated_at ELSE retained.updated_at END "
                   "WHERE excluded.checked_at>=retained.checked_at", params)
    return len(rows)


def record_source_manifest(db, sources, *, source_url, checked_at, statuses=None, since=None, until=None,
                           preserve_reviews=True):
    if not table_available(db, "scorecard_source_manifest"):
        return 0
    rows = source_manifest_rows(sources, source_url=source_url, checked_at=checked_at,
                                statuses=statuses, since=since, until=until)
    table = "scorecard_source_manifest" if isinstance(db, sqlite3.Connection) else "public.scorecard_source_manifest"
    return upsert_manifest_rows(db, rows, table=table, preserve_reviews=preserve_reviews)
