"""Concurrent cold requests share work without leaking or retaining stale data."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from backend.services import player_statistics as statistics


@pytest.fixture(autouse=True)
def cache():
    statistics.clear_population_cache()
    yield
    statistics.clear_population_cache()


def test_concurrent_profiles_share_one_build_and_return_independent_explanations(monkeypatch):
    started, release = Event(), Event()
    counter = 0
    guard = Lock()
    engine = object()
    db = SimpleNamespace(get_bind=lambda: engine)

    def build(*_args):
        nonlocal counter
        with guard:
            counter += 1
        started.set()
        assert release.wait(3)
        return [{"id": "p", "team_name": "India", "runs": 100,
                 "impact_details": {"formats": [{"score": 60}]}}]

    monkeypatch.setattr(statistics, "_build_population", build)
    with ThreadPoolExecutor(6) as workers:
        pending = [workers.submit(statistics.player_population, db, "ODI") for _ in range(6)]
        assert started.wait(2)
        release.set()
        results = [job.result(timeout=3) for job in pending]
    assert counter == 1
    results[0][0]["impact_details"]["formats"][0]["score"] = -1
    assert all(result[0]["impact_details"]["formats"][0]["score"] == 60 for result in results[1:])
    assert statistics.player_population(db, "ODI")[0]["impact_details"]["formats"][0]["score"] == 60


def test_invalidation_during_a_build_does_not_repopulate_an_old_snapshot(monkeypatch):
    started, release = Event(), Event()
    calls = []
    db = SimpleNamespace(get_bind=lambda: "invalidation-engine")

    def build(*_args):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            assert release.wait(3)
        return [{"id": "p", "runs": len(calls)}]

    monkeypatch.setattr(statistics, "_build_population", build)
    with ThreadPoolExecutor(1) as workers:
        old = workers.submit(statistics.player_population, db, "Test")
        assert started.wait(2)
        statistics.clear_population_cache()
        release.set()
        assert old.result(timeout=3)[0]["runs"] == 1
    assert statistics.player_population(db, "Test")[0]["runs"] == 2
    assert statistics.player_population(db, "Test")[0]["runs"] == 2
    assert len(calls) == 2


def test_uncached_reads_stay_uncached_and_different_scopes_build_separately(monkeypatch):
    calls = []
    db = SimpleNamespace(get_bind=lambda: "scope-engine")
    def build(_db, scope, recent, _today):
        calls.append((scope, recent))
        return [{"id": "p", "runs": len(calls)}]
    monkeypatch.setattr(statistics, "_build_population", build)
    statistics.player_population(db, "ODI", use_cache=False)
    statistics.player_population(db, "ODI", use_cache=False)
    statistics.player_population(db, "ODI")
    statistics.player_population(db, "ODI")
    statistics.player_population(db, "ODI", recent_only=True)
    statistics.player_population(db, "T20")
    assert calls == [("ODI", False)] * 3 + [("ODI", True), ("T20", False)]


def test_new_catalog_revision_cannot_reuse_a_warm_older_cohort(monkeypatch):
    from backend.services.catalog_revision import REQUEST_CATALOG_REVISION
    calls = []
    db = SimpleNamespace(get_bind=lambda: "revision-engine")
    def build(*_args):
        calls.append(1)
        return [{"id": "p", "runs": 100 * len(calls)}]
    monkeypatch.setattr(statistics, "_build_population", build)
    token = REQUEST_CATALOG_REVISION.set("2026-12-22T12:00:00+00:00")
    try:
        assert statistics.player_population(db, "ODI")[0]["runs"] == 100
        assert statistics.player_population(db, "ODI")[0]["runs"] == 100
        REQUEST_CATALOG_REVISION.set("2026-12-23T12:00:00+00:00")
        assert statistics.player_population(db, "ODI")[0]["runs"] == 200
        assert statistics.player_population(db, "ODI")[0]["runs"] == 200
    finally:
        REQUEST_CATALOG_REVISION.reset(token)
    assert len(calls) == 2
