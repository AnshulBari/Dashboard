"""Explainable impact from scorecard aggregates, without ball-by-ball data.

Rows are one player *and one format*. The caller supplies the exact date scope
and a complete format cohort before filtering, sorting or paginating. Counts in
the base fields describe that scope; optional ``recent_*`` counts describe the
last 90 days for a recent leaderboard. Career ratings use career evidence only.
The model does not claim to measure pressure, fielding or opposition strength:
those require data which is not present in these aggregates.
"""

from __future__ import annotations

import math
import os
from collections import defaultdict
from statistics import median
from typing import Literal

MODEL_VERSION = "scorecard-impact-v2"
RECENT_MODEL_VERSION = "recent-impact-v3"
CAREER_V3_MODEL_VERSION = "career-impact-v3"
CAREER_MODEL_VERSION = "career-impact-v4"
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

# These are explicit model reference points, not claimed historical population
# averages. Fixed career anchors keep a career independent of the current roster,
# search filters, and recent form. A baseline-quality established career is near
# 60 before the career-contribution component; sustained elite rates reach 80+.
CAREER_BASELINES = {
    "Test": {"average": 36.0, "runs_per_innings": 32.0, "strike_rate": 52.0,
             "bowling_average": 31.0, "bowling_strike_rate": 58.0, "economy": 3.2},
    "ODI": {"average": 35.0, "runs_per_innings": 30.0, "strike_rate": 88.0,
            "bowling_average": 34.0, "bowling_strike_rate": 34.0, "economy": 5.2},
    "T20I": {"average": 27.0, "runs_per_innings": 23.0, "strike_rate": 132.0,
             "bowling_average": 26.0, "bowling_strike_rate": 20.0, "economy": 7.8},
    "T20": {"average": 29.0, "runs_per_innings": 25.0, "strike_rate": 138.0,
            "bowling_average": 27.0, "bowling_strike_rate": 20.0, "economy": 8.2},
}
CAREER_WEIGHTS = {
    "Test": {"batting": (.65, .25, .10), "bowling": (.50, .40, .10)},
    "ODI": {"batting": (.45, .25, .30), "bowling": (.45, .25, .30)},
    "T20I": {"batting": (.25, .25, .50), "bowling": (.40, .25, .35)},
    "T20": {"batting": (.25, .25, .50), "bowling": (.40, .25, .35)},
}
# Output at which the contribution component reaches 63.2/100. It saturates
# smoothly, rewarding long productive careers without letting volume dominate.
CAREER_OUTPUT_SCALES = {
    "Test": {"batting": 5000.0, "bowling": 150.0},
    "ODI": {"batting": 5000.0, "bowling": 100.0},
    "T20I": {"batting": 2000.0, "bowling": 60.0},
    "T20": {"batting": 2500.0, "bowling": 75.0},
}


def impact_model_version(context: Context) -> str:
    if context == "recent":
        selected = os.getenv("CREASE_RECENT_IMPACT_MODEL", "v3")
        if selected in {"v2", MODEL_VERSION}:
            return MODEL_VERSION
        if selected not in {"v3", RECENT_MODEL_VERSION}:
            raise ValueError("Unsupported configured Recent Impact model")
        return RECENT_MODEL_VERSION
    if context != "career":
        return MODEL_VERSION
    selected = os.getenv("CREASE_CAREER_IMPACT_MODEL", "v4")
    if selected in {"v3", CAREER_V3_MODEL_VERSION}:
        return CAREER_V3_MODEL_VERSION
    if selected not in {"v4", CAREER_MODEL_VERSION}:
        raise ValueError("Unsupported configured Career Impact model")
    return CAREER_MODEL_VERSION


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
    values["bowling_average"] = values["runs_conceded"] / values["wickets"] if values["wickets"] else 0.0
    values["bowling_strike_rate"] = bowling_balls / values["wickets"] if values["wickets"] else 0.0
    return values


