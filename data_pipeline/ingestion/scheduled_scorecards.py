"""Download a Cricsheet archive and import it into Postgres."""

from pathlib import Path
from contextlib import closing
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

import httpx
import psycopg2

from data_pipeline.ingestion.completed_scorecards import import_sources
from data_pipeline.ingestion import job_tracking


SOURCE_URL = "https://cricsheet.org/downloads/recently_added_30_male_json.zip"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_MATCH_BYTES = 4 * 1024 * 1024
MAX_MATCHES = 600
BACKFILL_URL = "https://cricsheet.org/downloads/2026_male_json.zip"


class ArchiveUnavailable(RuntimeError):
    """The source did not provide a usable archive."""


def download_archive(path, *, backfill=False):
    try:
        with httpx.stream("GET", BACKFILL_URL if backfill else SOURCE_URL, timeout=30) as response:
            response.raise_for_status()
            size = 0
            with path.open("wb") as output:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > (128 * 1024 * 1024 if backfill else MAX_ARCHIVE_BYTES):
                        raise ArchiveUnavailable("Cricsheet archive exceeds the download limit")
                    output.write(chunk)
    except httpx.HTTPError as exc:
        raise ArchiveUnavailable("Cricsheet download failed") from exc
    if not is_zipfile(path):
        raise ArchiveUnavailable("Cricsheet returned a response that is not a ZIP archive")
    with ZipFile(path) as archive:
        matches = [entry for entry in archive.infolist() if re.fullmatch(r"[0-9]+\.json", Path(entry.filename).name)]
        if not matches or len(matches) > (6000 if backfill else MAX_MATCHES):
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
    job_name=job_tracking.JOB_NAME, auto_cursor=False, refresh_daily=False, **options,
):
    with closing(psycopg2.connect(database_url, connect_timeout=8)) as connection:
        with connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL search_path TO crease_ingest, public")
            cursor.execute("SET LOCAL statement_timeout TO '12s'")
            cursor.execute("SELECT pg_try_advisory_xact_lock(365339301235)")
            if not cursor.fetchone()[0]:
                if apply and run_id:
                    job_tracking.finished(PostgresStatements(cursor), run_id, {"busy": 1}, job_name=job_name)
                return {"busy": 1}
            db = PostgresStatements(cursor)
            if auto_cursor:
                options["start_after"] = job_tracking.state(db, job_name)[0]
            if refresh_daily:
                last_refresh = db.execute(
                    'SELECT analytics_date FROM scorecard_job_state WHERE job_name = ?', (job_name,),
                ).fetchone()
                if not last_refresh or str(last_refresh[0]) != job_tracking.utcnow().date().isoformat():
                    options['refresh_scopes'] = tuple(
                        (match_format, None, None) for match_format in ('T20I', 'ODI', 'Test', 'T20')
                    )
            counts = import_sources(db, sources, **options)
            if apply and run_id:
                job_tracking.finished(db, run_id, counts, job_name=job_name, auto_cursor=auto_cursor)
            if not apply:
                connection.rollback()
    return dict(counts)


def _tracking_transaction(database_url, action):
    with closing(psycopg2.connect(database_url, connect_timeout=8)) as connection:
        with connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL search_path TO crease_ingest, public")
            cursor.execute("SET LOCAL statement_timeout TO '8s'")
            return action(PostgresStatements(cursor))


def run_scheduled_import(database_url, *, apply=False, backfill=False, start_after=None):
    job_name = f'{job_tracking.JOB_NAME}-backfill' if backfill else job_tracking.JOB_NAME
    run_id = None
    if apply:
        def begin(db):
            if not backfill and not job_tracking.retry_due(job_tracking.state(db, job_name)[2]):
                return None
            return job_tracking.started(db, 'backfill' if backfill else 'scheduled', job_name=job_name)
        run_id = _tracking_transaction(database_url, begin)
        if run_id is None:
            return {'retry_deferred': 1}
    try:
        with TemporaryDirectory(prefix="crease-scorecards-") as directory:
            archive = Path(directory) / "cricsheet.zip"
            download_archive(archive, backfill=backfill)
            options = {
                "eligible_only": True, "limit": 20, "max_seconds": 55,
                "track_reviews": True, "refresh_analytics": True,
            }
            if backfill:
                options.update(since="2026-08-23", start_after=start_after)
            return import_postgres(
                database_url, [archive], apply=apply, run_id=run_id,
                job_name=job_name, auto_cursor=apply and not backfill,
                refresh_daily=not backfill, **options,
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
