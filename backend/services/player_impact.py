"""Explainable impact from scorecard aggregates, without ball-by-ball data.

Rows are one player *and one format*. The caller supplies the exact date scope
and a complete format cohort before filtering, sorting or paginating. Counts in
the base fields describe that scope; optional ``recent_*`` counts describe the
last 90 days for a recent leaderboard, or the last 18 months for a career page.
The model does not claim to measure pressure, fielding or opposition strength:
those require data which is not present in these aggregates.
"""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import median
from typing import Literal

MODEL_VERSION = "scorecard-impact-v2"
Context = Literal["recent", "career", "season"]

# Anchors stop sparse cohorts from manufacturing an elite score. Modest local
# adaptation accommodates a high-scoring season while remaining format-local.
BASELINES = {
    "Test": {"runs_per_innings": 32.0, "average": 36.0, "strike_rate": 52.0,
             "wickets_per_innings": 2.0, "wickets_per_ball": 1 / 58, "economy": 3.2},
    "ODI": {"runs_per_innings": 30.0, "average": 35.0, "strike_rate": 88.0,
            "wickets_per_innings": 1.5, "wickets_per_ball": 1 / 34, "economy": 5.2},
    "T20I": {"runs_per_innings": 23.0, "average": 27.0, "strike_rate": 132.0,
             "wickets_per_innings": 1.15, "wickets_per_ball": 1 / 20, "economy": 7.8},
    "T20": {"runs_per_innings": 25.0, "average": 29.0, "strike_rate": 138.0,
            "wickets_per_innings": 1.2, "wickets_per_ball": 1 / 20, "economy": 8.2},
}


def _number(value) -> float:
    try:
        result = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return max(0.0, result) if math.isfinite(result) else 0.0


def _stats(row: dict, prefix: str = "") -> dict:
    values = {key: _number(row.get(prefix + key)) for key in (
        "batting_innings", "runs", "balls_faced", "not_outs", "bowling_innings",
        "wickets", "balls_bowled", "runs_conceded",
    )}
    values["not_outs"] = min(values["not_outs"], values["batting_innings"])
    values["wickets"] = min(values["wickets"], values["balls_bowled"])
    innings = values["batting_innings"]
    balls = values["balls_faced"]
    bowling_innings = values["bowling_innings"]
    bowling_balls = values["balls_bowled"]
    values["runs_per_innings"] = values["runs"] / innings if innings else 0.0
    # A never-dismissed sample has no finite observed average. Use runs per
    # innings rather than treating a zero denominator as an infinite average.
    dismissals = innings - values["not_outs"]
    values["average"] = values["runs"] / dismissals if dismissals else values["runs_per_innings"]
    values["strike_rate"] = 100 * values["runs"] / balls if balls else 0.0
    values["wickets_per_innings"] = values["wickets"] / bowling_innings if bowling_innings else 0.0
    values["wickets_per_ball"] = values["wickets"] / bowling_balls if bowling_balls else 0.0
    values["economy"] = 6 * values["runs_conceded"] / bowling_balls if bowling_balls else 0.0
    return values


def _benchmarks(rows: list[dict], prefix: str = "") -> dict[str, dict]:
    buckets = defaultdict(list)
    for row in rows:
        buckets[row.get("format", "")].append(_stats(row, prefix))
    benchmarks = {}
    for fmt, values in buckets.items():
        if fmt not in BASELINES:
            continue
        baseline = BASELINES[fmt]
        result = dict(baseline)
        for key, anchor in baseline.items():
            batting = key in {"runs_per_innings", "average", "strike_rate"}
            eligible = [value[key] for value in values if (
                value["batting_innings"] >= 5 and value["balls_faced"] >= 100
                if batting else value["bowling_innings"] >= 5 and value["balls_bowled"] >= 120
            ) and value[key] > 0]
            if len(eligible) >= 5:
                local = max(anchor * .75, min(anchor * 1.25, median(eligible)))
                result[key] = .8 * anchor + .2 * local
        benchmarks[fmt] = result
    return benchmarks


def _relative(value: float, baseline: float, invert: bool = False) -> float:
    """A typical contribution scores 60; twice the benchmark scores 84."""
    ratio = baseline / max(value, baseline * .2) if invert else value / baseline
    return 100 * (1 - math.exp(-math.log(2.5) * min(ratio, 5)))


