"""Aggregate-only career refresh health; never fetch providers or change data.

An item being due is normal queue work, not evidence that a schedule failed.
Staleness is measured from the last successful source check, with a three-day
grace after the daily/30-day policy. Public output contains no player IDs, source
errors, URLs, identity evidence or credentials. Cache misses run only bounded
aggregate queries over compact career/queue tables, not scorecards or deliveries.
"""
from __future__ import annotations

from copy import deepcopy
from collections import Counter
from datetime import datetime, timedelta, timezone
from threading import Lock, RLock
import time
import math
import re
from weakref import WeakKeyDictionary

from sqlalchemy import text
from sqlalchemy.engine import Engine

CACHE_SECONDS = 60
ACTIVE_LOOKBACK_DAYS = 365
ACTIVE_REFRESH_DAYS = 1
OLDER_REFRESH_DAYS = 30
STALE_GRACE_DAYS = 3

_CACHE = WeakKeyDictionary()
_BUILD_LOCKS = WeakKeyDictionary()
_LOCK = RLock()


def clear_career_health_cache():
    with _LOCK:
        _CACHE.clear()


def _utc(value):
    if value is None:
        return None
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)).isoformat()


def unavailable_career_health(*, now=None, reason="temporarily_unavailable"):
    """Safe integration fallback: never include a caught exception string."""
    now = now or datetime.now(timezone.utc)
    return {"status": "unavailable", "checked_at": _utc(now), "reasons": [reason],
            "queue": None, "freshness": None, "coverage": None}


def _tables(db):
    dialect = db.get_bind().dialect.name if hasattr(db, "get_bind") else db.engine.dialect.name
    if dialect == "postgresql":
        # Fixed names, one metadata round trip, caller's own connection.
        return set(db.execute(text("""SELECT table_name FROM information_schema.tables
            WHERE table_schema=current_schema() AND table_name IN
            ('career_sync_players','player_career_records','players','player_batting_stats','player_bowling_stats','player_identity_reviews','player_identity_links')""")).scalars())
    if dialect == "sqlite":
        return set(db.execute(text("""SELECT name FROM sqlite_master WHERE type='table' AND name IN
            ('career_sync_players','player_career_records','players','player_batting_stats','player_bowling_stats','player_identity_reviews','player_identity_links')""")).scalars())
    return set()


