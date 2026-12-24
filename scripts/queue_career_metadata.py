"""One-time bounded-queue request for missing published career-date metadata.

Preview by default. Apply only after the metadata-capable scheduler is deployed.
Existing failures retain their backoff, held identities stay excluded, and the
review marker prevents continually requeuing sources that publish no debut date.
The existing quarter-hour worker and rate limit perform the actual requests.
"""
from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

PREDICATE = """attempts=0
    AND NOT (COALESCE(identity_evidence::jsonb,'{}'::jsonb) ? 'metadata_backfill_requested_at')
    AND player_id NOT IN (SELECT player_id FROM player_identity_reviews)
    AND EXISTS (SELECT 1 FROM player_career_records c
                WHERE c.player_id=career_sync_players.player_id AND c.first_match_date IS NULL)"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg2://", 1))
    now = datetime.now(timezone.utc).isoformat()
    with engine.begin() as db:
        count = db.execute(text("SELECT COUNT(*) FROM career_sync_players WHERE " + PREDICATE)).scalar()
        if args.apply:
            db.execute(text("""UPDATE career_sync_players SET next_check_at=LEAST(next_check_at,CAST(:now AS timestamptz)),
                identity_evidence=(COALESCE(identity_evidence::jsonb,'{}'::jsonb) ||
                    jsonb_build_object('metadata_backfill_requested_at',CAST(:now AS text)))::json
                WHERE """ + PREDICATE), {"now": now})
    print(json.dumps({"checked_at": now, "applied": args.apply, "eligible_players": count,
                      "batch_limit": 40, "schedule": "7,22,37,52 minutes each hour; existing source rate limits"}))
    engine.dispose()


if __name__ == "__main__":
    main()
