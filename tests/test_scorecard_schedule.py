from io import BytesIO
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
