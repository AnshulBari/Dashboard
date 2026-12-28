"""Download a Cricsheet archive and import it into Postgres."""

from pathlib import Path
from contextlib import closing
from datetime import date
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

import httpx
import psycopg2

from data_pipeline.ingestion.completed_scorecards import import_sources
from data_pipeline.ingestion import job_tracking
from data_pipeline.ingestion.scorecard_scope import rolling_window_start


SOURCE_URL = "https://cricsheet.org/downloads/recently_added_30_male_json.zip"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_MATCH_BYTES = 4 * 1024 * 1024
MAX_MATCHES = 600
YEAR_ARCHIVE_URL = "https://cricsheet.org/downloads/{year}_male_json.zip"
MAX_YEAR_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_YEAR_MATCHES = 6000


class ArchiveUnavailable(RuntimeError):
    """The source did not provide a usable archive."""


def _backfill_position(value, since, today):
    """Keep the annual archive and match offset together in the saved cursor."""
    year, after = since.year, value
    if value and ":" in value:
        match = re.fullmatch(r"([0-9]{4}):([0-9]+)", value)
        if not match:
            raise ValueError("invalid annual backfill cursor")
        year, after = int(match[1]), match[2]
    if after and not re.fullmatch(r"[0-9]+", after):
        raise ValueError("invalid backfill match offset")
    if year < since.year:
        return since.year, None
    if year > today.year:
        raise ValueError("backfill cursor is outside the rolling window")
    return year, None if after == "0" else after


def download_archive(path, *, backfill=False, year=None):
    if backfill:
        year = year or job_tracking.utcnow().year
        source_url = YEAR_ARCHIVE_URL.format(year=year)
    else:
        source_url = SOURCE_URL
    try:
        with httpx.stream("GET", source_url, timeout=30) as response:
            response.raise_for_status()
            size = 0
            with path.open("wb") as output:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > (MAX_YEAR_ARCHIVE_BYTES if backfill else MAX_ARCHIVE_BYTES):
                        raise ArchiveUnavailable("Cricsheet archive exceeds the download limit")
                    output.write(chunk)
    except httpx.HTTPError as exc:
        raise ArchiveUnavailable("Cricsheet download failed") from exc
    if not is_zipfile(path):
        raise ArchiveUnavailable("Cricsheet returned a response that is not a ZIP archive")
    with ZipFile(path) as archive:
        matches = [entry for entry in archive.infolist() if re.fullmatch(r"[0-9]+\.json", Path(entry.filename).name)]
        if not matches or len(matches) > (MAX_YEAR_MATCHES if backfill else MAX_MATCHES):
            raise ArchiveUnavailable("Cricsheet archive has an unexpected match count")
        if any(entry.file_size > MAX_MATCH_BYTES for entry in matches):
            raise ArchiveUnavailable("Cricsheet archive has an oversized match file")


class PostgresStatements:
    """Adapt the importer's SQLite parameter markers to psycopg2."""

    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, statement, params=None):
        if isinstance(params, dict):
            statement = re.sub(r":([a-z_][a-z_0-9]*)", r"%(\1)s", statement)
        elif params is not None:
            statement = statement.replace("?", "%s")
        self.cursor.execute(statement, params)
        return self.cursor

    def executemany(self, statement, params):
        self.cursor.executemany(statement.replace("?", "%s"), params)


def import_postgres(
    database_url, sources, *, apply=False, run_id=None,
    job_name=job_tracking.JOB_NAME, auto_cursor=False, refresh_daily=False,
    backfill_year=None, backfill_today=None, resume_saved_cursor=True,
    source_url=None, source_checked_at=None, analytics_budget=None, **options,
):
    if analytics_budget not in (None, 12, 60):
        raise ValueError("analytics budget must be 12 or 60 seconds")
    statement_budget = analytics_budget or (60 if backfill_year else 12)
    with closing(psycopg2.connect(database_url, connect_timeout=8)) as connection:
        with connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL search_path TO crease_ingest, public")
            # Normal polling retains its short statement budget. The explicit
            # backfill's final cohort refresh runs once, and needs a separate
            # budget from its small per-match statements.
            cursor.execute("SET LOCAL statement_timeout TO '60s'" if statement_budget == 60 else
                           "SET LOCAL statement_timeout TO '12s'")
            cursor.execute("SELECT pg_try_advisory_xact_lock(365339301235)")
            if not cursor.fetchone()[0]:
                if apply and run_id:
                    job_tracking.finished(PostgresStatements(cursor), run_id, {"busy": 1}, job_name=job_name)
                return {"busy": 1}
            db = PostgresStatements(cursor)
            if auto_cursor and resume_saved_cursor:
                saved = job_tracking.state(db, job_name)[0]
                if backfill_year:
                    year, after = _backfill_position(
                        saved, date.fromisoformat(options["since"]), backfill_today,
                    )
                    if year != backfill_year:
                        # Another run advanced to the next archive while this
                        # one was downloading; never move its checkpoint back.
                        counts = {"busy": 1}
                        if apply and run_id:
                            job_tracking.finished(db, run_id, counts, job_name=job_name)
                        return counts
                    options["start_after"] = after
                else:
                    options["start_after"] = saved
            if refresh_daily:
                last_refresh = db.execute(
                    'SELECT analytics_date FROM scorecard_job_state WHERE job_name = ?', (job_name,),
                ).fetchone()
                if not last_refresh or str(last_refresh[0]) != job_tracking.utcnow().date().isoformat():
                    options['refresh_scopes'] = tuple(
                        (match_format, None, None) for match_format in ('T20I', 'ODI', 'Test', 'T20')
                    )
            counts = import_sources(db, sources, **options)
            if source_url:
                from data_pipeline.ingestion.source_manifest import record_source_manifest
                statuses = {
                    row[0]: 'review' for row in db.execute(
                        "SELECT external_id FROM scorecard_import_reviews WHERE resolved_at IS NULL"
                    ).fetchall()
                } if options.get('track_reviews') else None
                record_source_manifest(
                    db, sources, source_url=source_url,
                    checked_at=source_checked_at or job_tracking.utcnow().isoformat(),
                    statuses=statuses, since=options.get('since'), until=options.get('until'),
                    preserve_reviews=False,
                )
            if backfill_year:
                counts = dict(counts)
                after = counts.get("next_after")
                if after is not None:
                    counts["next_after"] = f"{backfill_year}:{after}"
                elif backfill_year < backfill_today.year:
                    counts["next_after"] = f"{backfill_year + 1}:0"
                else:
                    _finish_backfill_analytics(db, counts, options["since"], options["until"])
            if apply and run_id:
                job_tracking.finished(db, run_id, counts, job_name=job_name, auto_cursor=auto_cursor)
            if not apply:
                connection.rollback()
    return dict(counts)