def _discipline(values: dict, benchmark: dict, fmt: str, context: str, batting: bool) -> dict | None:
    innings = values["batting_innings" if batting else "bowling_innings"]
    balls = values["balls_faced" if batting else "balls_bowled"]
    if innings < 3 or balls <= 0:
        return None
    if not batting and balls < 30:
        return None
    prior = {"recent": 6.0, "career": 12.0, "season": 4.0}[context]
    # Innings alone can overstate exposure for cameo innings and part-timers.
    balls_per_innings = ({"Test": 35, "ODI": 22, "T20I": 12, "T20": 12} if batting else
                         {"Test": 60, "ODI": 30, "T20I": 18, "T20": 18})[fmt]
    effective_innings = min(innings, balls / balls_per_innings)
    confidence = effective_innings / (effective_innings + prior)
    if batting:
        weights = {"Test": (.5, .4, .1), "ODI": (.5, .3, .2),
                   "T20I": (.45, .2, .35), "T20": (.45, .2, .35)}[fmt]
        measures = ("runs_per_innings", "average", "strike_rate")
    else:
        weights = (.55, .35, .1) if fmt == "Test" else (.5, .2, .3)
        measures = ("wickets_per_innings", "wickets_per_ball", "economy")
    components = {key: round(_relative(values[key], benchmark[key], key == "economy"), 3)
                  for key in measures}
    raw = sum(components[key] * weight for key, weight in zip(measures, weights))
    # An economical spell without wickets cannot earn substantial bowling
    # impact just because the denominator happens to be small.
    if not batting and values["wickets"] == 0:
        raw = min(raw, 20.0)
    score = raw * confidence
    return {
        "score": round(score, 3), "raw_score": round(raw, 3),
        "confidence": round(confidence, 4), "innings": int(innings),
        "effective_innings": round(effective_innings, 3),
        "components": {key: {"score": components[key], "weight": weight,
                             "value": round(values[key], 4), "benchmark": round(benchmark[key], 4)}
                       for key, weight in zip(measures, weights)},
    }


def _scope_score(values: dict, benchmark: dict, fmt: str, context: str) -> dict:
    batting = _discipline(values, benchmark, fmt, context, True)
    bowling = _discipline(values, benchmark, fmt, context, False)
    available = [part["score"] for part in (batting, bowling) if part is not None]
    if not available:
        return {"score": None, "batting": batting, "bowling": bowling, "support_bonus": 0.0}
    primary = max(available)
    # Reward a second substantive discipline without averaging down a player's
    # primary skill. Its bonus cannot exceed 15% of the remaining headroom.
    support = min(available) if len(available) == 2 else 0.0
    bonus = .15 * support * (100 - primary) / 100
    return {"score": round(min(100.0, primary + bonus), 3),
            "batting": batting, "bowling": bowling, "support_bonus": round(bonus, 3)}


def score_population(rows: list[dict], context: Context = "recent") -> list[dict]:
    """Mutate and return rows, adding ``impact_score`` and ``impact_details``.

    Complete format cohorts must be supplied together; search terms, country
    filters and pagination belong after scoring. Unknown formats and fewer than
    three innings with usable balls return null, never a default 50.
    """
    if context not in {"recent", "career", "season"}:
        raise ValueError("context must be recent, career or season")
    base_benchmarks = _benchmarks(rows)
    recent_benchmarks = _benchmarks(rows, "recent_")
    for row in rows:
        fmt = row.get("format")
        base = ({"score": None, "batting": None, "bowling": None, "support_bonus": 0.0}
                if fmt not in base_benchmarks else
                _scope_score(_stats(row), base_benchmarks[fmt], fmt, context))
        recent = None
        if fmt in recent_benchmarks and any(key.startswith("recent_") for key in row):
            recent = _scope_score(_stats(row, "recent_"), recent_benchmarks[fmt], fmt, "recent")
        recent_weight = .15 if context != "season" and recent and recent["score"] is not None else 0.0
        sustained_weight = 1 - recent_weight
        score = base["score"]
        if score is not None and recent_weight:
            score = score * sustained_weight + recent["score"] * recent_weight
        row["impact_score"] = round(score, 2) if score is not None else None
        row["impact_details"] = {
            "model_version": MODEL_VERSION, "context": context, "format": fmt,
            "batting_score": base["batting"]["score"] if base["batting"] else None,
            "bowling_score": base["bowling"]["score"] if base["bowling"] else None,
            "eligible": score is not None,
            "reason": None if score is not None else "At least three innings with usable scorecard data are required.",
            "sustained": base, "recent_form": recent,
            "weights": {"sustained": sustained_weight, "recent_form": recent_weight},
            "recent_form_scope": "last_90_days" if context == "recent" else "last_18_months",
            "limitations": "Scorecard contribution and efficiency; excludes unrecorded fielding, pressure and opposition effects.",
        }
    return rows
