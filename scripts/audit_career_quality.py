"""Read-only career quality and serving impact distribution report.

Loads DATABASE_URL from the environment or repository .env. Never fetches
providers, initializes schema, updates source rows, or changes impact formulas.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write JSON here; defaults to stdout")
    parser.add_argument("--as-of", type=date.fromisoformat, help="UTC audit date (YYYY-MM-DD); defaults to now")
    parser.add_argument("--detail-limit", type=int, default=200, help="Maximum finding details; aggregate counts are always complete")
    args = parser.parse_args(argv)
    if args.detail_limit < 0:
        parser.error("--detail-limit must be nonnegative")
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        # Import only after dotenv has established the connection configuration.
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url
        from sqlalchemy.orm import Session
        from backend.services.career_quality import career_quality_snapshot
        database_url = make_url(os.getenv("DATABASE_URL", "sqlite:///data/cricket_intelligence.db"))
        if database_url.drivername == "postgresql":
            database_url = database_url.set(drivername="postgresql+psycopg2")
        if database_url.get_backend_name() == "sqlite" and database_url.database not in (None, "", ":memory:"):
            # A missing file must fail instead of silently creating a database.
            database_file = Path(database_url.database).resolve().as_posix()
            database_url = database_url.set(database=f"file:{database_file}",
                query={**database_url.query, "mode": "ro", "uri": "true"})
        engine = create_engine(database_url, echo=False)
        now = datetime.combine(args.as_of, datetime.min.time(), timezone.utc) if args.as_of else None
        try:
            with Session(engine) as db:
                if db.get_bind().dialect.name == "postgresql":
                    db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                elif db.get_bind().dialect.name == "sqlite":
                    db.execute(text("PRAGMA query_only=ON"))
                try:
                    report = career_quality_snapshot(db, now=now, detail_limit=args.detail_limit)
                finally:
                    db.rollback()
        finally:
            engine.dispose()
    except Exception:
        # Database exception messages can contain SQL parameters/credentials.
        report = {"version": "career-quality-v1", "status": "unavailable",
                  "reason": "career_quality_audit_failed"}
    rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        summary = report.get("summary", {})
        print(json.dumps({"status": report["status"], "errors": summary.get("errors"),
                          "warnings": summary.get("warnings"), "stale_source_owners": summary.get("stale_source_owners")}, sort_keys=True))
    else:
        print(rendered, end="")
    return 2 if report["status"] in {"unavailable", "not_configured"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
