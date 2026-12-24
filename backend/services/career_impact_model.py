"""Pure career rating components shared by shadow audits and versioned adapters.

Configuration selection and public model versions belong to their adapters.
This module performs no database access and never changes a serving default.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import math
import re
from typing import Literal

from backend.services import player_impact as production

CORE_MODEL_VERSION = "career-impact-components-v1"
Skill = Literal["batting", "bowling"]
FORMATS = ("Test", "ODI", "T20I", "T20")
EXPOSURE_REFERENCES = {
    "Test": {"batting": 35.0, "bowling": 60.0},
    "ODI": {"batting": 22.0, "bowling": 30.0},
    "T20I": {"batting": 12.0, "bowling": 18.0},
    "T20": {"batting": 12.0, "bowling": 18.0},
}


@dataclass(frozen=True)
class CareerImpactConfig:
    name: str = "baseline_current_v3"
    quality_weight: float = .8
    batting_scale_factor: float = 1.0
    bowling_scale_factor: float = 1.0
    # Each override is (format, skill, multiplier), not an absolute output scale.
    scale_overrides: tuple[tuple[str, str, float], ...] = ()
    bonus_mode: Literal["legacy", "adaptive"] = "legacy"
    bonus_lambda: float = .12
    quality_gate_window: tuple[float, float] = (50.0, 80.0)
    contribution_gate_window: tuple[float, float] = (20.0, 60.0)
    eligibility: Literal["hard", "smooth"] = "hard"
    batting_prior: float = 12.0
    bowling_prior: float = 12.0
    batting_evidence_window: tuple[float, float] = (15.0, 60.0)
    bowling_evidence_window: tuple[float, float] = (15.0, 60.0)
    missing_metric_policy: Literal["strict", "available_weighted"] = "strict"

    def __post_init__(self):
        # JSON/config loaders commonly supply lists. Freeze those nested values
        # too, so later mutation cannot silently change a selected model.
        try:
            object.__setattr__(self, "scale_overrides", tuple(tuple(item) for item in self.scale_overrides))
            for field in ("quality_gate_window", "contribution_gate_window",
                          "batting_evidence_window", "bowling_evidence_window"):
                object.__setattr__(self, field, tuple(getattr(self, field)))
        except TypeError as exc:
            raise ValueError("Configuration windows and overrides must be sequences") from exc
        if not re.fullmatch(r"[a-z0-9_-]{1,80}", self.name):
            raise ValueError("Configuration names must be stable lowercase identifiers")
        for value in (self.quality_weight, self.bonus_lambda):
            if isinstance(value, bool) or not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError("Weights and lambda must be finite values in [0, 1]")
        for value in (self.batting_scale_factor, self.bowling_scale_factor, self.batting_prior, self.bowling_prior):
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError("Scale factors and evidence priors must be finite and positive")
        for window in (self.quality_gate_window, self.contribution_gate_window,
                       self.batting_evidence_window, self.bowling_evidence_window):
            if len(window) != 2 or not all(math.isfinite(v) for v in window) or not 0 <= window[0] < window[1]:
                raise ValueError("Smooth gate windows need two ordered nonnegative finite values")
        if self.bonus_mode not in {"legacy", "adaptive"} or self.eligibility not in {"hard", "smooth"}:
            raise ValueError("Unknown experimental bonus or eligibility mode")
        if self.missing_metric_policy not in {"strict", "available_weighted"}:
            raise ValueError("Unknown missing-metric policy")
        keys = set()
        for fmt, skill, factor in self.scale_overrides:
            if fmt not in FORMATS or skill not in {"batting", "bowling"} or (fmt, skill) in keys:
                raise ValueError("Invalid or duplicated format/skill scale override")
            if isinstance(factor, bool) or not math.isfinite(factor) or factor <= 0:
                raise ValueError("Override scale factors must be finite and positive")
            keys.add((fmt, skill))

    def output_scale(self, fmt: str, skill: Skill) -> float:
        factor = self.batting_scale_factor if skill == "batting" else self.bowling_scale_factor
        factor = next((value for f, s, value in self.scale_overrides if (f, s) == (fmt, skill)), factor)
        return production.CAREER_OUTPUT_SCALES[fmt][skill] * factor

    @property
    def is_baseline(self) -> bool:
        return replace(self, name=BASELINE_CONFIG.name) == BASELINE_CONFIG


BASELINE_CONFIG = CareerImpactConfig()


def smoothstep(value: float, window: tuple[float, float]) -> float:
    """Continuous 0..1 gate, with zero endpoint slopes and no eligibility jump."""
    lower, upper = window
    t = max(0.0, min(1.0, (value - lower) / (upper - lower)))
    return t * t * (3 - 2 * t)


def _evidence_progress(part: dict, skill: Skill, config: CareerImpactConfig) -> float:
    window = config.batting_evidence_window if skill == "batting" else config.bowling_evidence_window
    return smoothstep(float(part.get("effective_innings", 0)), window)


def fuse_disciplines(batting: dict | None, bowling: dict | None, config: CareerImpactConfig) -> dict:
    """Fuse independent discipline components, also usable for hypothetical cases.

    Adaptive Model C uses P=max(Db,Dw), S=min(Db,Dw), and symmetric gates based
    on both disciplines. A=lambda*S*g, H=100-P, bonus=H*(1-exp(-A/H)). The
    headroom transformation is continuous and bounded without an abrupt 100 cap.
    A zero/missing second discipline earns no bonus. Evidence is gated per skill
    before taking the minimum; there is no final primary-dependent ceiling.

    For legacy hard-cap scenarios the production rule (including its known
    primary-switch and evidence discontinuities) is deliberately retained.
    """
    available = [(skill, part) for skill, part in (("batting", batting), ("bowling", bowling)) if part is not None]
    if not available:
        return {"score_unrounded": None, "primary_discipline": None, "support_bonus": 0.0, "bonus_gate": 0.0}
    for _, part in available:
        for field in ("score", "quality_score", "contribution_score"):
            value = part.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 100:
                raise ValueError("Fusion requires finite discipline components in [0, 100]")
    primary_skill, primary = max(available, key=lambda pair: pair[1]["score"])
    secondary = next((part for skill, part in available if skill != primary_skill), None)
    p = primary["score"]
    bonus, gate = 0.0, 0.0
    if secondary is not None:
        if config.bonus_mode == "legacy":
            gate = secondary["contribution_score"] / 100
            bonus = .15 * secondary["score"] * gate * (100 - p) / 100
        else:
            quality = min(part["quality_score"] for _, part in available)
            contribution = min(part["contribution_score"] for _, part in available)
            evidence = min(_evidence_progress(part, skill, config) for skill, part in available)
            gate = (smoothstep(quality, config.quality_gate_window)
                    * smoothstep(contribution, config.contribution_gate_window) * evidence)
            capacity = config.bonus_lambda * min(part["score"] for _, part in available) * gate
            headroom = 100 - p
            bonus = headroom * -math.expm1(-capacity / headroom) if headroom > 0 else 0.0
    score = min(100.0, p + bonus)
    if config.bonus_mode == "legacy" and config.eligibility == "hard" and primary.get("provisional"):
        score = min(score, 79.9)
    return {"score_unrounded": score, "primary_discipline": primary_skill,
            "support_bonus": bonus, "bonus_gate": gate}


def _known(row: dict, skill: Skill) -> bool:
    fields = (("batting_innings", "runs", "balls_faced", "not_outs") if skill == "batting" else
              ("bowling_innings", "wickets", "balls_bowled", "runs_conceded"))
    for field in fields:
        value = row.get(field)
        try:
            if value is None or isinstance(value, bool) or not math.isfinite(float(value)) or float(value) < 0:
                return False
        except (ValueError, TypeError, OverflowError):
            return False
    return True


def _available_measures(row: dict, skill: Skill) -> tuple[set[str], bool] | None:
    """Observed rate availability; NULL is absent, malformed counts are invalid.

    This sensitivity-only option does not claim that renormalization is
    conservative. Omitting a weak metric may raise a rating, while multiplying
    confidence by observed metric weight may lower it. Reports must show both.
    """
    fields = (("batting_innings", "runs", "balls_faced", "not_outs") if skill == "batting" else
              ("bowling_innings", "wickets", "balls_bowled", "runs_conceded"))
    for field in fields:
        value = row.get(field)
        if value is None:
            continue
        try:
            if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) < 0:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
    innings_key, output_key = ("batting_innings", "runs") if skill == "batting" else ("bowling_innings", "wickets")
    if row.get(innings_key) is None or row.get(output_key) is None:
        return None
    if skill == "batting":
        if row.get("not_outs") is not None and float(row["not_outs"]) > float(row[innings_key]):
            return None
        known_balls = row.get("balls_faced") is not None
        rates = {"runs_per_innings"}
        if row.get("not_outs") is not None:
            rates.add("average")
        if known_balls and float(row["balls_faced"]) > 0:
            rates.add("strike_rate")
    else:
        known_balls = row.get("balls_bowled") is not None
        if known_balls and float(row["wickets"]) > float(row["balls_bowled"]):
            return None
        rates = set()
        if row.get("runs_conceded") is not None and float(row["wickets"]) > 0:
            rates.add("bowling_average")
        if known_balls and float(row["balls_bowled"]) > 0:
            if float(row["wickets"]) > 0:
                rates.add("bowling_strike_rate")
            if row.get("runs_conceded") is not None:
                rates.add("economy")
    return rates, known_balls


def _discipline(values: dict, fmt: str, skill: Skill, config: CareerImpactConfig, row: dict) -> dict | None:
    batting = skill == "batting"
    innings = values["batting_innings" if batting else "bowling_innings"]
    balls = values["balls_faced" if batting else "balls_bowled"]
    availability = _available_measures(row, skill)
    if availability is None:
        return None
    available_measures, known_balls = availability
    if config.missing_metric_policy == "strict" and not _known(row, skill):
        return None
    if innings < 3 or (known_balls and (balls <= 0 or (not batting and balls < 30))):
        return None
    # Keep the production references, weighting and log-ratio transform fixed.
    # Re-evaluate at full precision so sensitivity results do not come from
    # rounding already displayed quality components.
    measures = (("average", "runs_per_innings", "strike_rate") if batting else
                ("bowling_average", "bowling_strike_rate", "economy"))
    benchmark = production.CAREER_BASELINES[fmt]
    observed_weights = {key: weight for key, weight in zip(measures, production.CAREER_WEIGHTS[fmt][skill])
                        if key in available_measures}
    reliability = sum(observed_weights.values())
    output = values["runs" if batting else "wickets"]
    if not observed_weights and output != 0:
        return None
    components, log_quality = {}, 0.0
    for key, original_weight in observed_weights.items():
        weight = original_weight / reliability
        ratio = (values[key] / benchmark[key] if batting else
                 benchmark[key] / max(values[key], benchmark[key] * .05))
        ratio = max(.05, min(20.0, ratio))
        log_quality += weight * math.log(ratio)
        components[key] = {"weight": weight, "original_weight": original_weight,
                           "value": values[key], "benchmark": benchmark[key], "relative_ratio": ratio}
    raw = 100 / (1 + math.exp(-(math.log(.6 / .4) + 6 * log_quality)))
    effective = min(innings, balls / EXPOSURE_REFERENCES[fmt][skill]) if known_balls else innings
    prior = config.batting_prior if batting else config.bowling_prior
    confidence = effective / (effective + prior) * reliability
    quality = 50 + confidence * (raw - 50)
    scale = config.output_scale(fmt, skill)
    contribution = 100 * -math.expm1(-output / scale)
    if output == 0:
        raw = quality = 0.0
    uncapped = config.quality_weight * quality + (1 - config.quality_weight) * contribution
    window = config.batting_evidence_window if batting else config.bowling_evidence_window
    ceiling = (79.9 if effective < 30 else 100.0) if config.eligibility == "hard" else 79.9 + 20.1 * smoothstep(effective, window)
    return {"score": min(uncapped, ceiling), "uncapped_score": uncapped, "evidence_ceiling": ceiling,
            "quality_score": quality, "raw_score": raw, "contribution_score": contribution,
            "confidence": confidence, "innings": int(innings), "effective_innings": effective,
            "evidence_progress": smoothstep(effective, window),
            "confidence_basis": "measured_exposure" if known_balls else "assumed_innings",
            "metric_weight_coverage": reliability,
            "missing_rate_fields": [key for key in measures if key not in observed_weights],
            "provisional": effective < 30, "output": int(output), "output_scale": scale,
            "weights": {"quality": config.quality_weight, "contribution": 1 - config.quality_weight},
            "components": components}


def _display_components(part: dict | None) -> dict | None:
    if part is None:
        return None
    result = deepcopy(part)
    for key, value in result.items():
        if isinstance(value, float):
            result[key] = round(value, 6 if key in {"confidence", "effective_innings", "evidence_progress"} else 3)
    return result


def score_model_rows(rows: list[dict], config: CareerImpactConfig) -> list[dict]:
    """Return copied per-format components, including full-precision fusion."""
    result = deepcopy(rows)
    for row in result:
        fmt = row.get("format")
        values = production._stats(row)
        if config.missing_metric_policy == "available_weighted" and row.get("balls_bowled") is None:
            # Production's strict path clamps wickets to known balls. A NULL
            # ball count must not turn an observed positive wicket total into
            # zero in the optional partial-metric sensitivity experiment.
            values["wickets"] = production._number(row.get("wickets"))
            values["bowling_average"] = (values["runs_conceded"] / values["wickets"]
                                         if values["wickets"] else 0.0)
        batting = _discipline(values, fmt, "batting", config, row) if fmt in FORMATS else None
        bowling = _discipline(values, fmt, "bowling", config, row) if fmt in FORMATS else None
        fusion = fuse_disciplines(batting, bowling, config)
        score = fusion["score_unrounded"]
        primary = batting if fusion["primary_discipline"] == "batting" else bowling
        row["impact_score"] = round(score, 2) if score is not None else None
        row["model_score_unrounded"] = score
        row["impact_details"] = {
            "model_version": CORE_MODEL_VERSION, "context": "career", "format": fmt,
            "eligible": score is not None, "reason": None if score is not None else "Usable career evidence is missing or insufficient.",
            "batting_score": round(batting["score"], 3) if batting else None,
            "bowling_score": round(bowling["score"], 3) if bowling else None,
            "primary_discipline": fusion["primary_discipline"], "provisional": primary["provisional"] if primary else True,
            "career_weights": {"quality": config.quality_weight, "contribution": 1 - config.quality_weight},
            "sustained": {"score": round(score, 3) if score is not None else None,
                          "batting": _display_components(batting), "bowling": _display_components(bowling),
                          "support_bonus": round(fusion["support_bonus"], 3), "bonus_gate": round(fusion["bonus_gate"], 6)},
            "recent_form": None, "weights": {"sustained": 1.0, "recent_form": 0.0},
            "configuration": asdict(config),
            "limitations": "Career aggregates; no era, opposition, pressure or unrecorded fielding adjustment."
        }
    return result