def _snapshot(db, now):
    tables = _tables(db)
    if not {"career_sync_players", "player_career_records"}.issubset(tables):
        result = unavailable_career_health(now=now, reason="career_schema_not_installed")
        result["status"] = "not_configured"
        return result
    dialect = db.get_bind().dialect.name if hasattr(db, "get_bind") else db.engine.dialect.name
    held = "player_identity_reviews" in tables
    queue_hold = " WHERE q.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""
    source_hold = " WHERE player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""
    held_count = "(SELECT COUNT(*) FROM player_identity_reviews)" if held else "0"
    alias_monitored = ("AND NOT EXISTS (SELECT 1 FROM player_identity_links il JOIN career_sync_players q "
                       "ON q.player_id=il.canonical_player_id WHERE il.alias_player_id=s.player_id)"
                       if "player_identity_links" in tables else "")
    instant = (lambda value: f"datetime({value})") if dialect == "sqlite" else (lambda value: value)
    params = {
        "now": now.isoformat(),
        "active_since": (now.date() - timedelta(days=ACTIVE_LOOKBACK_DAYS)).isoformat(),
        "active_stale_before": (now - timedelta(days=ACTIVE_REFRESH_DAYS + STALE_GRACE_DAYS)).isoformat(),
        "older_stale_before": (now - timedelta(days=OLDER_REFRESH_DAYS + STALE_GRACE_DAYS)).isoformat(),
    }
    queue = dict(db.execute(text(f"""SELECT COUNT(*) AS total,
        COALESCE(SUM(CASE WHEN {instant("next_check_at")} <= {instant(":now")} THEN 1 ELSE 0 END),0) AS due,
        COALESCE(SUM(CASE WHEN last_match_date >= :active_since THEN 1 ELSE 0 END),0) AS recent_appearance,
        COALESCE(SUM(CASE WHEN last_match_date IS NULL THEN 1 ELSE 0 END),0) AS missing_last_match_date,
        COALESCE(SUM(CASE WHEN attempts > 0 OR last_error IS NOT NULL THEN 1 ELSE 0 END),0) AS retrying,
        COALESCE(SUM(CASE WHEN last_success_at IS NULL THEN 1 ELSE 0 END),0) AS never_successful,
        COALESCE(SUM(CASE WHEN last_success_at IS NOT NULL AND last_match_date >= :active_since
            AND {instant("last_success_at")} < {instant(":active_stale_before")} THEN 1 ELSE 0 END),0) AS recent_stale,
        COALESCE(SUM(CASE WHEN last_success_at IS NOT NULL AND (last_match_date < :active_since OR last_match_date IS NULL)
            AND {instant("last_success_at")} < {instant(":older_stale_before")} THEN 1 ELSE 0 END),0) AS older_stale,
        COALESCE(SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM player_career_records s WHERE s.player_id=q.player_id)
            THEN 1 ELSE 0 END),0) AS without_source_records,
        MIN({instant("next_check_at")}) AS next_check_at, MAX({instant("last_checked_at")}) AS last_attempt_at,
        MAX({instant("last_success_at")}) AS last_success_at FROM career_sync_players q{queue_hold}"""), params).mappings().one())
    catalog_count = "(SELECT COUNT(*) FROM players)" if "players" in tables else "NULL"
    legacy_count = "NULL"
    if {"player_batting_stats", "player_bowling_stats"}.issubset(tables):
        legacy_count = """(WITH legacy AS (
            SELECT player_id,format FROM player_batting_stats WHERE period='career'
            UNION SELECT player_id,format FROM player_bowling_stats WHERE period='career')
            SELECT COUNT(*) FROM legacy l WHERE NOT EXISTS (
              SELECT 1 FROM player_career_records r WHERE r.player_id=l.player_id AND r.format=l.format)""" + (
                  " AND l.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else "") + ")"
    source = dict(db.execute(text(f"""SELECT COUNT(*) AS format_records, COUNT(DISTINCT player_id) AS owners,
        COALESCE(SUM(CASE WHEN impact_ready=false THEN 1 ELSE 0 END),0) AS not_impact_ready,
        COALESCE(SUM(CASE WHEN format='Test' THEN 1 ELSE 0 END),0) AS test_records,
        COALESCE(SUM(CASE WHEN format='ODI' THEN 1 ELSE 0 END),0) AS odi_records,
        COALESCE(SUM(CASE WHEN format='T20I' THEN 1 ELSE 0 END),0) AS t20i_records,
        COALESCE(SUM(CASE WHEN format='T20' THEN 1 ELSE 0 END),0) AS ipl_records,
        MAX({instant("source_checked_at")}) AS most_recent_source_check_at,
        MAX({instant("data_updated_at")}) AS data_revision,
        (SELECT COUNT(DISTINCT s.player_id) FROM player_career_records s
          WHERE NOT EXISTS (SELECT 1 FROM career_sync_players q WHERE q.player_id=s.player_id)
          {alias_monitored}
          {"AND s.player_id NOT IN (SELECT player_id FROM player_identity_reviews)" if held else ""}) AS unmonitored_owners,
        {catalog_count} AS catalog_entries, {legacy_count} AS legacy_only_format_records,
        {held_count} AS identity_reviews
        FROM player_career_records{source_hold}""")).mappings().one())
    unmonitored = source["unmonitored_owners"] or 0
    catalog_entries = source["catalog_entries"]
    legacy_only = source["legacy_only_format_records"]
    stale = int(queue["recent_stale"]) + int(queue["older_stale"])
    reasons = []
    if queue["retrying"]:
        reasons.append("source_retries_pending")
    if stale:
        reasons.append("source_checks_stale")
    if queue["never_successful"]:
        reasons.append("source_checks_never_succeeded")
    if unmonitored:
        reasons.append("verified_sources_without_refresh_identity")
    if queue["without_source_records"]:
        reasons.append("refresh_identities_without_source_records")
    status = ("attention" if reasons else "queued" if queue["due"] else "healthy") if queue["total"] or source["format_records"] else "empty"
    return {
        "status": status, "checked_at": now.isoformat(), "reasons": reasons,
        "queue": {"total": int(queue["total"]), "due": int(queue["due"]),
                  "retrying": int(queue["retrying"]), "never_successful": int(queue["never_successful"]),
                  "recent_appearance": int(queue["recent_appearance"]),
                  "older_or_unknown_appearance": int(queue["total"] - queue["recent_appearance"]),
                  "missing_last_match_date": int(queue["missing_last_match_date"]),
                  "without_source_records": int(queue["without_source_records"]),
                  "next_check_at": _utc(queue["next_check_at"])},
        "freshness": {"stale_owners": stale, "recent_stale": int(queue["recent_stale"]),
                      "older_or_unknown_stale": int(queue["older_stale"]),
                      "last_success_at": _utc(queue["last_success_at"]),
                      "last_attempt_at": _utc(queue["last_attempt_at"]),
                      "most_recent_source_check_at": _utc(source["most_recent_source_check_at"])},
        "coverage": {"catalog_entries": int(catalog_entries) if catalog_entries is not None else None,
                     "identity_reviews": int(source["identity_reviews"]),
                     "verified_career_owners": int(source["owners"]), "verified_format_records": int(source["format_records"]),
                     "legacy_only_format_records": int(legacy_only) if legacy_only is not None else None,
                     "records_marked_not_impact_ready": int(source["not_impact_ready"]),
                     "verified_owners_without_refresh_identity": int(unmonitored),
                     "formats": {"Test": int(source["test_records"]), "ODI": int(source["odi_records"]),
                                 "T20I": int(source["t20i_records"]), "T20": int(source["ipl_records"])},
                     "data_revision": _utc(source["data_revision"])},
        "policy": {"recent_appearance_lookback_days": ACTIVE_LOOKBACK_DAYS, "recent_refresh_days": ACTIVE_REFRESH_DAYS,
                   "older_or_unknown_refresh_days": OLDER_REFRESH_DAYS, "stale_grace_days": STALE_GRACE_DAYS,
                   "cache_seconds": CACHE_SECONDS, "staleness_basis": "last_success_at, not last_attempt_at",
                   "coverage_unit": "canonical source owners and player-format records; not deduplicated people or all catalog aliases",
                   "last_appearance_does_not_assert_retirement": True},
    }


