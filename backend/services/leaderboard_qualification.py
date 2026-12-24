"""Explicit Crease eligibility rules for player rate leaderboards.

Run/wicket totals and Impact remain unfiltered. Rate rankings require enough
recorded output and innings in their selected scope. These are product rules,
not ICC qualification standards, and never manufacture missing denominators.
"""
from __future__ import annotations

import math

SORT_FIELDS = {
    "runs": "career_runs", "career_runs": "career_runs",
    "wickets": "career_wickets", "career_wickets": "career_wickets",
    "name": "name", "impact_score": "impact_score",
    "batting_average": "batting_average", "strike_rate": "strike_rate",
    "batting_strike_rate": "strike_rate", "bowling_average": "bowling_average",
    "bowling_strike_rate": "bowling_strike_rate", "economy": "economy",
}
LOWER_IS_BETTER = {"bowling_average", "bowling_strike_rate", "economy"}
MIN_RUNS = {"International": 1000, "Test": 500, "ODI": 500, "T20I": 250, "T20": 300}
MIN_WICKETS = {"International": 20, "Test": 20, "ODI": 15, "T20I": 10, "T20": 10}
MIN_BALLS = {"International": 300, "Test": 300, "ODI": 180, "T20I": 120, "T20": 120}
MIN_INNINGS = 5


def sort_field(value):
    return SORT_FIELDS.get(value, "impact_score") if isinstance(value, str) else "impact_score"


def default_sort_order(metric):
    return "asc" if metric in LOWER_IS_BETTER else "desc"


def _number(row, key):
    value = row.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def qualification(metric, format, scope):
    metric = sort_field(metric)
    if metric not in {"batting_average", "strike_rate", *LOWER_IS_BETTER}:
        return None
    if format not in MIN_RUNS:
        raise ValueError("Qualification requires a supported format scope")
    result = {"metric": metric, "scope": scope, "format": format, "min_innings": MIN_INNINGS}
    window = {"18_months": "the last 18 months", "season": "this season", "career": "the selected career scope"}[scope]
    if metric == "economy":
        result.update(min_balls=MIN_BALLS[format],
            description=f"Crease qualification: at least {MIN_BALLS[format]} balls bowled and {MIN_INNINGS} bowling innings in {window}, with recorded runs conceded. Lower is better.")
    elif metric in LOWER_IS_BETTER:
        result.update(min_wickets=MIN_WICKETS[format],
            description=f"Crease qualification: at least {MIN_WICKETS[format]} wickets and {MIN_INNINGS} bowling innings in {window}, with usable rate data. Lower is better.")
    else:
        result.update(min_runs=MIN_RUNS[format],
            description=f"Crease qualification: at least {MIN_RUNS[format]:,} runs and {MIN_INNINGS} batting innings in {window}, with usable rate data.")
    return result


def _eligible(row, policy):
    metric = policy["metric"]
    if _number(row, metric) is None:
        return False
    if metric == "economy":
        innings, balls, conceded = (_number(row, key) for key in ("bowling_innings", "balls_bowled", "runs_conceded"))
        return (innings is not None and innings >= policy["min_innings"]
                and balls is not None and balls >= policy["min_balls"] and conceded is not None)
    if metric in LOWER_IS_BETTER:
        innings, wickets = (_number(row, key) for key in ("bowling_innings", "career_wickets"))
        if innings is None or wickets is None:
            return False
        if innings < policy["min_innings"] or wickets < policy["min_wickets"]:
            return False
        balls = _number(row, "balls_bowled")
        if metric == "bowling_average":
            # R/W remains known when historical ball counts are unreported.
            # An explicitly impossible observed count still fails validation.
            return (_number(row, "runs_conceded") is not None
                    and (balls is None or balls >= wickets))
        return balls is not None and balls >= wickets and balls > 0 and _number(row, metric) > 0
    innings, runs = (_number(row, key) for key in ("batting_innings", "career_runs"))
    if innings is None or runs is None or innings < policy["min_innings"] or runs < policy["min_runs"]:
        return False
    if metric == "batting_average":
        not_outs = _number(row, "not_outs")
        return not_outs is not None and not_outs < innings
    balls = _number(row, "balls_faced")
    return balls is not None and balls > 0


def qualify_players(rows, metric, format, scope):
    """Return a fresh filtered list and its policy before sorting/pagination."""
    policy = qualification(metric, format, scope)
    return ([row for row in rows if _eligible(row, policy)] if policy else list(rows)), policy
