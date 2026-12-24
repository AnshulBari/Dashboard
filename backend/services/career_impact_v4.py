"""Versioned Career Impact v4 adapter; parameter selection is explicit.

The shared engine has no public-version or deployment responsibilities. This
adapter labels a selected, validated adaptive configuration, while the frozen
v3 scorer remains available for reproducible comparison and rollback audits.
"""
from __future__ import annotations

from dataclasses import replace

from backend.services.career_impact_model import CareerImpactConfig, score_model_rows, smoothstep

CAREER_V4_MODEL_VERSION = "career-impact-v4"

# Selected after the frozen population/sensitivity audit. Quality/contribution
# weighting and output scales stay fixed; this release repairs fusion/evidence.
# The gate starts below reference quality because a useful second discipline
# with substantive output is not required to match a specialist's reference.
DEFAULT_CAREER_V4_CONFIG = CareerImpactConfig(
    name=CAREER_V4_MODEL_VERSION, quality_weight=.8,
    bonus_mode="adaptive", bonus_lambda=.12, quality_gate_window=(30, 70),
    contribution_gate_window=(20, 60), eligibility="smooth",
    batting_evidence_window=(15, 60), bowling_evidence_window=(15, 60),
    missing_metric_policy="strict",
)


def v4_config_from_scenario(config: CareerImpactConfig) -> CareerImpactConfig:
    """Require the validated model family and strict published-data policy.

    No lambda or quality-gate choice is silently selected here. Calibration
    chooses that configuration before the public dispatcher is switched.
    """
    if config.bonus_mode != "adaptive" or config.eligibility != "smooth":
        raise ValueError("Career v4 requires symmetric adaptive fusion and smooth discipline ceilings")
    if config.missing_metric_policy != "strict":
        raise ValueError("Partial-metric sensitivity experiments are not eligible for production v4")
    return replace(config, name=CAREER_V4_MODEL_VERSION)


def _status(progress: float) -> str:
    return "limited" if progress < .25 else "developing" if progress < 1 else "established"


def score_career_v4_population(rows: list[dict], config: CareerImpactConfig = DEFAULT_CAREER_V4_CONFIG) -> list[dict]:
    """Mutate/return rows using one explicitly selected v4 configuration.

    The historic n<30 provisional badge is retained as metadata. It no longer
    selects an abrupt final-score ceiling. Continuous evidence progression is
    disclosed independently for each discipline and gates the shared bonus.
    """
    selected = v4_config_from_scenario(config)
    scored = score_model_rows(rows, selected)
    for original, row in zip(rows, scored):
        exact_score = row.pop("model_score_unrounded")
        details = row["impact_details"]
        details["model_version"] = CAREER_V4_MODEL_VERSION
        details["recent_form_scope"] = None
        details["unrounded_score"] = exact_score
        details["description"] = (
            "Format-relative career quality and cumulative contribution, with symmetric recognition "
            "of substantive batting and bowling. Recent form is excluded."
        )
        details["limitations"] = (
            "Crease rating from available career summaries; not an ICC rating. "
            "No era, opposition, pressure or unrecorded fielding adjustment. "
            "Reference points and fusion parameters are design choices, not a statistically proven optimum."
        )
        sustained = details["sustained"]
        bat, bowl = sustained["batting"], sustained["bowling"]
        parts = [part for part in (bat, bowl) if part is not None]
        primary_skill = details["primary_discipline"]
        for part in parts:
            part["evidence_status"] = _status(part["evidence_progress"])
        primary = bat if primary_skill == "batting" else bowl if primary_skill == "bowling" else None
        details["evidence_status"] = primary["evidence_status"] if primary else "unrated"
        quality_gate = contribution_gate = evidence_gate = 0.0
        if len(parts) == 2:
            quality_gate = smoothstep(min(p["quality_score"] for p in parts), selected.quality_gate_window)
            contribution_gate = smoothstep(min(p["contribution_score"] for p in parts), selected.contribution_gate_window)
            evidence_gate = min(p["evidence_progress"] for p in parts)
        # The displayed component values are rounded; the score and engine gate
        # were calculated at full precision. These fields explain the rule.
        details["fusion"] = {
            "rule": "symmetric_adaptive_headroom",
            "formula": "P + H * (1 - exp(-lambda * S * g / H)); H=100-P; P=100 gives 100",
            "lambda": selected.bonus_lambda,
            "gate_formula": "smooth(min(Qb,Qw)) * smooth(min(Vb,Vw)) * min(Eb,Ew)",
            "quality_gate_window": list(selected.quality_gate_window),
            "contribution_gate_window": list(selected.contribution_gate_window),
            "quality_gate": round(quality_gate, 6),
            "contribution_gate": round(contribution_gate, 6),
            "evidence_gate": round(evidence_gate, 6),
            "primary_protection": True, "secondary_skill_missing_is_zero": False,
        }
        details["evidence"] = {
            "rule": "per_discipline_smooth_ceiling",
            "ceiling_formula": "79.9 + 20.1 * smoothstep(effective_innings, window)",
            "batting_window": list(selected.batting_evidence_window),
            "bowling_window": list(selected.bowling_evidence_window),
            "provisional_badge_threshold": 30,
            "provisional_badge_changes_score": False,
            "confidence_priors": {"batting": selected.batting_prior, "bowling": selected.bowling_prior},
        }
        original.update(row)
    return rows
