"""Download a Cricsheet archive and import it into Postgres."""

from pathlib import Path
from contextlib import closing
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

import httpx
import psycopg2

from data_pipeline.ingestion.completed_scorecards import import_sources


SOURCE_URL = "https://cricsheet.org/downloads/recently_added_30_male_json.zip"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_MATCH_BYTES = 4 * 1024 * 1024
MAX_MATCHES = 600


class ArchiveUnavailable(RuntimeError):
    """The source did not provide a usable archive."""


def download_archive(path):
    try:
        with httpx.stream("GET", SOURCE_URL, timeout=15) as response:
            response.raise_for_status()
            size = 0
            with path.open("wb") as output:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_ARCHIVE_BYTES:
                        raise ArchiveUnavailable("Cricsheet archive exceeds the download limit")
                    output.write(chunk)
    except httpx.HTTPError as exc:
        raise ArchiveUnavailable("Cricsheet download failed") from exc
    if not is_zipfile(path):
        raise ArchiveUnavailable("Cricsheet returned a response that is not a ZIP archive")
    with ZipFile(path) as archive:
        matches = [entry for entry in archive.infolist() if re.fullmatch(r"[0-9]+\.json", Path(entry.filename).name)]
        if not matches or len(matches) > MAX_MATCHES:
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


def import_postgres(database_url, sources, *, apply=False):
    with closing(psycopg2.connect(database_url, connect_timeout=8)) as connection:
        with connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL search_path TO crease_ingest, public")
            cursor.execute("SET LOCAL statement_timeout TO '12s'")
            cursor.execute("SELECT pg_try_advisory_xact_lock(365339301235)")
            if not cursor.fetchone()[0]:
                return {"busy": 1}
            counts = import_sources(PostgresStatements(cursor), sources)
            if not apply:
                connection.rollback()
    return dict(counts)


def run_scheduled_import(database_url, *, apply=False):
    with TemporaryDirectory(prefix="crease-scorecards-") as directory:
        archive = Path(directory) / "cricsheet.zip"
        download_archive(archive)
        return import_postgres(database_url, [archive], apply=apply)
