"""
Live Match API Routes
=====================

Endpoints for live match data from the shared, budgeted provider snapshot.

Note: Live data is fetched from legitimate cricket APIs.
The historical analytics continue working independently of live data availability.
"""

from fastapi import APIRouter, Query, HTTPException, Path

from backend.utils.database import engine
from backend.services.live import LiveService
from backend.services.shared_live import shared_live_matches
from backend.providers.cricketdata import CricketDataProvider

router = APIRouter()

# Initialize live service with provider
_live_provider = CricketDataProvider()
_live_service = LiveService(
    provider=_live_provider,
    db_engine=engine,
    cache_ttl=30,  # 30-second cache for live data
)


@router.get("/")
def get_live_matches(
    refresh: bool = Query(False, description="Refresh hint; shared provider budget remains enforced"),
):
    """
    Get currently live/upcoming matches.

    Returns current score, run rates, win probability, etc.

    The shared snapshot enforces the provider request budget across instances.
    The refresh parameter remains accepted for compatibility and cannot bypass it.
    """
    return shared_live_matches(_live_service, engine)


@router.get("/{match_id}")
def get_live_match_state(
    match_id: str = Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$"),
    refresh: bool = Query(False, description="Refresh hint; shared provider budget remains enforced"),
):
    """
    Get the available state of a match in the shared live snapshot.

    Missing detail fields stay null. Public requests never make per-match
    provider calls or create cache entries for caller-supplied identifiers.
    """
    snapshot = shared_live_matches(_live_service, engine)
    match = next((
        item for item in snapshot.get("matches", [])
        if item.get("match_id") == match_id or item.get("external_id") == match_id
    ), None)
    if match is None:
        raise HTTPException(
            status_code=404,
            detail="Match not found or no live data available",
        )

    # Retain the detail response shape for existing consumers, without guessing
    # an active innings, player or toss from the summary's score strings.
    return {
        **match,
        "innings": {
            **dict.fromkeys(("batting_team", "bowling_team", "score", "wickets", "overs",
                             "run_rate", "target", "required_run_rate")),
            **(match.get("innings") or {}),
        },
        "players": {
            **dict.fromkeys(("striker", "striker_id", "non_striker", "non_striker_id",
                             "bowler", "bowler_id")),
            **(match.get("players") or {}),
        },
        "toss": {
            "winner": None, "decision": None, **(match.get("toss") or {}),
        },
        "last_updated": match.get("last_updated") or snapshot.get("fetched_at"),
        **{key: snapshot.get(key) for key in (
            "source", "fetched_at", "cached", "stale", "provider_available",
            "refresh_after_seconds",
        )},
    }


# Keep backward compatibility with old endpoint
@router.get("/{match_id}/state")
def get_live_match_state_legacy(
    match_id: str = Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$"),
    refresh: bool = Query(False),
):
    """Legacy endpoint - redirects to new format."""
    return get_live_match_state(match_id, refresh)
