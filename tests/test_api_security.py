"""Offline API regressions for provider budgets and operator diagnostics."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.main import add_edge_cache_headers
from backend.providers.base import LiveMatch
from backend.routes import analytics, live, rankings, scorecard_job
from backend.services.live import LiveService
from backend.utils.database import get_db


@pytest.fixture
def api():
    app = FastAPI()
    app.middleware("http")(add_edge_cache_headers)
    app.include_router(analytics.router, prefix="/api/analytics")
    app.include_router(live.router, prefix="/api/live")
    app.include_router(rankings.router, prefix="/api/rankings")
    app.include_router(scorecard_job.router, prefix="/api/internal")
    app.dependency_overrides[get_db] = lambda: object()
    return app, TestClient(app)


def _assert_private(response):
    assert "no-store" in response.headers["cache-control"]
    assert "public" not in response.headers["cache-control"]
    for name in ("cdn-cache-control", "vercel-cdn-cache-control"):
        assert "public" not in response.headers.get(name, "")


@pytest.mark.parametrize('stale',[False,True])
def test_live_provider_errors_never_disclose_diagnostic_or_credential_text(stale,caplog):
    marker='test-private-provider-credential-and-internal-host'
    def unavailable(): raise RuntimeError(marker)
    service=LiveService(provider=SimpleNamespace(get_live_matches=unavailable))
    if stale:
        service.cache.set('live_matches',{'matches':[],'data':[],'total':0,'source':None})
    result=service.get_live_matches(force_refresh=True)
    assert marker not in str(result)
    assert marker not in caplog.text
    if not stale: assert result['error']=='Live score provider temporarily unavailable'


@pytest.mark.parametrize("secret,authorization", [
    (None, None), (None, "Bearer test-operator-token"),
    ("test-operator-token", None), ("test-operator-token", "Bearer wrong-token"),
])
def test_profiling_rejects_unauthenticated_requests_before_database(api, monkeypatch, secret, authorization):
    app, client = api
    if secret is None:
        monkeypatch.delenv("SCORECARD_JOB_SECRET", raising=False)
    else:
        monkeypatch.setenv("SCORECARD_JOB_SECRET", secret)

    def forbidden():
        pytest.fail("unauthorized profiling must not open a database session")

    app.dependency_overrides[get_db] = forbidden
    monkeypatch.setattr(analytics.analytics, "profile_query", forbidden)
    headers = {"Authorization": authorization} if authorization else {}
    response = client.get("/api/analytics/profile/player_career", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}
    _assert_private(response)


def test_authenticated_profiling_validates_identifiers_and_never_uses_shared_cache(api, monkeypatch):
    app, client = api
    monkeypatch.setenv("SCORECARD_JOB_SECRET", "test-operator-token")
    headers = {"Authorization": "Bearer test-operator-token"}
    connection = SimpleNamespace(close=lambda: closed.append(True))
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(
        get_bind=lambda: SimpleNamespace(connect=lambda: connection)
    )
    calls, closed = [], []

    def profile(conn, query, *args):
        calls.append((conn, query, args))
        return {"duration_ms": 1.5, "result": []}

    monkeypatch.setattr(analytics.analytics, "profile_query", profile)
    identifier = "00000000-0000-0000-0000-000000000001"
    response = client.get(
        "/api/analytics/profile/player_career", params={"player_id": identifier}, headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == {"duration_ms": 1.5, "result": []}
    assert calls == [(connection, analytics.analytics.player_career, (identifier,))]
    assert closed == [True]
    _assert_private(response)

    for path, params in [
        ("player_career", {}),
        ("player_career", {"player_id": "invalid"}),
        ("player_by_year", {"player_id": identifier, "format": "invalid"}),
        ("team_by_year", {"player_id": identifier}),
        ("nonexistent", {}),
    ]:
        response = client.get(f"/api/analytics/profile/{path}", params=params, headers=headers)
        assert response.status_code == 400
        _assert_private(response)
    assert len(calls) == 1
    assert len(closed) == 1
    assert not any("/profile/" in path for path in app.openapi()["paths"])


def test_icc_public_refresh_cannot_force_provider_fetch(api, monkeypatch):
    _, client = api
    calls = []

    def player(**kwargs):
        calls.append(("player", kwargs))
        return {"rankings": []}

    def team(**kwargs):
        calls.append(("team", kwargs))
        return {"rankings": []}

    monkeypatch.setattr(rankings, "_rankings_service", SimpleNamespace(
        get_player_rankings=player, get_team_rankings=team, is_available=lambda: True,
    ))
    for path, category in [
        ("/api/rankings/icc", "batting"),
        ("/api/rankings/icc", "allrounder"),
        ("/api/rankings/icc", "teams"),
        ("/api/rankings/", "bowling"),
    ]:
        response = client.get(path, params={
            "format": "Test", "category": category, "source": "icc", "refresh": "true",
        })
        assert response.status_code == 200
    assert calls == [
        ("player", {"format": "Test", "category": "batting", "force_refresh": False}),
        ("player", {"format": "Test", "category": "allrounders", "force_refresh": False}),
        ("team", {"format": "Test", "force_refresh": False}),
        ("player", {"format": "Test", "category": "bowling", "force_refresh": False}),
    ]


@pytest.mark.parametrize("path,params", [
    ("/api/rankings/icc", {"format": "T20"}),
    ("/api/rankings/icc", {"format": "unexpected"}),
    ("/api/rankings/icc", {"category": "../../unexpected"}),
    ("/api/rankings/", {"source": "unexpected"}),
    ("/api/rankings/", {"source": "icc", "format": "Test", "category": "unexpected"}),
    ("/api/rankings/", {"source": "platform", "category": "unexpected"}),
])
def test_rankings_reject_unsupported_source_format_and_category_before_work(api, monkeypatch, path, params):
    _, client = api

    def forbidden(*args, **kwargs):
        pytest.fail("invalid public rankings parameters must not trigger provider or population work")

    monkeypatch.setattr(rankings, "_rankings_service", SimpleNamespace(
        get_player_rankings=forbidden, get_team_rankings=forbidden,
    ))
    monkeypatch.setattr(rankings, "player_population", forbidden)
    assert client.get(path, params=params).status_code == 400


class _CountingLiveProvider:
    def __init__(self):
        self.list_calls = 0
        self.detail_calls = 0

    def is_available(self):
        return True

    def get_live_matches(self):
        self.list_calls += 1
        return [LiveMatch(
            match_id="known-001", external_id="known-001", team_a="India", team_b="Australia",
            score_team_a="120/2 (15 overs)", status="live", source="offline-test",
            fetched_at=datetime(2026, 12, 30, tzinfo=timezone.utc),
        )]

    def get_match_detail(self, match_id):
        self.detail_calls += 1
        pytest.fail("public requests must not make per-match provider calls")


def test_live_detail_and_legacy_routes_share_summary_cache_and_ignore_refresh(api, monkeypatch):
    _, client = api
    provider = _CountingLiveProvider()
    service = LiveService(provider, db_engine=None)
    monkeypatch.setattr(live, "_live_service", service)
    monkeypatch.setattr(live, "engine", SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))

    response = client.get("/api/live/")
    assert response.status_code == 200
    for path in ("/api/live/known-001", "/api/live/known-001/state"):
        response = client.get(path, params={"refresh": "true"})
        assert response.status_code == 200
        data = response.json()
        assert data["team_a"] == "India"
        assert data["score_team_a"] == "120/2 (15 overs)"
        assert data["cached"] is True
        assert data["last_updated"] == "2026-12-30T00:00:00+00:00"
        assert all(value is None for value in data["innings"].values())
        assert all(value is None for value in data["players"].values())
    for identifier in ("unknown-1", "unknown-2"):
        assert client.get(f"/api/live/{identifier}?refresh=true").status_code == 404
    assert provider.list_calls == 1
    assert provider.detail_calls == 0
    assert list(service.cache._cache) == ["live_matches"]


@pytest.mark.parametrize("identifier", ["x" * 65, "bad%20id", "bad%3Fid", "bad%3Aid"])
@pytest.mark.parametrize("suffix", ["", "/state"])
def test_live_identifiers_are_bounded_before_snapshot_work(api, monkeypatch, identifier, suffix):
    _, client = api

    def forbidden(*args, **kwargs):
        pytest.fail("invalid live IDs must be rejected before reading the shared snapshot")

    monkeypatch.setattr(live, "shared_live_matches", forbidden)
    assert client.get(f"/api/live/{identifier}{suffix}").status_code == 422


def test_live_detail_obeys_exhausted_shared_daily_budget(api, monkeypatch):
    _, client = api
    now = datetime.now(timezone.utc)
    provider = _CountingLiveProvider()
    service = LiveService(provider, db_engine=None)
    payload = {
        "matches": [{"match_id": "known-001", "team_a": "India", "score_team_a": "120/2"}],
        "source": "offline-test", "cached": False, "stale": False,
    }

    class ExhaustedSnapshot:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, statement, *args):
            sql = str(statement)
            assert sql.startswith("INSERT INTO crease_ingest.live_snapshot") or sql.startswith("SELECT payload,")
            return self

        def mappings(self):
            return self

        def one(self):
            return {
                "payload": payload, "fetched_at": now - timedelta(hours=1),
                "attempted_at": now - timedelta(hours=1), "budget_date": now.date(), "calls": 80,
            }

    monkeypatch.setenv("CRICKETDATA_DAILY_BUDGET", "80")
    monkeypatch.setattr(live, "_live_service", service)
    monkeypatch.setattr(live, "engine", SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"), begin=ExhaustedSnapshot,
    ))
    for path in ("/api/live/known-001", "/api/live/known-001/state", "/api/live/unknown-1"):
        response = client.get(path, params={"refresh": "true"})
        assert response.status_code == (404 if "unknown" in path else 200)
        if response.status_code == 200:
            assert response.json()["cached"] is True
            assert response.json()["stale"] is True
    assert provider.list_calls == provider.detail_calls == 0
    assert not service.cache._cache


def test_scorecard_cursor_is_bounded_and_only_authenticated_job_runs(api, monkeypatch):
    _, client = api
    monkeypatch.setenv("SCORECARD_JOB_SECRET", "test-operator-token")
    monkeypatch.setenv("DATABASE_URL", "offline-test-database")
    calls = []
    monkeypatch.setattr(scorecard_job, "run_scheduled_import", lambda *args, **kwargs: calls.append((args, kwargs)) or {})
    assert client.post("/api/internal/completed-scorecards").status_code == 401
    headers = {"Authorization": "Bearer test-operator-token"}
    for cursor in ("../path", "2026:123' OR 1=1", "1" * 33):
        response = client.post("/api/internal/completed-scorecards", params={"start_after": cursor}, headers=headers)
        assert response.status_code == 422
    assert not calls
    response = client.post("/api/internal/completed-scorecards", params={
        "dry_run": "true", "backfill": "true", "start_after": "2026:1234567",
    }, headers=headers)
    assert response.status_code == 200
    assert calls == [(("offline-test-database",), {"apply": False, "backfill": True, "start_after": "2026:1234567"})]