def _finish_backfill_analytics(db, counts, since, until):
    """Publish pending new cards together instead of rebuilding every 20 rows."""
    from data_pipeline.ingestion.scorecard_analytics import ANALYTICS_VERSION, refresh_derived_analytics
    pending = db.execute(
        "SELECT m.id FROM matches m JOIN scorecard_imports src ON src.external_id = m.external_id "
        "WHERE m.match_date >= ? AND m.match_date <= ? AND src.analytics_version < ?",
        (since, until, ANALYTICS_VERSION),
    ).fetchall()
    refresh_derived_analytics(
        db, {row[0] for row in pending},
        previous_scopes=tuple((match_format, None, None) for match_format in ('T20I', 'ODI', 'Test', 'T20')),
    )
    db.execute(
        "UPDATE scorecard_imports SET analytics_version = ? WHERE external_id IN "
        "(SELECT external_id FROM matches WHERE match_date >= ? AND match_date <= ?) AND analytics_version < ?",
        (ANALYTICS_VERSION, since, until, ANALYTICS_VERSION),
    )
    counts["backfill_analytics_refreshed"] = 1
    # Existing operational tracking advances catalog_revision for this key.
    counts["daily_analytics_refreshed"] = 1


def _tracking_transaction(database_url, action):
    with closing(psycopg2.connect(database_url, connect_timeout=8)) as connection:
        with connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL search_path TO crease_ingest, public")
            cursor.execute("SET LOCAL statement_timeout TO '8s'")
            return action(PostgresStatements(cursor))


def run_scheduled_import(database_url, *, apply=False, backfill=False, start_after=None):
    job_name = f'{job_tracking.JOB_NAME}-backfill' if backfill else job_tracking.JOB_NAME
    run_id = None
    saved_cursor = None
    if apply:
        def begin(db):
            nonlocal saved_cursor
            current = job_tracking.state(db, job_name)
            if not job_tracking.retry_due(current[2]):
                return None
            saved_cursor = current[0]
            return job_tracking.started(db, 'backfill' if backfill else 'scheduled', job_name=job_name)
        run_id = _tracking_transaction(database_url, begin)
        if run_id is None:
            return {'retry_deferred': 1}
    try:
        today = job_tracking.utcnow().date()
        since = rolling_window_start(today)
        year, after = _backfill_position(start_after or saved_cursor, since, today) if backfill else (None, None)
        with TemporaryDirectory(prefix="crease-scorecards-") as directory:
            archive = Path(directory) / "cricsheet.zip"
            download_options = {"backfill": True, "year": year} if backfill else {}
            download_archive(archive, **download_options)
            options = {
                "eligible_only": True, "limit": 20, "max_seconds": 55,
                "track_reviews": True, "refresh_analytics": True,
            }
            if backfill:
                options.update(
                    since=since.isoformat(), until=today.isoformat(), start_after=after,
                    limit=200, max_seconds=45, defer_new_analytics=True,
                )
            return import_postgres(
                database_url, [archive], apply=apply, run_id=run_id,
                job_name=job_name, auto_cursor=apply,
                refresh_daily=not backfill,
                source_url=YEAR_ARCHIVE_URL.format(year=year) if backfill else SOURCE_URL,
                source_checked_at=job_tracking.utcnow().isoformat(), **options,
                **({"backfill_year": year, "backfill_today": today,
                    "resume_saved_cursor": start_after is None} if backfill else {}),
            )
    except Exception as exc:
        if apply and run_id:
            try:
                _tracking_transaction(database_url, lambda db: job_tracking.failed(
                    db, run_id, type(exc).__name__, job_name=job_name,
                ))
            except psycopg2.Error:
                pass  # Preserve the original failure; logs/HTTP still report it.
        raise
