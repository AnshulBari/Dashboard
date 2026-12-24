"""Shadow hypotheses must not silently change or mutate production ratings."""
from copy import deepcopy
from dataclasses import asdict, replace
import math
import random

import pytest

from backend.services import player_impact as production
from backend.services.impact_experiments import (
    BASELINE_CONFIG, EXPERIMENT_MODEL_VERSION, EXPOSURE_REFERENCES, ExperimentConfig,
    experiment_scenarios, fuse_disciplines, score_experiment, smoothstep,
)


def batter(**kwargs):
    return {"id": "anonymous", "format": "ODI", "batting_innings": 200,
            "runs": 10000, "balls_faced": 11000, "not_outs": 20, **kwargs}


def bowler(**kwargs):
    return {"id": "anonymous", "format": "ODI", "bowling_innings": 200,
            "wickets": 320, "balls_bowled": 11000, "runs_conceded": 8000, **kwargs}


def allrounder(**kwargs):
    return {**batter(), **bowler(), **kwargs}


def adaptive(**kwargs):
    return replace(BASELINE_CONFIG, name="test_adaptive", bonus_mode="adaptive", eligibility="smooth", **kwargs)


def component(score, *, quality=90, contribution=90, effective=200, provisional=False):
    return {"score": score, "quality_score": quality, "contribution_score": contribution,
            "effective_innings": effective, "provisional": provisional}


def result(row, config=None):
    return score_experiment([row], config or adaptive())[0]


def test_baseline_delegates_exactly_to_current_v3_without_mutating_input():
    rows = [batter(), bowler(), allrounder(), batter(batting_innings=29),
            {"id": "missing", "format": "Test"}, bowler(wickets=0), batter(runs=0)]
    original = deepcopy(rows)
    expected = production.score_career_v3_population(deepcopy(rows))
    baseline = score_experiment(rows)
    assert rows == original
    for wanted, actual in zip(expected, baseline):
        assert actual["impact_score"] == wanted["impact_score"]
        assert actual["impact_details"] == wanted["impact_details"]
        assert actual["impact_score"] == (round(actual["experiment_score_unrounded"], 2)
                                           if actual["experiment_score_unrounded"] is not None else None)


def test_baseline_and_candidate_outputs_do_not_alias_input_nested_objects():
    row = allrounder(custom={"source": ["retained"]})
    for config in (BASELINE_CONFIG, adaptive()):
        scored = result(row, config)
        scored["custom"]["source"].append("changed")
        assert row["custom"] == {"source": ["retained"]}


def test_baseline_is_frozen_even_when_the_public_dispatcher_changes(monkeypatch):
    expected = production.score_career_v3_population([batter()])[0]
    def changed_dispatch(*_args, **_kwargs):
        raise AssertionError("The frozen baseline must not call public model dispatch")
    monkeypatch.setattr(production, "score_population", changed_dispatch)
    actual = score_experiment([batter()])[0]
    assert actual["impact_score"] == expected["impact_score"]
    assert actual["impact_details"]["model_version"] == "career-impact-v3"


def test_v4_adapter_is_explicit_matches_the_selected_shadow_and_does_not_change_default():
    from backend.services.career_impact_v4 import score_career_v4_population
    config = adaptive(quality_gate_window=(30, 70))
    original_version = production.CAREER_MODEL_VERSION
    rows = [batter(), bowler(), allrounder(), batter(balls_faced=None), {"id": "none", "format": "Test"}]
    shadow = score_experiment(rows, config)
    serving = deepcopy(rows)
    assert score_career_v4_population(serving, config) is serving
    for expected, actual in zip(shadow, serving):
        assert actual["impact_score"] == expected["impact_score"]
        assert actual["impact_details"]["unrounded_score"] == expected["experiment_score_unrounded"]
        assert actual["impact_details"]["model_version"] == "career-impact-v4"
        assert "experiment" not in actual["impact_details"]
        assert "production_default" not in actual["impact_details"]
    assert production.CAREER_MODEL_VERSION == original_version