def _career_discipline(values: dict, fmt: str, batting: bool) -> dict | None:
    skill = "batting" if batting else "bowling"
    innings = values["batting_innings" if batting else "bowling_innings"]
    balls = values["balls_faced" if batting else "balls_bowled"]
    if innings < 3 or balls <= 0 or (not batting and balls < 30):
        return None
    measures = (("average", "runs_per_innings", "strike_rate") if batting else
                ("bowling_average", "bowling_strike_rate", "economy"))
    weights = CAREER_WEIGHTS[fmt][skill]
    benchmark = CAREER_BASELINES[fmt]
    components = {}
    log_quality = 0.0
    for key, weight in zip(measures, weights):
        # Bound impossible/extreme ratios to keep malformed aggregates finite.
        ratio = (values[key] / benchmark[key] if batting else
                 benchmark[key] / max(values[key], benchmark[key] * .05))
        ratio = min(20.0, max(.05, ratio))
        log_quality += weight * math.log(ratio)
        components[key] = {"weight": weight, "value": round(values[key], 4),
                           "benchmark": benchmark[key], "relative_ratio": round(ratio, 4)}
    raw_quality = 100 / (1 + math.exp(-(math.log(.6 / .4) + 6 * log_quality)))
    balls_per_innings = ({"Test": 35, "ODI": 22, "T20I": 12, "T20": 12} if batting else
                         {"Test": 60, "ODI": 30, "T20I": 18, "T20": 18})[fmt]
    effective_innings = min(innings, balls / balls_per_innings)
    confidence = effective_innings / (effective_innings + 12)
    # Shrink uncertain rate quality toward neutral rather than multiplying an
    # established player's entire career down toward zero. Output remains earned.
    quality = 50 + confidence * (raw_quality - 50)
    output = values["runs" if batting else "wickets"]
    contribution = 100 * -math.expm1(-output / CAREER_OUTPUT_SCALES[fmt][skill])
    if output == 0:
        # Zero runs or wickets cannot earn a contribution through a neutral
        # prior (nor can zero-wicket economy imply a perfect bowling average).
        raw_quality = quality = 0.0
    score = .8 * quality + .2 * contribution
    if effective_innings < 30:
        # Platform batting/bowling ratings consume these discipline scores too.
        score = min(score, 79.9)
    return {
        "score": round(score, 3), "quality_score": round(quality, 3),
        "raw_score": round(raw_quality, 3), "contribution_score": round(contribution, 3),
        "confidence": round(confidence, 4), "innings": int(innings),
        "effective_innings": round(effective_innings, 3),
        "provisional": effective_innings < 30,
        "output": int(output), "output_scale": CAREER_OUTPUT_SCALES[fmt][skill],
        "weights": {"quality": .8, "contribution": .2}, "components": components,
    }


def _score_career_population(rows: list[dict]) -> list[dict]:
    for row in rows:
        fmt = row.get("format")
        values = _stats(row)
        # A published blank does not mean zero. In particular, treating unknown
        # runs conceded as zero would award an artificial elite bowling score.
        batting_known = all(row.get(key) is not None for key in
                            ("batting_innings", "runs", "balls_faced", "not_outs"))
        bowling_known = all(row.get(key) is not None for key in
                            ("bowling_innings", "wickets", "balls_bowled", "runs_conceded"))
        batting = _career_discipline(values, fmt, True) if fmt in CAREER_BASELINES and batting_known else None
        bowling = _career_discipline(values, fmt, False) if fmt in CAREER_BASELINES and bowling_known else None
        available = [part for part in (batting, bowling) if part is not None]
        primary = max(available, key=lambda part: part["score"]) if available else None
        secondary = next((part for part in available if part is not primary), None)
        # Both skill quality and substantive cumulative output are needed for a
        # second-discipline bonus; a handful of part-time overs adds almost none.
        bonus = (.15 * secondary["score"] * secondary["contribution_score"] / 100
                 * (100 - primary["score"]) / 100) if secondary else 0.0
        score = min(100.0, primary["score"] + bonus) if primary else None
        if primary and primary["provisional"]:
            # 80+ denotes a sustained elite career, not a brief exceptional run.
            score = min(score, 79.9)
        base = {"score": round(score, 3) if score is not None else None,
                "batting": batting, "bowling": bowling, "support_bonus": round(bonus, 3)}
        row["impact_score"] = round(score, 2) if score is not None else None
        row["impact_details"] = {
            "model_version": CAREER_V3_MODEL_VERSION, "context": "career", "format": fmt,
            "batting_score": batting["score"] if batting else None,
            "bowling_score": bowling["score"] if bowling else None,
            "eligible": score is not None,
            "reason": None if score is not None else "At least three innings with usable scorecard data are required.",
            "sustained": base, "recent_form": None,
            "weights": {"sustained": 1.0, "recent_form": 0.0}, "recent_form_scope": None,
            "career_weights": {"quality": .8, "contribution": .2},
            "primary_discipline": ("batting" if primary is batting else "bowling") if primary else None,
            "provisional": primary["provisional"] if primary else True,
            "limitations": "Available career aggregates; no era, opposition, pressure or unrecorded fielding adjustment. Not an ICC rating.",
        }
    return rows


