"""Rate-limited, resumable acquisition of public career summary facts.

Reads a candidate/reviewed identity plan; a successful fetch is not permission
to import it. backfill_player_careers.py independently verifies every identity
and record before applying the cache. Access denials pause the whole batch.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx

from backend.providers.career_stats import CareerStatsProvider, parse_profile
from backend.providers.icc_careers import ICCCareerStatsProvider


def fetch_plan(plan, cache_dir: Path, *, ids=None, provider="Cricbuzz", errors_path=None):
    cache_dir.mkdir(parents=True, exist_ok=True)
    selected = sorted(set(ids or plan.get("source_ids", [])), key=int)
    gate, paused = threading.Lock(), threading.Event()
    next_at = [0.0]
    errors, counts = [], {"cached": 0, "fetched": 0, "held": 0, "deferred": 0}
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        def fetch(sid):
            if not str(sid).isdigit():
                raise ValueError("Provider identifiers must be numeric")
            destination = cache_dir / f"{sid}.json"
            if destination.exists():
                json.loads(destination.read_text(encoding="utf-8"))
                return "cached"
            if paused.is_set():
                return "deferred"
            with gate:
                delay = max(0.0, next_at[0] - time.monotonic())
                if paused.wait(delay):
                    return "deferred"
                next_at[0] = time.monotonic() + .5
            try:
                if provider == "ICC":
                    payload = ICCCareerStatsProvider(client).fetch(sid)
                else:
                    hint = plan["source_index"][str(sid)]
                    url = CareerStatsProvider.profile_url(sid, hint["name"])
                    response = client.get(url)
                    response.raise_for_status()
                    payload = parse_profile(response.text, sid, url, identity_hint=hint, allow_partial=True)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403, 429):
                    paused.set()
                raise
            temporary = destination.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload), encoding="utf-8")
            temporary.replace(destination)
            return "fetched"

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = {pool.submit(fetch, str(sid)): str(sid) for sid in selected}
            for n, task in enumerate(as_completed(tasks), 1):
                try:
                    counts[task.result()] += 1
                except (ValueError, httpx.HTTPError, KeyError) as exc:
                    counts["held"] += 1
                    errors.append({"source_id": tasks[task], "reason": str(exc)[:500]})
                if n % 100 == 0:
                    print(json.dumps({"completed": n, "total": len(tasks), **counts}), flush=True)
    report = {"provider": provider, "total": len(selected), **counts, "paused": paused.is_set(), "errors": errors}
    if errors_path:
        errors_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--provider", choices=("Cricbuzz", "ICC"), default="Cricbuzz")
    parser.add_argument("--ids", help="Optional comma-separated source IDs for a bounded follow-up batch")
    parser.add_argument("--errors", type=Path, required=True)
    args = parser.parse_args()
    result = fetch_plan(json.loads(args.plan.read_text(encoding="utf-8")), args.cache_dir,
                        ids=args.ids.split(",") if args.ids else None, provider=args.provider, errors_path=args.errors)
    print(json.dumps({key: value for key, value in result.items() if key != "errors"}))


if __name__ == "__main__":
    main()