def test_v4_retains_badge_metadata_but_explains_continuous_evidence_and_no_score_cliff():
    from backend.services.career_impact_v4 import score_career_v4_population
    config = adaptive()
    rows = [bowler(bowling_innings=n, wickets=8*n, balls_bowled=30*n, runs_conceded=16*n) for n in (29, 30)]
    score_career_v4_population(rows, config)
    assert rows[0]["impact_details"]["provisional"] is True
    assert rows[1]["impact_details"]["provisional"] is False
    assert rows[1]["impact_score"] - rows[0]["impact_score"] < 1
    evidence = rows[0]["impact_details"]["evidence"]
    assert evidence["provisional_badge_changes_score"] is False
    assert evidence["provisional_badge_threshold"] == 30
    assert "evidence_progress" in rows[0]["impact_details"]["sustained"]["bowling"]


def test_v4_rejects_legacy_or_unapproved_missing_metric_model_families():
    from backend.services.career_impact_v4 import v4_config_from_scenario
    with pytest.raises(ValueError, match="adaptive"):
        v4_config_from_scenario(BASELINE_CONFIG)
    with pytest.raises(ValueError, match="Partial-metric"):
        v4_config_from_scenario(adaptive(missing_metric_policy="available_weighted"))


@pytest.mark.parametrize("fmt", EXPOSURE_REFERENCES)
@pytest.mark.parametrize("row", [batter(), bowler(), allrounder()])
def test_unchanged_quality_components_match_current_transform_before_new_fusion(fmt, row):
    row = {**row, "format": fmt}
    current = production.score_career_v3_population([deepcopy(row)])[0]
    # A changed name does not affect numeric config; a tiny scale change avoids
    # delegation so the independent experiment path is checked against v3.
    config = replace(BASELINE_CONFIG, name="near_baseline", batting_scale_factor=1.00000001)
    changed = result(row, config)
    for skill in ("batting", "bowling"):
        before = current["impact_details"]["sustained"][skill]
        after = changed["impact_details"]["sustained"][skill]
        if before is None:
            assert after is None
        else:
            assert after["raw_score"] == before["raw_score"]
            assert after["quality_score"] == before["quality_score"]
            assert after["effective_innings"] == pytest.approx(before["effective_innings"], abs=.001)


@pytest.mark.parametrize("kwargs", [
    {"quality_weight": -.1}, {"quality_weight": float("nan")}, {"bonus_lambda": 1.1},
    {"batting_scale_factor": 0}, {"bowling_prior": float("inf")},
    {"quality_gate_window": (80, 50)}, {"bowling_evidence_window": (30, 30)},
    {"bonus_mode": "unknown"}, {"eligibility": "unknown"}, {"missing_metric_policy": "invent"},
    {"scale_overrides": (("Test", "batting", 1.2), ("Test", "batting", 1.1))},
    {"scale_overrides": (("FirstClass", "batting", 1.2),)},
])
def test_invalid_calibration_configurations_fail_explicitly(kwargs):
    with pytest.raises(ValueError):
        replace(BASELINE_CONFIG, **kwargs)


def test_per_format_skill_scale_overrides_are_local_and_documented():
    config = replace(BASELINE_CONFIG, name="test_scale", scale_overrides=(("Test", "bowling", 1.5),))
    assert config.output_scale("Test", "bowling") == 225
    assert config.output_scale("Test", "batting") == 5000
    assert config.output_scale("ODI", "bowling") == 100
    assert asdict(config)["scale_overrides"] == (("Test", "bowling", 1.5),)


def test_loaded_configuration_is_deeply_immutable():
    window, overrides = [40, 70], [["Test", "bowling", 1.5]]
    config = replace(BASELINE_CONFIG, name="loaded_config", quality_gate_window=window, scale_overrides=overrides)
    window[0] = 0
    overrides[0][2] = 99
    assert config.quality_gate_window == (40, 70)
    assert config.output_scale("Test", "bowling") == 225


