"""Share live snapshots and the provider request budget across instances."""

from datetime import datetime, timezone
import json
import os

from sqlalchemy import text


def shared_live_matches(service, engine):
    if not service.is_available():
        return {
            "matches": [], "data": [], "total": 0, "source": None,
            "fetched_at": None, "cached": False, "stale": False,
            "provider_available": False,
        }
    if engine.dialect.name != "postgresql":
        result = service.get_live_matches()
        return {**result, "provider_available": True}

    # The default budget fits the free plan. Higher limits are explicit.
    budget = max(1, int(os.getenv("CRICKETDATA_DAILY_BUDGET", "80")))
    minimum_interval = max(60, (86400 + budget - 1) // budget)
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO crease_ingest.live_snapshot (id) VALUES (1) ON CONFLICT DO NOTHING"
        ))
        row = conn.execute(text(
            "SELECT payload, fetched_at, attempted_at, budget_date, calls "
            "FROM crease_ingest.live_snapshot WHERE id = 1"
        )).mappings().one()
        payload = row["payload"]
        if row["attempted_at"] and (now - row["attempted_at"]).total_seconds() < minimum_interval:
            return _response(payload, row["fetched_at"], now, minimum_interval, True)
        if row["budget_date"] == now.date() and row["calls"] >= budget:
            return _response(payload, row["fetched_at"], now, minimum_interval, True)
        if not conn.execute(text("SELECT pg_try_advisory_xact_lock(365339301236)")).scalar():
            return _response(payload, row["fetched_at"], now, minimum_interval, True)
        # Recheck after obtaining the lock, since another instance may have refreshed.
        row = conn.execute(text(
            "SELECT payload, fetched_at, attempted_at, budget_date, calls "
            "FROM crease_ingest.live_snapshot WHERE id = 1 FOR UPDATE"
        )).mappings().one()
        if row["attempted_at"] and (now - row["attempted_at"]).total_seconds() < minimum_interval:
            return _response(row["payload"], row["fetched_at"], now, minimum_interval, True)
        calls = row["calls"] if row["budget_date"] == now.date() else 0
        if calls >= budget:
            return _response(row["payload"], row["fetched_at"], now, minimum_interval, True)
        conn.execute(text(
            "UPDATE crease_ingest.live_snapshot SET attempted_at = :now, "
            "budget_date = :day, calls = :calls WHERE id = 1"
        ), {"now": now, "day": now.date(), "calls": calls + 1})
        result = service.get_live_matches(force_refresh=True)
        if result.get("error") or result.get("stale"):
            return {
                **_response(row["payload"], row["fetched_at"], now, minimum_interval, True),
                "stale": True, "provider_available": row["payload"] is not None,
            }
        conn.execute(text(
            "UPDATE crease_ingest.live_snapshot SET payload = CAST(:payload AS jsonb), "
            "fetched_at = :now WHERE id = 1"
        ), {"payload": json.dumps(result), "now": now})
        return _response(result, now, now, minimum_interval, False)


def _response(payload, fetched_at, now, interval, cached):
    result = payload or {"matches": [], "data": [], "total": 0}
    return {
        **result, "cached": cached, "provider_available": True,
        "stale": fetched_at is None or (now - fetched_at).total_seconds() > interval * 2,
        "fetched_at": fetched_at.isoformat() if fetched_at else None,
        "refresh_after_seconds": interval,
    }
