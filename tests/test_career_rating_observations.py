"""Score changes are unexpected only with verified identical scoring inputs."""
from copy import deepcopy
import json

import pytest

from backend.services.career_health import compare_rating_observations


def observation(**changes):
    row = {"subject": "private-subject-id", "scope": "ODI", "context": "career",
           "model_version": "career-impact-v4", "facts_verified": True,
           "facts_fingerprint": "a" * 64, "score": 84.35}
    row.update(changes)
    return row


def test_verified_same_facts_model_and_score_are_stable_without_leaking_subjects():
    before = observation()
    result = compare_rating_observations([before], [deepcopy(before)])
    assert result["observations_compared"] == 1
    assert result["counts"] == {"stable_score": 1}
    assert result["unexpected_changes"] == 0
    assert before["subject"] not in json.dumps(result)
    assert before["facts_fingerprint"] not in json.dumps(result)


def test_actual_score_change_is_unexpected_only_with_identical_verified_facts():
    result = compare_rating_observations([observation()], [observation(score=85)])
    assert result["counts"] == {"unexpected_score_drift": 1}
    assert result["unexpected_changes"] == 1


def test_presentation_eligibility_rollout_is_not_falsely_reported_as_scoring_drift():
    result = compare_rating_observations([observation()], [observation(score=None, eligibility_version="published-primary-v1")])
    assert result["counts"] == {"eligibility_policy_changed": 1}
    assert result["unexpected_changes"] == 0


def test_source_change_and_model_rollout_are_not_unexpected_score_changes():
    old = [observation(), observation(subject="other", scope="Test")]
    new = [observation(score=90, facts_fingerprint="b" * 64),
           observation(subject="other", scope="Test", score=87, model_version="career-impact-v3")]
    result = compare_rating_observations(old, new)
    assert result["counts"] == {"methodology_changed": 1, "source_data_changed": 1}
    assert result["unexpected_changes"] == 0


@pytest.mark.parametrize("change", [
    {"facts_verified": False}, {"facts_fingerprint": None},
    {"facts_fingerprint": "global catalog revision"}, {"model_version": None},
])
def test_ordinary_public_responses_cannot_establish_same_scored_inputs(change):
    result = compare_rating_observations([observation()], [observation(score=90, **change)])
    assert result["counts"] == {"insufficient_evidence": 1}
    assert result["unexpected_changes"] == 0


def test_missing_score_field_cannot_be_mistaken_for_a_changed_eligibility_status():
    incomplete = observation()
    incomplete.pop("score")
    result = compare_rating_observations([observation()], [incomplete])
    assert result["counts"] == {"insufficient_evidence": 1}


def test_explicit_unrated_status_change_needs_identical_verified_facts():
    result = compare_rating_observations([observation(score=None)], [observation()])
    assert result["counts"] == {"unexpected_eligibility_drift": 1}
    assert result["unexpected_changes"] == 1
    assert compare_rating_observations([observation(score=None)], [observation(score=None)])["counts"] == {"stable_unrated": 1}


@pytest.mark.parametrize("invalid", [True, "90", -1, 101, float("nan"), float("inf")])
def test_invalid_scores_are_separate_from_rating_drift(invalid):
    result = compare_rating_observations([observation()], [observation(score=invalid)])
    assert result["counts"] == {"invalid_observation": 1}
    assert result["unexpected_changes"] == 0


def test_public_two_decimal_precision_ignores_subprecision_changes():
    result = compare_rating_observations([observation(score=84.351)], [observation(score=84.352)])
    assert result["counts"] == {"stable_score": 1}


def test_period_scores_cannot_use_the_career_only_drift_rules():
    before = observation(context="recent", model_version="impact-v2")
    after = observation(context="recent", model_version="impact-v2", score=90)
    result = compare_rating_observations([before], [after])
    assert result["counts"] == {"unsupported_context": 1}


def test_new_missing_and_format_changes_are_counted_as_observations_not_score_drift():
    result = compare_rating_observations([observation()], [observation(scope="Test", score=90)])
    assert result["observations_compared"] == 0
    assert result["counts"] == {"missing_observation": 1, "new_observation": 1}
    assert result["unexpected_changes"] == 0


def test_duplicate_or_incomplete_keys_are_rejected_without_echoing_private_values():
    with pytest.raises(ValueError, match="unique subject/scope/context") as exc:
        compare_rating_observations([observation(), observation()], [])
    assert "private-subject-id" not in str(exc.value)
    with pytest.raises(ValueError):
        compare_rating_observations([observation(scope=None)], [])
