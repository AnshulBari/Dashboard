"""Offline sensitivity scenarios; public rating defaults are selected elsewhere."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace

from backend.services import player_impact as production
from backend.services.career_impact_model import (
    BASELINE_CONFIG, EXPOSURE_REFERENCES, FORMATS, CareerImpactConfig,
    fuse_disciplines, score_model_rows, smoothstep,
)

EXPERIMENT_MODEL_VERSION = "career-impact-experiment-v1"
ExperimentConfig = CareerImpactConfig


def score_experiment(rows: list[dict], config: ExperimentConfig = BASELINE_CONFIG) -> list[dict]:
    """Return isolated shadow rows; baseline always means frozen career v3.

    Full-precision fusion is retained in experiment_score_unrounded. V3 itself
    fuses already rounded discipline components; candidates use precise inputs.
    """
    if config.is_baseline:
        result = deepcopy(rows)
        production.score_career_v3_population(result)
        for row in result:
            sustained = row["impact_details"]["sustained"]
            fusion = fuse_disciplines(sustained["batting"], sustained["bowling"], BASELINE_CONFIG)
            row["experiment_score_unrounded"] = fusion["score_unrounded"]
            row["experiment_config"] = asdict(config)
        return result
    result = score_model_rows(rows, config)
    for row in result:
        row["experiment_score_unrounded"] = row.pop("model_score_unrounded")
        row["experiment_config"] = asdict(config)
        details = row["impact_details"]
        details["model_version"] = EXPERIMENT_MODEL_VERSION
        details["experiment"] = details.pop("configuration")
        details["production_default"] = False
        details["limitations"] = "Uncalibrated shadow scenario; no era, opposition, pressure or unrecorded fielding adjustment."
    return result


def experiment_scenarios(*, include_per_format_scales: bool = False) -> list[ExperimentConfig]:
    """One-factor comparisons plus explicitly labelled combination hypotheses.

    This is a predefined sensitivity grid, not an optimizer targeting famous
    players or a requested score distribution. Per-format scale experiments are
    optional to keep quick local checks small; each changes only one scale.
    """
    scenarios = [BASELINE_CONFIG]
    scenarios.extend(replace(BASELINE_CONFIG, name=f"quality_{int(weight * 100)}", quality_weight=weight)
                     for weight in (.85, .75, .9))
    for factor, label in ((.75, "075"), (1.25, "125"), (1.5, "150")):
        scenarios.append(replace(BASELINE_CONFIG, name=f"scales_all_{label}", batting_scale_factor=factor, bowling_scale_factor=factor))
    for skill in ("batting", "bowling"):
        scenarios.append(replace(BASELINE_CONFIG, name=f"scale_{skill}_125", **{f"{skill}_scale_factor": 1.25}))
    for lam, label in ((.08, "008"), (.12, "012"), (.16, "016")):
        scenarios.append(replace(BASELINE_CONFIG, name=f"adaptive_{label}_smooth", bonus_mode="adaptive", bonus_lambda=lam, eligibility="smooth"))
    scenarios.extend([
        replace(BASELINE_CONFIG, name="smooth_evidence_only", eligibility="smooth"),
        replace(BASELINE_CONFIG, name="smooth_discipline_windows", eligibility="smooth", batting_evidence_window=(15, 45), bowling_evidence_window=(20, 60)),
        replace(BASELINE_CONFIG, name="bowling_prior_18", bowling_prior=18),
        replace(BASELINE_CONFIG, name="batting_prior_18", batting_prior=18),
        replace(BASELINE_CONFIG, name="adaptive_012_lower_quality_gate", bonus_mode="adaptive", eligibility="smooth", quality_gate_window=(40, 70)),
        replace(BASELINE_CONFIG, name="adaptive_012_broad_quality_gate", bonus_mode="adaptive", eligibility="smooth", quality_gate_window=(30, 70)),
        replace(BASELINE_CONFIG, name="adaptive_008_available_weighted", bonus_mode="adaptive", eligibility="smooth", bonus_lambda=.08, missing_metric_policy="available_weighted"),
        replace(BASELINE_CONFIG, name="adaptive_012_available_weighted", bonus_mode="adaptive", eligibility="smooth", bonus_lambda=.12, missing_metric_policy="available_weighted"),
    ])
    if include_per_format_scales:
        for fmt in FORMATS:
            for skill in ("batting", "bowling"):
                for factor, label in ((.75, "075"), (1.25, "125"), (1.5, "150")):
                    scenarios.append(replace(BASELINE_CONFIG, name=f"scale_{fmt.lower()}_{skill}_{label}", scale_overrides=((fmt, skill, factor),)))
    return scenarios
