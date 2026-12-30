"""
Rankings API Routes
===================

Endpoints for player and team rankings.

Supports two ranking sources:
1. Platform rankings - computed from historical analytics
2. Official ICC rankings - from the feed used by icc-cricket.com
"""

from fastapi import APIRouter, Query, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.utils.database import get_db, engine
from backend.utils.validation import format_scope_clause, validate_format
from backend.services.rankings import RankingsService
from backend.services.player_statistics import player_population
from backend.providers.icc_rankings import ICCRankingsProvider

router = APIRouter()

# Initialize rankings service with provider
_rankings_provider = ICCRankingsProvider()
_rankings_service = RankingsService(
    provider=_rankings_provider,
    db_engine=engine,
    cache_ttl=21600,  # Recheck during the day so Wednesday updates arrive promptly.
)


# ============================================================
# Platform Rankings (existing)
# ============================================================


def _discipline_rating(row: dict, discipline: str) -> float | None:
    """Use the new model's discipline rating, with overall impact as fallback."""
    details = row.get("impact_details") or {}
    direct = details.get(f"{discipline}_score")
    if direct is not None:
        return float(direct)
    formats = details.get("formats") or []
    rated = [
        (float(item[f"{discipline}_score"]), float(item.get("weight") or 0))
        for item in formats if item.get(f"{discipline}_score") is not None
    ]
    weight = sum(weight for _, weight in rated)
    if weight:
        return sum(score * weight for score, weight in rated) / weight
    if formats:
        return None
    return row.get("impact_score")


@router.get("/platform")
def get_platform_rankings(
    format: str = Query("International"),
    category: str = Query("batting", description="batting, bowling, allrounder"),
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Career platform ratings from the same model used on player profiles.

    Eligibility follows actual statistical evidence, so stale role labels do not
    hide a batter, bowler or all-rounder. These remain distinct from ICC ratings.
    """
    target_format, _, _ = format_scope_clause("format", format)
    if category not in {"batting", "bowling", "allrounder"}:
        raise HTTPException(
            status_code=400,
            detail="Invalid category. Must be one of: batting, bowling, allrounder",
        )
    rankings = []
    for source in player_population(db, target_format):
        batting_innings = int(source.get("batting_innings") or 0)
        bowling_innings = int(source.get("bowling_innings") or 0)
        if category == "batting" and batting_innings < 5:
            continue
        if category == "bowling" and (
            bowling_innings < 5 or not source.get("balls_bowled")
        ):
            continue
        if category == "allrounder" and (
            batting_innings < 5 or bowling_innings < 5
            or not source.get("career_runs") or not source.get("career_wickets")
        ):
            continue
        rating = (
            source.get("impact_score") if category == "allrounder"
            else _discipline_rating(source, category)
        )
        if rating is None:
            continue
        row = dict(source)
        row.update({
            "id": str(row["id"]), "rating": round(float(rating), 2),
            "team": row.get("team_name") or row.get("country"),
            "runs": row.get("career_runs"), "wickets": row.get("career_wickets"),
            "innings": bowling_innings if category == "bowling" else batting_innings,
        })
        rankings.append(row)
    rankings.sort(key=lambda row: (-row["rating"], row.get("name") or "", row["id"]))
    rankings = rankings[:limit]
    for rank, row in enumerate(rankings, 1):
        row["rank"] = rank
    return {
        "source": "platform", "format": target_format, "category": category,
        "impact_context": "career", "rankings": rankings, "total": len(rankings),
    }


# ============================================================
# ICC Rankings (external provider)
# ============================================================


@router.get("/icc")
def get_icc_rankings(
    format: str = Query("Test", description="Test, ODI, T20I"),
    category: str = Query("batting", description="batting, bowling, allrounders, teams"),
    refresh: bool = Query(False, description="Refresh hint; provider cache remains enforced"),
):
    """
    Get official ICC rankings from external provider.

    Rankings are sourced from the official ICC website feed and mapped to
    canonical player/team IDs where possible.

    Note: ICC rankings are separate from platform-computed rankings.
    """
    fmt = validate_format(format)
    if fmt not in {"Test", "ODI", "T20I"}:
        raise HTTPException(status_code=400, detail="ICC rankings support Test, ODI and T20I only")

    if category == "teams":
        result = _rankings_service.get_team_rankings(
            format=fmt,
            force_refresh=False,
        )
    else:
        if category not in ("batting", "bowling", "allrounder", "allrounders"):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid category '{category}'. Must be one of: batting, bowling, allrounders, teams",
            )
        result = _rankings_service.get_player_rankings(
            format=fmt,
            category="allrounders" if category == "allrounder" else category,
            force_refresh=False,
        )

    result["official_url"] = "https://www.icc-cricket.com/rankings"
    result["update_schedule"] = "Wednesday"
    result["provider_available"] = _rankings_service.is_available()

    return result


# ============================================================
# Backward Compatibility
# ============================================================


@router.get("/")
def get_rankings(
    format: str = Query("International"),
    category: str = Query("batting", description="batting, bowling, allrounder"),
    limit: int = Query(25, ge=1, le=100),
    source: str = Query("platform", description="platform or icc"),
    db: Session = Depends(get_db),
):
    """
    Get rankings - supports both platform and ICC sources.

    Use 'source=platform' for platform-computed rankings (default).
    Use 'source=icc' for official ICC rankings.
    """
    if source not in {"platform", "icc"}:
        raise HTTPException(
            status_code=400, detail="Invalid source. Must be platform or icc"
        )
    if source == "icc":
        # Redirect to ICC endpoint
        return get_icc_rankings(
            format=format,
            category=category,
            refresh=False,
        )
    else:
        return get_platform_rankings(
            format=format,
            category=category,
            limit=limit,
            db=db,
        )
