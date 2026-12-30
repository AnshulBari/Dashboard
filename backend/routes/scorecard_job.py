"""Authenticated internal endpoint for the completed-match schedule."""

import hmac
import logging
import os
from zipfile import BadZipFile
import psycopg2

from fastapi import APIRouter, Header, HTTPException, Query

from data_pipeline.ingestion.scheduled_scorecards import ArchiveUnavailable, run_scheduled_import


router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/completed-scorecards", include_in_schema=False)
def completed_scorecards(
    dry_run: bool = False, authorization: str | None = Header(default=None),
    backfill: bool = False, start_after: str | None = Query(default=None, max_length=32, pattern=r"^(?:[0-9]{4}:)?[0-9]+$"),
):
    secret = os.getenv("SCORECARD_JOB_SECRET")
    if not secret or not hmac.compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise HTTPException(status_code=503, detail="Scorecard database unavailable")
    try:
        options = {"backfill": True, "start_after": start_after} if backfill else {}
        counts = run_scheduled_import(database_url, apply=not dry_run, **options)
    except (ArchiveUnavailable, BadZipFile) as exc:
        logger.warning("Completed scorecard source unavailable: %s", exc)
        raise HTTPException(status_code=502, detail="Cricsheet archive unavailable") from exc
    except psycopg2.Error as exc:
        logger.error("Completed scorecard database operation failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Scorecard database unavailable; the job will retry") from exc
    logger.info("Completed scorecard import dry_run=%s counts=%s", dry_run, counts)
    return {"mode": "preview" if dry_run else "apply", "counts": counts}