def score_career_v3_population(rows: list[dict]) -> list[dict]:
    """Frozen v3 baseline for migration audits, independent of public dispatch."""
    return _score_career_population(rows)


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
    return _combine_disciplines(batting, bowling)


def _combine_disciplines(batting: dict | None, bowling: dict | None) -> dict:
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


def _project_recent_form(base: dict, observed: dict) -> dict | None:
    """Project rate changes at full-period confidence, with separate evidence.

    A smaller recent sample is less certain, not intrinsically worse cricket.
    Both windows use the same format benchmarks. Ineligible recent skills retain
    their 18-month contribution rather than penalizing lack of opportunities.
    This projection is blended at 15%; career and IPL season math are untouched.
    """
    projected, usable = {}, False
    for skill in ("batting", "bowling"):
        original, recent = base.get(skill), observed.get(skill)
        if original is None:
            projected[skill] = None
            continue
        part = dict(recent or original)
        part.update(base_score=original["score"], base_confidence=original["confidence"],
                    recent_available=recent is not None)
        if recent is not None:
            usable = True
            change = recent["raw_score"] - original["raw_score"]
            part.update(score=round(max(0.0, min(100.0, original["score"] +
                original["confidence"] * recent["confidence"] * change)), 3),
                raw_quality_change=round(change, 3), recent_confidence=recent["confidence"])
        projected[skill] = part
    if not usable:
        return None
    return {**_combine_disciplines(projected["batting"], projected["bowling"]),
            "method": "quality_projection_at_18_month_confidence",
            "observed_recent_score": observed.get("score")}


def score_recent_v2_population(rows: list[dict]) -> list[dict]:
    """Frozen recent baseline for paired replay and explicit rollback."""
    return _score_period_population(rows, "recent", MODEL_VERSION)


def score_population(rows: list[dict], context: Context = "recent") -> list[dict]:
    """Mutate and return rows, adding ``impact_score`` and ``impact_details``.

    Complete format cohorts must be supplied together; search terms, country
    filters and pagination belong after scoring. Unknown formats and fewer than
    three innings with usable balls return null, never a default 50.
    """
    if context not in {"recent", "career", "season"}:
        raise ValueError("context must be recent, career or season")
    if context == "career":
        if impact_model_version(context) == CAREER_V3_MODEL_VERSION:
            return score_career_v3_population(rows)
        from backend.services.career_impact_v4 import score_career_v4_population
        return score_career_v4_population(rows)
    return _score_period_population(rows, context, impact_model_version(context))


def _score_period_population(rows: list[dict], context: Context, model_version: str) -> list[dict]:
    base_benchmarks = _benchmarks(rows)
    aligned = context == "recent" and model_version == RECENT_MODEL_VERSION
    recent_benchmarks = base_benchmarks if aligned else _benchmarks(rows, "recent_")
    for row in rows:
        fmt = row.get("format")
        base = ({"score": None, "batting": None, "bowling": None, "support_bonus": 0.0}
                if fmt not in base_benchmarks else
                _scope_score(_stats(row), base_benchmarks[fmt], fmt, context))
        recent = None
        if fmt in recent_benchmarks and any(key.startswith("recent_") for key in row):
            recent = _scope_score(_stats(row, "recent_"), recent_benchmarks[fmt], fmt, "recent")
            if aligned:
                recent = _project_recent_form(base, recent)
        recent_weight = .15 if context != "season" and recent and recent["score"] is not None else 0.0
        sustained_weight = 1 - recent_weight
        score = base["score"]
        if score is not None and recent_weight:
            # Equivalent blend, but exact neutrality survives decimal ties.
            score = (score + recent_weight * (recent["score"] - score) if aligned else
                     score * sustained_weight + recent["score"] * recent_weight)
        row["impact_score"] = round(score, 2) if score is not None else None
        row["impact_details"] = {
            "model_version": model_version, "context": context, "format": fmt,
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
