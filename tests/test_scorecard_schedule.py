from io import BytesIO
from datetime import date, datetime, timezone
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.routes import scorecard_job
from data_pipeline.ingestion import scheduled_scorecards
from data_pipeline.ingestion.completed_scorecards import import_sources


def test_schedule_checks_auth_and_keeps_preview_read_only(monkeypatch):
    app = FastAPI()
    app.include_router(scorecard_job.router)
    client = TestClient(app)
    monkeypatch.setenv("SCORECARD_JOB_SECRET", "expected")
    monkeypatch.setenv("DATABASE_URL", "unused")
    calls = []

    def import_archive(url, *, apply):
        calls.append(apply)
        return {"unchanged": 1}

    monkeypatch.setattr(scorecard_job, "run_scheduled_import", import_archive)
    path = "/completed-scorecards"
    assert client.post(path).status_code == 401
    assert client.post(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    headers = {"Authorization": "Bearer expected"}
    assert client.post(f"{path}?dry_run=true", headers=headers).json()["mode"] == "preview"
    assert client.post(path, headers=headers).json()["mode"] == "apply"
    assert calls == [False, True]


@pytest.mark.parametrize("valid", [False, True])
def test_download_rejects_a_challenge_page(tmp_path, monkeypatch, valid):
    archive = BytesIO()
    with ZipFile(archive, "w") as output:
        output.writestr("123.json", "{}")
    body = archive.getvalue() if valid else b"<html>One moment, please...</html>"

    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body))) as client:
        monkeypatch.setattr(scheduled_scorecards.httpx, "stream", client.stream)
        path = tmp_path / "matches.zip"
        if valid:
            scheduled_scorecards.download_archive(path)
            assert path.read_bytes() == body
        else:
            with pytest.raises(scheduled_scorecards.ArchiveUnavailable, match="not a ZIP"):
                scheduled_scorecards.download_archive(path)


def test_backfill_cursor_continues_after_filtered_batches(tmp_path, monkeypatch):
    archive = tmp_path / "matches.zip"
    with ZipFile(archive, "w") as output:
        for number in range(100, 104):
            output.writestr(f"{number}.json", (
                '{"info":{"dates":["2026-09-01"],"teams":["India","England"],'
                '"gender":"male","team_type":"international","match_type":"ODI"}}'
            ))
    class Database:
        def execute(self, *_args):
            pass
    monkeypatch.setattr(
        "data_pipeline.ingestion.completed_scorecards.import_match",
        lambda *args: "added",
    )
    result = import_sources(Database(), [archive], since="2026-08-23", limit=2)
    assert result == {"added": 2, "next_after": "101"}
    assert import_sources(
        Database(), [archive], since="2026-08-23", start_after=result["next_after"], limit=2,
    ) == {"added": 2}


def test_provider_failure_does_not_become_an_empty_success(monkeypatch):
    from backend.providers.cricketdata import CricketDataProvider
    provider = CricketDataProvider(api_key="test")
    monkeypatch.setattr(provider, "_make_request", lambda *_args: None)
    with pytest.raises(RuntimeError, match="failed"):
        provider.get_live_matches()


@pytest.mark.parametrize("today,expected", [
    (date(2026, 12, 27), date(2025, 6, 27)),
    (date(2027, 3, 31), date(2025, 9, 30)),
    (date(2026, 1, 1), date(2024, 7, 1)),
])
def test_backfill_window_rolls_across_years_and_short_months(today, expected):
    assert scheduled_scorecards.rolling_window_start(today) == expected


