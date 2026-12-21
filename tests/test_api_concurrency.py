"""Blocking historical reads must not stall unrelated ASGI requests."""

import asyncio
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from backend.routes import players
from backend.utils.database import get_db


def test_historical_query_runs_without_blocking_the_event_loop(monkeypatch):
    started, release = Event(), Event()

    def population(*_args, **_kwargs):
        started.set()
        assert release.wait(3), "historical query blocked the event loop"
        return []

    monkeypatch.setattr(players, "player_population", population)
    app = FastAPI()
    app.include_router(players.router, prefix="/api/players")
    app.dependency_overrides[get_db] = lambda: object()

    @app.get("/probe")
    async def probe():
        return {"ready": True}

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            slow = asyncio.create_task(client.get("/api/players/?format=ODI"))
            try:
                assert await asyncio.to_thread(started.wait, 2)
                assert not slow.done()
                quick = await asyncio.wait_for(client.get("/probe"), 1)
                assert quick.json() == {"ready": True}
                assert not slow.done()
            finally:
                release.set()
                result = await slow
            assert result.status_code == 200
            assert result.json()["players"] == []

    asyncio.run(exercise())


@pytest.mark.parametrize("serverless,expected", [(True, 8), (False, 40)])
def test_serverless_worker_pool_is_bounded_without_restricting_local_development(monkeypatch, serverless, expected):
    from anyio.to_thread import current_default_thread_limiter
    from backend import main

    if serverless:
        monkeypatch.setenv("VERCEL", "1")
    else:
        monkeypatch.delenv("VERCEL", raising=False)
    # Check real startup configuration without opening a database.
    monkeypatch.setattr(main, "engine", SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    monkeypatch.setattr(main, "close_db", lambda: None)

    async def exercise():
        limiter = current_default_thread_limiter()
        original = limiter.total_tokens
        limiter.total_tokens = 40
        try:
            async with main.lifespan(main.app):
                assert limiter.total_tokens == expected
        finally:
            limiter.total_tokens = original

    asyncio.run(exercise())
