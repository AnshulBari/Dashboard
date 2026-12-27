"""Bounded, resumable refresh of already verified career-source identities."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from backend.providers.career_merge import merge_icc_fallback
from backend.providers.career_stats import CareerStatsProvider
from backend.providers.icc_careers import ICCCareerStatsProvider
from backend.services.player_statistics import clear_population_cache
from backend.services.career_metadata import save_profile_metadata
from backend.services.career_records import metadata_available
from backend.services.player_identity import identity_ctes
from backend.services.match_classification import official_match_clause
from data_pipeline.ingestion.career_summaries import identity_matches, save_snapshots, save_sync_identity, snapshot_rows


def _enqueue_completed_players(db, now: datetime) -> None:
    """Only inspect recent scorecards, including players who did not bat.

    The match-date and scorecard match-ID indexes bound this scan rather than
    running a career-long correlated lookup for every verified player. Failed
    checks retain their backoff; completed matches cannot shorten it.
    """
    db.execute(text(f"""WITH {identity_ctes(db)}, recent_completed AS (
        SELECT id, match_date FROM matches m
        WHERE match_date >= :recent_since AND match_date <= :today
          AND COALESCE(is_live, false) = false
          AND result_type IN ('win', 'tie', 'draw', 'no_result', 'abandoned')
          {official_match_clause(db, 'm')}
    ), appearances AS (
        SELECT b.player_id, m.match_date FROM recent_completed m
        JOIN match_batting_summary b ON b.match_id = m.id
        UNION ALL
        SELECT b.player_id, m.match_date FROM recent_completed m
        JOIN match_bowling_summary b ON b.match_id = m.id
    ), latest AS (
        SELECT im.canonical_player_id AS player_id, MAX(a.match_date) AS match_date
        FROM appearances a JOIN player_identity_map im ON im.player_id=a.player_id
        GROUP BY im.canonical_player_id
    )
    UPDATE career_sync_players SET next_check_at = :now
    WHERE attempts = 0 AND next_check_at > :now
      AND (last_checked_at IS NULL OR last_checked_at < :hour_ago)
      AND EXISTS (SELECT 1 FROM latest
          WHERE latest.player_id = career_sync_players.player_id
            AND (career_sync_players.last_match_date IS NULL
                 OR latest.match_date > career_sync_players.last_match_date))"""),
        {"now": now.isoformat(), "hour_ago": (now - timedelta(hours=1)).isoformat(),
         "today": now.date().isoformat(), "recent_since": (now.date() - timedelta(days=3)).isoformat()})


def _claim(db, limit: int, now: datetime, apply: bool) -> list[dict]:
    lock = " FOR UPDATE SKIP LOCKED" if db.get_bind().dialect.name == "postgresql" and apply else ""
    held = " AND player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if metadata_available(db, "review") else ""
    held += " AND player_id NOT IN (SELECT alias_player_id FROM reviewed_player_links)"
    rows = [dict(row) for row in db.execute(text(f"""WITH {identity_ctes(db)} SELECT * FROM career_sync_players
        WHERE next_check_at <= :now""" + held + " ORDER BY next_check_at, player_id LIMIT :limit" + lock),
        {"now": now.isoformat(), "limit": limit}).mappings()]
    if apply:
        for row in rows:
            db.execute(text("""UPDATE career_sync_players SET next_check_at=:next, last_checked_at=:now
                WHERE player_id=:id"""), {"next": (now + timedelta(minutes=10)).isoformat(),
                                         "now": now.isoformat(), "id": row["player_id"]})
        db.commit()
    return rows


def run_career_sync(database_url: str, *, apply=True, limit=20, max_seconds=110, provider=None, icc_provider=None) -> dict:
    if not 1 <= limit <= 50:
        raise ValueError("Career refresh batch must be between 1 and 50 players")
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    engine = create_engine(database_url, poolclass=NullPool, pool_pre_ping=True)
    counts = {"checked": 0, "updated_players": 0, "records_written": 0, "failed": 0,
              "deferred": 0, "source_paused": False}
    now = datetime.now(timezone.utc)
    try:
        with Session(engine) as db:
            # Completed catalog imports can bring a player back before their
            # routine daily/monthly refresh. Recheck at most once per hour.
            if apply:
                _enqueue_completed_players(db, now)
                db.commit()
            rows = _claim(db, limit, now, apply)
            if not rows:
                return counts
            started = time.monotonic()
            gate = threading.Lock()
            source_paused = threading.Event()
            next_request = [0.0]
            with httpx.Client(timeout=25, follow_redirects=True) as client:
                source = provider or CareerStatsProvider(client)
                icc_source = icc_provider or ICCCareerStatsProvider(client)

                class Deferred(Exception):
                    pass

                def request(operation):
                    if source_paused.is_set() or time.monotonic() - started >= max_seconds:
                        raise Deferred()
                    with gate:
                        current = time.monotonic()
                        delay = max(0.0, next_request[0] - current)
                        # The shared gate covers primary and secondary fetches.
                        # Wake immediately on denial instead of dispatching the
                        # rest of the batch or treating it as an empty career.
                        if source_paused.wait(delay) or time.monotonic() - started >= max_seconds:
                            raise Deferred()
                        next_request[0] = time.monotonic() + .5
                    try:
                        return operation()
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code in (403, 429):
                            source_paused.set()
                        raise

                def fetch(row):
                    evidence = row["identity_evidence"]
                    evidence = json.loads(evidence) if isinstance(evidence, str) else evidence
                    if not isinstance(evidence, dict):
                        raise ValueError("Career identity evidence is unavailable; held for review")
                    try:
                        if evidence.get("source_provider") == "ICC":
                            result = request(lambda: source.fetch(row["source_player_id"], row["source_name"]) if provider is not None and icc_provider is None
                                             else icc_source.fetch(row["source_player_id"]))
                        else:
                            fallback_id = evidence.get("fallback_icc_id")
                            try:
                                result = request(lambda: source.fetch(row["source_player_id"], row["source_name"]))
                            except ValueError:
                                if not fallback_id:
                                    raise
                                result = None
                            if fallback_id:
                                official = request(lambda: icc_source.fetch(str(fallback_id)))
                                retained = evidence.get("fallback_icc_identity") or {}
                                reviewed_identity = {
                                    **retained, "name": row["source_name"],
                                    "country": evidence.get("country") or retained.get("country"),
                                }
                                result = merge_icc_fallback(
                                    result, official, expected_icc_id=str(fallback_id), expected_icc_identity=retained,
                                    primary_source_id=str(row["source_player_id"]), primary_source_url=row["source_url"],
                                    primary_identity=reviewed_identity)
                    except Deferred:
                        return None
                    if not identity_matches(evidence, result):
                        raise ValueError("Published identity changed; held for review")
                    return result, evidence

                with ThreadPoolExecutor(max_workers=2) as pool:
                    tasks = {pool.submit(fetch, row): row for row in rows}
                    for task in as_completed(tasks):
                        row = tasks[task]
                        try:
                            fetched = task.result()
                            if fetched is None:
                                counts["deferred"] += 1
                                if apply and source_paused.is_set():
                                    db.execute(text("""UPDATE career_sync_players SET next_check_at=:next
                                        WHERE player_id=:id"""),
                                        {"next": (now + timedelta(hours=1)).isoformat(), "id": row["player_id"]})
                                continue
                            payload, evidence = fetched
                            records = snapshot_rows(str(row["player_id"]), payload)
                            counts["checked"] += 1
                            if apply:
                                old = dict(db.execute(text("SELECT format, fingerprint FROM player_career_records WHERE player_id=:id"),
                                                      {"id": row["player_id"]}).all())
                                counts["records_written"] += save_snapshots(db, records)
                                save_profile_metadata(db, str(row["player_id"]), payload)
                                counts["updated_players"] += any(old.get(r["format"]) != r["fingerprint"] for r in records)
                                save_sync_identity(db, str(row["player_id"]), payload, evidence)
                        except (httpx.HTTPError, ValueError) as exc:
                            counts["failed"] += 1
                            if apply:
                                attempt = row["attempts"] + 1
                                retry = datetime.now(timezone.utc) + timedelta(hours=min(24, 2 ** min(attempt, 4)))
                                db.execute(text("""UPDATE career_sync_players SET last_error=:error, attempts=:attempt,
                                    next_check_at=:next WHERE player_id=:id"""),
                                    {"error": str(exc)[:500], "attempt": attempt, "next": retry.isoformat(), "id": row["player_id"]})
            counts["source_paused"] = source_paused.is_set()
            if apply:
                db.commit()
                if counts["updated_players"]:
                    clear_population_cache()
            else:
                db.rollback()
            return counts
    finally:
        engine.dispose()
