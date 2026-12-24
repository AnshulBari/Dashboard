"""Audit denominators, interpolation and format isolation are part of validity."""
from copy import deepcopy

import pytest

from backend.services.impact_evaluation import combine_scope, compare_scores, describe, quantile, summarize


def row(pid="p", fmt="Test", score=80, innings=20, **kwargs):
    return {"id": pid, "audit_person_id": pid, "name": pid, "format": fmt,
            "impact_score": score, "batting_innings": innings, "bowling_innings": 0,
            "audit_full_career": True, "audit_role_group": "batting", **kwargs}


def test_distribution_excludes_unknowns_from_moments_but_preserves_denominator():
    result = describe([{"impact_score": v} for v in (0, 50, 100, None)])
    assert (result["total"], result["rated"], result["unrated"]) == (4, 3, 1)
    assert result["mean"] == 50 and result["median"] == 50
    assert result["percentiles"]["10"] == 10
    assert result["at_least_95"] == 1
    assert sum(result["histogram_width_5"].values()) == 3


def test_empty_and_singleton_percentiles_remain_defined_without_fake_zeroes():
    assert quantile([], .5) is None
    assert quantile([12], .99) == 12
    assert describe([])["mean"] is None
    with pytest.raises(ValueError):
        describe([{"impact_score": 101}])


def test_international_combination_uses_only_observed_rated_international_formats():
    rows = [row(score=80, innings=20), row(fmt="ODI", score=60, innings=10),
            row(fmt="T20I", score=None, innings=100), row(fmt="T20", score=99, innings=500)]
    result, = combine_scope(rows, "International")
    assert result["impact_score"] == pytest.approx(73.33)
    assert result["rated_formats"] == 2 and result["observed_formats"] == 3
    assert combine_scope(rows, "T20")[0]["impact_score"] == 99


def test_all_unrated_career_is_not_converted_to_zero_or_established():
    result, = combine_scope([row(score=None)], "International")
    assert result["impact_score"] is None and result["provisional"] is None


def test_role_labels_and_last_appearance_cohorts_do_not_invent_debut_eras():
    source = row(audit_role_group="bowling", audit_source_last_match_date="1992-01-01",
                 impact_details={"primary_discipline": "batting"})
    result, = combine_scope([source], "International")
    assert result["role"] == "bowling" and result["primary_discipline"] == "batting"
    assert result["last_match_cohort"] == "before_2000"
    assert result["career_debut_era"] == "unknown"
    assert summarize([source])["International"]["career_debut_era_available"] == 0


def test_sensitivity_counts_lost_and_newly_rated_without_zero_imputation():
    before = [row("a", score=None), row("b", score=80), row("c", score=70)]
    after = [row("a", score=60), row("b", score=None), row("c", score=75)]
    result = compare_scores(before, after)["International"]
    assert (result["paired_verified"], result["newly_rated"], result["lost_ratings"]) == (1, 1, 1)
    assert result["mean_delta"] == 5


def test_rounded_hundred_and_exact_hundred_are_distinct():
    result = describe([{"impact_score": 100, "score_unrounded": 99.99999}])
    assert result["rounded_100"] == 1 and result["unrounded_exact_100"] == 0