def test_scenario_grid_is_predefined_unique_and_not_a_named_player_fit():
    quick, full = experiment_scenarios(), experiment_scenarios(include_per_format_scales=True)
    assert len(quick) >= 8 and len(full) == len(quick) + 24
    assert quick[0].is_baseline
    assert len({config.name for config in full}) == len(full)
    assert {.75, .8, .85, .9}.issubset({config.quality_weight for config in quick})
    assert {(30, 70), (40, 70), (50, 80)}.issubset({config.quality_gate_window for config in quick})


def test_genuine_two_skill_excellence_gets_more_recognition_than_occasional_skill():
    config = adaptive()
    specialist = fuse_disciplines(component(90), None, config)
    occasional = fuse_disciplines(component(90), component(50, quality=60, contribution=5), config)
    genuine = fuse_disciplines(component(85), component(85), config)
    elite = fuse_disciplines(component(90), component(90), config)
    assert specialist["score_unrounded"] == occasional["score_unrounded"] == 90
    assert genuine["score_unrounded"] > 90
    assert elite["score_unrounded"] > 95
    assert elite["score_unrounded"] > genuine["score_unrounded"]


def test_adaptive_gate_is_symmetric_and_continuous_at_primary_switch():
    config = adaptive()
    a = component(80, quality=85, contribution=20)
    below = component(79.999, quality=85, contribution=100)
    above = component(80.001, quality=85, contribution=100)
    low = fuse_disciplines(a, below, config)["score_unrounded"]
    high = fuse_disciplines(a, above, config)["score_unrounded"]
    assert high >= low
    assert high - low < .01
    assert fuse_disciplines(below, a, config)["score_unrounded"] == low
    # Different evidence between skills must not select a different final cap.
    a = component(79.5, quality=85, contribution=80, effective=28, provisional=True)
    below = component(79.499, quality=85, contribution=80, effective=100)
    above = {**below, "score": 79.501}
    assert fuse_disciplines(a, above, config)["score_unrounded"] >= fuse_disciplines(a, below, config)["score_unrounded"]


def test_legacy_primary_switch_defect_remains_visible_in_baseline_comparator():
    a = component(80, quality=85, contribution=20)
    below = component(79.999, quality=85, contribution=100)
    above = {**below, "score": 80.001}
    assert fuse_disciplines(a, below, BASELINE_CONFIG)["score_unrounded"] > fuse_disciplines(a, above, BASELINE_CONFIG)["score_unrounded"]


def test_adaptive_monotonicity_symmetry_bounds_and_primary_protection_over_component_grid():
    rng = random.Random(20261224)
    config = adaptive()
    for _ in range(400):
        a = component(rng.uniform(0, 100), quality=rng.uniform(0, 100), contribution=rng.uniform(0, 100), effective=rng.uniform(3, 300))
        b = component(rng.uniform(0, 100), quality=rng.uniform(0, 100), contribution=rng.uniform(0, 100), effective=rng.uniform(3, 300))
        score = fuse_disciplines(a, b, config)["score_unrounded"]
        assert max(a["score"], b["score"]) <= score <= 100
        assert score == fuse_disciplines(b, a, config)["score_unrounded"]
        for field in ("score", "quality_score", "contribution_score"):
            better = {**b, field: min(100, b[field] + .01)}
            assert fuse_disciplines(a, better, config)["score_unrounded"] >= score - 1e-12
        assert fuse_disciplines(a, {**b, "effective_innings": b["effective_innings"] + .1}, config)["score_unrounded"] >= score - 1e-12


