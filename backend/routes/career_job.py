"""Authenticated career-summary maintenance; never called by profile rendering."""
import hmac
import logging
import os

from fastapi import APIRouter, Header, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError

from data_pipeline.ingestion.scheduled_careers import run_career_sync

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/career-summaries", include_in_schema=False)
def career_summaries(dry_run: bool = False, limit: int = Query(20, ge=1, le=50),
                     authorization: str | None = Header(default=None)):
    secret = os.getenv("SCORECARD_JOB_SECRET")
    if not secret or not hmac.compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(status_code=503, detail="Career database unavailable")
    try:
        counts = run_career_sync(url, apply=not dry_run, limit=limit)
    except SQLAlchemyError as exc:
        logger.error("Career refresh database operation failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Career refresh will retry") from exc
    return {"mode": "preview" if dry_run else "apply", "counts": counts}
