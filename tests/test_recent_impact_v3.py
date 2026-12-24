"""Recent form measures quality changes, not loss of sample size."""
from copy import deepcopy

import pytest

from backend.services.player_impact import impact_model_version, score_population, score_recent_v2_population


def batter(fmt="ODI", innings=30, runs=1500, balls=1500):
    return {"id": "anonymous", "format": fmt, "batting_innings": innings,
            "runs": runs, "balls_faced": balls, "not_outs": 0}


def rate(row, context="recent"):
    return score_population([deepcopy(row)], context=context)[0]


@pytest.mark.parametrize("fmt", ["Test", "ODI", "T20I"])
@pytest.mark.parametrize("innings", [3, 6, 10])
def test_identical_recent_quality_is_exactly_neutral_despite_smaller_sample(fmt, innings):
    base = batter(fmt)
    recent = {**base, "recent_batting_innings": innings, "recent_runs": 50 * innings,
              "recent_balls_faced": 50 * innings, "recent_not_outs": 0}
    baseline, result = rate(base), rate(recent)
    assert result["impact_score"] == baseline["impact_score"]
    assert result["impact_details"]["model_version"] == "recent-impact-v3"
    old = score_recent_v2_population([deepcopy(recent)])[0]
    assert old["impact_score"] < baseline["impact_score"]


def test_better_recent_batting_with_three_innings_is_not_a_negative_form_adjustment():
    base = batter()
    improved = {**base, "recent_batting_innings": 3, "recent_runs": 225,
                "recent_balls_faced": 135, "recent_not_outs": 0}
    baseline, result = rate(base), rate(improved)
    assert result["impact_score"] > baseline["impact_score"]
    assert score_recent_v2_population([deepcopy(improved)])[0]["impact_score"] < baseline["impact_score"]
    form = result["impact_details"]["recent_form"]
    assert form["batting"]["raw_quality_change"] > 0
    assert form["method"] == "quality_projection_at_18_month_confidence"


def test_a_missing_recent_second_skill_does_not_erase_its_sustained_contribution():
    base = {**batter(), "bowling_innings": 30, "wickets": 50, "balls_bowled": 1500, "runs_conceded": 1200}
    recent = {**base, "recent_batting_innings": 3, "recent_runs": 150, "recent_balls_faced": 150,
              "recent_not_outs": 0, "recent_bowling_innings": 0, "recent_wickets": 0,
              "recent_balls_bowled": 0, "recent_runs_conceded": 0}
    baseline, result = rate(base), rate(recent)
    assert result["impact_score"] == baseline["impact_score"]
    parts = result["impact_details"]
    assert parts["recent_form"]["bowling"]["score"] == parts["sustained"]["bowling"]["score"]
    assert parts["recent_form"]["bowling"]["recent_available"] is False


def test_same_quality_uses_full_period_benchmarks_when_the_recent_cohort_improves():
    target = {**batter(), "recent_batting_innings": 3, "recent_runs": 150, "recent_balls_faced": 150,
              "recent_not_outs": 0}
    peers = [{**batter(), "id": f"peer-{i}", "recent_batting_innings": 5, "recent_runs": 500,
              "recent_balls_faced": 250, "recent_not_outs": 0} for i in range(6)]
    no_form = score_population([batter(), *deepcopy(peers)])[0]
    with_form = score_population([target, *deepcopy(peers)])[0]
    assert with_form["impact_score"] == no_form["impact_score"]


@pytest.mark.parametrize("recent_innings", [0, 1, 2])
def test_ineligible_recent_samples_keep_the_sustained_score(recent_innings):
    base = batter()
    row = {**base, "recent_batting_innings": recent_innings, "recent_runs": 80 * recent_innings,
           "recent_balls_faced": 40 * recent_innings, "recent_not_outs": 0}
    assert rate(row)["impact_score"] == rate(base)["impact_score"]
    assert rate(row)["impact_details"]["weights"] == {"sustained": 1, "recent_form": 0}


def test_worse_form_can_reduce_rating_with_a_bounded_adjustment():
    base = batter()
    row = {**base, "recent_batting_innings": 10, "recent_runs": 50,
           "recent_balls_faced": 400, "recent_not_outs": 0}
    old, new = rate(base)["impact_score"], rate(row)["impact_score"]
    assert old - 15 <= new < old


def test_zero_wicket_economy_cannot_become_elite_through_recent_form():
    row = {"id": "bowler", "format": "ODI", "bowling_innings": 30, "wickets": 0,
           "balls_bowled": 1500, "runs_conceded": 1500, "recent_bowling_innings": 5,
           "recent_wickets": 0, "recent_balls_bowled": 150, "recent_runs_conceded": 1}
    assert rate(row)["impact_score"] <= 20


def test_recent_rollback_is_exact_and_independent_of_career_and_season(monkeypatch):
    row = {**batter(), "recent_batting_innings": 3, "recent_runs": 150,
           "recent_balls_faced": 150, "recent_not_outs": 0}
    frozen = score_recent_v2_population([deepcopy(row)])[0]
    season, career = rate(row, "season"), rate(row, "career")
    monkeypatch.setenv("CREASE_RECENT_IMPACT_MODEL", "v2")
    assert rate(row) == frozen
    assert impact_model_version("recent") == "scorecard-impact-v2"
    assert rate(row, "season") == season
    assert rate(row, "career") == career
    monkeypatch.setenv("CREASE_RECENT_IMPACT_MODEL", "invalid")
    with pytest.raises(ValueError):
        rate(row)