def test_weak_but_long_secondary_evidence_cannot_unlock_a_separate_final_cap():
    primary = component(79, effective=20, provisional=True)
    weak_short = component(10, quality=10, contribution=5, effective=3, provisional=True)
    weak_long = {**weak_short, "effective_innings": 300, "provisional": False}
    assert fuse_disciplines(primary, weak_short, adaptive())["score_unrounded"] == 79
    assert fuse_disciplines(primary, weak_long, adaptive())["score_unrounded"] == 79


def test_smooth_evidence_removes_29_to_30_jump_without_gifting_elite_tiny_samples():
    config = adaptive()
    def sample(n):
        return bowler(bowling_innings=n, wickets=8 * n, balls_bowled=30 * n, runs_conceded=16 * n)
    for n in (3, 5, 10):
        assert result(sample(n), config)["impact_score"] < 80
    values = [result(sample(n), config)["experiment_score_unrounded"] for n in (29, 30, 31)]
    assert values == sorted(values)
    assert values[1] - values[0] < 1
    assert abs((values[1] - values[0]) - (values[2] - values[1])) < .2
    for boundary in (15, 30, 60):
        assert abs(smoothstep(boundary + .000001, (15, 60)) - smoothstep(boundary - .000001, (15, 60))) < .000001


@pytest.mark.parametrize("missing", ["balls_faced", "not_outs"])
def test_strict_candidates_never_interpret_unknown_batting_exposure_as_zero(missing):
    scored = result(batter(**{missing: None}))
    assert scored["impact_score"] is None
    assert scored["impact_details"]["sustained"]["batting"] is None


@pytest.mark.parametrize("missing", ["balls_bowled", "runs_conceded"])
def test_strict_candidates_never_award_a_zero_conceded_bowling_score_for_missing_fields(missing):
    assert result(bowler(**{missing: None}))["impact_score"] is None


def test_partial_metric_policy_labels_assumptions_and_never_invents_missing_rates():
    config = adaptive(missing_metric_policy="available_weighted")
    scored = result(batter(format="Test", balls_faced=None), config)
    part = scored["impact_details"]["sustained"]["batting"]
    assert scored["impact_score"] is not None
    assert part["confidence_basis"] == "assumed_innings"
    assert part["metric_weight_coverage"] == pytest.approx(.9)
    assert part["missing_rate_fields"] == ["strike_rate"]
    assert "strike_rate" not in part["components"]
    assert part["confidence"] < 200 / (200 + 12)
    # This policy is a sensitivity hypothesis, not advertised as conservative:
    # removing an unusually weak strike rate can increase the rating.
    weak_rate = batter(format="Test", balls_faced=100000)
    assert result({**weak_rate, "balls_faced": None}, config)["impact_score"] > result(weak_rate, config)["impact_score"]


def test_partial_bowling_needs_real_observed_rates_and_retains_zero_output_as_zero():
    config = adaptive(missing_metric_policy="available_weighted")
    no_rates = bowler(balls_bowled=None, runs_conceded=None)
    assert result(no_rates, config)["impact_score"] is None
    assert result({**no_rates, "wickets": 0}, config)["impact_score"] == 0
    one_rate = result(bowler(balls_bowled=None), config)["impact_details"]["sustained"]["bowling"]
    assert one_rate["metric_weight_coverage"] == .45
    assert set(one_rate["components"]) == {"bowling_average"}


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -1, True])
def test_missing_metric_experiment_does_not_ignore_invalid_present_counts(invalid):
    config = adaptive(missing_metric_policy="available_weighted")
    assert result(bowler(runs_conceded=invalid), config)["impact_score"] is None


def test_candidates_are_labelled_shadow_and_retain_unrounded_fusion_values():
    row = result(allrounder())
    assert row["impact_details"]["model_version"] == EXPERIMENT_MODEL_VERSION
    assert row["impact_details"]["production_default"] is False
    assert row["impact_score"] == round(row["experiment_score_unrounded"], 2)
    assert row["impact_details"]["sustained"]["support_bonus"] > 0