def test_backfill_downloads_the_cursor_year_without_changing_normal_polling(monkeypatch):
    calls = []
    monkeypatch.setattr(
        scheduled_scorecards.job_tracking, "utcnow",
        lambda: datetime(2026, 12, 27, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(scheduled_scorecards, "download_archive", lambda _path, **options: calls.append(options))

    def preview(_url, _sources, **options):
        calls.append(options)
        return {"unchanged": 1}

    monkeypatch.setattr(scheduled_scorecards, "import_postgres", preview)
    scheduled_scorecards.run_scheduled_import("unused", backfill=True, start_after="2026:123")
    assert calls[0] == {"backfill": True, "year": 2026}
    assert calls[1]["since"] == "2025-06-27"
    assert calls[1]["until"] == "2026-12-27"
    assert calls[1]["start_after"] == "123"
    assert calls[1]["defer_new_analytics"] is True
    calls.clear()
    scheduled_scorecards.run_scheduled_import("unused")
    assert calls[0] == {}
    assert calls[1]["limit"] == 20
    assert calls[1]["max_seconds"] == 55
    assert calls[1]["refresh_daily"] is True
    assert "defer_new_analytics" not in calls[1]


def test_backfill_scan_budget_can_resume_through_only_excluded_matches(tmp_path, monkeypatch):
    archive = tmp_path / "excluded.zip"
    with ZipFile(archive, "w") as output:
        for number in (100, 101):
            output.writestr(f"{number}.json", (
                '{"info":{"dates":["2026-09-01"],"teams":["Scotland","Netherlands"],'
                '"gender":"male","team_type":"international","match_type":"ODI"}}'
            ))
    times = iter([0, 0, 2])
    monkeypatch.setattr("data_pipeline.ingestion.completed_scorecards.time.monotonic", lambda: next(times, 2))
    assert import_sources(None, [archive], eligible_only=True, max_seconds=1) == {"next_after": "100"}


@pytest.mark.parametrize("cursor,expected", [
    (None, (2025, None)), ("2025:0", (2025, None)),
    ("2026:123", (2026, "123")), ("123", (2025, "123")),
    ("2024:123", (2025, None)),
])
def test_annual_cursor_preserves_source_year_and_clamps_expired_years(cursor, expected):
    assert scheduled_scorecards._backfill_position(cursor, date(2025, 6, 27), date(2026, 12, 27)) == expected


def test_import_postgres_advances_year_then_publishes_only_after_final_year(monkeypatch):
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, _params=None):
            statements.append(statement)

        def fetchone(self):
            return (True,)

        def fetchall(self):
            return [("held-fixture",)]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def cursor(self):
            return Cursor()

        def close(self):
            pass

        def rollback(self):
            pass

    statements, finished, published = [], [], []
    monkeypatch.setattr(scheduled_scorecards.psycopg2, "connect", lambda *_args, **_kwargs: Connection())
    monkeypatch.setattr(scheduled_scorecards, "import_sources", lambda *_args, **_kwargs: {"added": 2})
    monkeypatch.setattr(scheduled_scorecards.job_tracking, "state", lambda *_args: ("2025:123", 0, None))
    monkeypatch.setattr(scheduled_scorecards.job_tracking, "finished", lambda _db, _run, counts, **options: finished.append((dict(counts), options)))
    monkeypatch.setattr(scheduled_scorecards, "_finish_backfill_analytics", lambda *_args: published.append(1))
    options = {
        "apply": True, "run_id": "run", "auto_cursor": True,
        "backfill_today": date(2026, 12, 27), "since": "2025-06-27", "until": "2026-12-27",
    }
    result = scheduled_scorecards.import_postgres("unused", [], backfill_year=2025, **options)
    assert result == {"added": 2, "next_after": "2026:0"}
    assert finished[-1][1]["auto_cursor"] is True
    assert not published
    monkeypatch.setattr(scheduled_scorecards.job_tracking, "state", lambda *_args: ("2026:0", 0, None))
    assert scheduled_scorecards.import_postgres("unused", [], backfill_year=2026, **options) == {"added": 2}
    assert published == [1]
    assert "SET LOCAL statement_timeout TO '60s'" in statements

    from data_pipeline.ingestion import source_manifest
    indexed = []
    monkeypatch.setattr(source_manifest, "record_source_manifest", lambda _db, _sources, **options: indexed.append(options))
    scheduled_scorecards.import_postgres(
        "unused", [], source_url="https://cricsheet.org/downloads/2026_male_json.zip",
        source_checked_at="2026-12-27T12:00:00+00:00", track_reviews=True,
    )
    assert indexed[0]["statuses"] == {"held-fixture": "review"}
    assert indexed[0]["checked_at"] == "2026-12-27T12:00:00+00:00"
    assert indexed[0]["preserve_reviews"] is False
    assert "SET LOCAL statement_timeout TO '12s'" in statements


def test_backfill_download_url_uses_selected_archive_year(tmp_path, monkeypatch):
    archive = BytesIO()
    with ZipFile(archive, "w") as output:
        output.writestr("123.json", "{}")
    requested = []

    def respond(request):
        requested.append(str(request.url))
        return httpx.Response(200, content=archive.getvalue())

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(scheduled_scorecards.httpx, "stream", client.stream)
        scheduled_scorecards.download_archive(tmp_path / "year.zip", backfill=True, year=2025)
    assert requested == ["https://cricsheet.org/downloads/2025_male_json.zip"]