def career_health_snapshot(db, *, now=None, use_cache=True):
    """Read safe counts for a status endpoint or audit, with a 60-second cache.

    Explicit clocks bypass caching, keeping deterministic audits/tests honest.
    SQL failures propagate to the caller; use unavailable_career_health as the
    public fallback rather than making a failed query look healthy.
    """
    explicit_clock = now is not None
    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    bind = db.get_bind() if hasattr(db, "get_bind") else getattr(db, "engine", None)
    if not use_cache or explicit_clock or not isinstance(bind, Engine):
        return _snapshot(db, now)
    with _LOCK:
        saved = _CACHE.get(bind)
        if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
            return deepcopy(saved[1])
        build_lock = _BUILD_LOCKS.setdefault(bind, Lock())
    with build_lock:
        with _LOCK:
            saved = _CACHE.get(bind)
            if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
                return deepcopy(saved[1])
        snapshot = _snapshot(db, now)
        with _LOCK:
            _CACHE[bind] = (time.monotonic(), snapshot)
        return deepcopy(snapshot)


def compare_rating_observations(previous: list[dict], current: list[dict]) -> dict:
    """Classify changes only when independently captured scoring facts exist.

    Each collector observation supplies subject, scope, model_version, score,
    context='career', facts_verified=True and a SHA-256 facts_fingerprint. A
    global catalog revision alone is not a fingerprint of one player's inputs.
    Public profile score/model fields alone therefore cannot prove drift. No
    subject IDs or raw observations are returned by this aggregate helper.
    """
    def index(rows):
        output = {}
        for row in rows:
            key = (row.get("subject"), row.get("scope"), row.get("context"))
            if not all(isinstance(value, str) and value for value in key) or key in output:
                raise ValueError("Observations require unique subject/scope/context keys")
            output[key] = row
        return output
    before, after = index(previous), index(current)
    counts = Counter()
    for key in before.keys() | after.keys():
        if key not in before:
            counts["new_observation"] += 1; continue
        if key not in after:
            counts["missing_observation"] += 1; continue
        a, b = before[key], after[key]
        model_a, model_b = a.get("model_version"), b.get("model_version")
        if not model_a or not model_b:
            counts["insufficient_evidence"] += 1; continue
        if model_a != model_b:
            counts["methodology_changed"] += 1; continue
        if a.get("eligibility_version") != b.get("eligibility_version"):
            counts["eligibility_policy_changed"] += 1; continue
        if key[2] != "career" or model_b not in {"career-impact-v3", "career-impact-v4"}:
            counts["unsupported_context"] += 1; continue
        if any("score" not in row for row in (a, b)):
            counts["insufficient_evidence"] += 1; continue
        hashes = [row.get("facts_fingerprint") for row in (a, b)]
        if not all(row.get("facts_verified") is True for row in (a, b)) or not all(
                isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) for value in hashes):
            counts["insufficient_evidence"] += 1; continue
        if hashes[0] != hashes[1]:
            counts["source_data_changed"] += 1; continue
        scores = [row.get("score") for row in (a, b)]
        if any(value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                      or not math.isfinite(value) or not 0 <= value <= 100) for value in scores):
            counts["invalid_observation"] += 1; continue
        if all(value is None for value in scores):
            counts["stable_unrated"] += 1
        elif any(value is None for value in scores):
            counts["unexpected_eligibility_drift"] += 1
        elif round(scores[0], 2) != round(scores[1], 2):
            counts["unexpected_score_drift"] += 1
        else:
            counts["stable_score"] += 1
    unexpected = counts["unexpected_score_drift"] + counts["unexpected_eligibility_drift"]
    return {"observations_compared": len(before.keys() & after.keys()), "unexpected_changes": unexpected,
            "counts": dict(sorted(counts.items())), "basis": "Verified identical per-career facts and model version; public score alone is insufficient"}
