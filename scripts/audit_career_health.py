"""Read-only source freshness audit, optionally comparing verified checkpoints.

No providers are contacted, no data/queue rows are changed and no messages are
sent. Optional rating observations must include verified per-career facts hashes;
ordinary public profile responses lack enough evidence to attribute score drift.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.services.career_health import career_health_snapshot, compare_rating_observations, unavailable_career_health


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--previous-observations", type=Path)
    parser.add_argument("--current-observations", type=Path)
    args = parser.parse_args()
    if bool(args.previous_observations) != bool(args.current_observations):
        parser.error("Supply both observation files to compare verified checkpoints")
    load_dotenv(ROOT / ".env")
    from backend.utils.database import SessionLocal
    try:
        with SessionLocal() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            report = career_health_snapshot(db, use_cache=False)
            db.rollback()
    except SQLAlchemyError:
        # Connection strings and exception text must not enter a shareable audit.
        report = unavailable_career_health(reason="database_read_failed")
    if args.previous_observations:
        report["rating_consistency"] = compare_rating_observations(
            json.loads(args.previous_observations.read_text(encoding="utf-8")),
            json.loads(args.current_observations.read_text(encoding="utf-8")))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
