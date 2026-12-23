"""Behavioral checks for a career score based on quality and career contribution.

The examples represent anonymous rate profiles. They intentionally do not assign
target scores to named players or reproduce the model's numeric implementation.
"""

from copy import deepcopy

import pytest

from backend.services.player_impact import score_population


def batter(*, innings=200, runs=10400, balls=11000, not_outs=25, fmt="ODI"):
    return {"id": "batter", "format": fmt, "batting_innings": innings,
            "runs": runs, "balls_faced": balls, "not_outs": not_outs}


def bowler(*, innings=200, wickets=350, balls=11000, conceded=8000, fmt="ODI"):
    return {"id": "bowler", "format": fmt, "bowling_innings": innings,
            "wickets": wickets, "balls_bowled": balls, "runs_conceded": conceded}


def rated(row):
    return score_population([deepcopy(row)], context="career")[0]


@pytest.mark.parametrize("row", [batter(), bowler()])
def test_sustained_elite_batting_and_bowling_can_reach_the_elite_band(row):
    score = rated(row)["impact_score"]
    assert 80 <= score < 100


@pytest.mark.parametrize("row", [
    batter(innings=120, runs=3600, balls=4091, not_outs=17),
    bowler(innings=120, wickets=180, balls=7020, conceded=6120),
])
def test_ordinary_established_performance_does_not_become_elite(row):
    assert 45 <= rated(row)["impact_score"] < 75


@pytest.mark.parametrize("short,long", [
    (batter(innings=40, runs=2000, balls=2100, not_outs=5),
     batter(innings=200, runs=10000, balls=10500, not_outs=25)),
    (bowler(innings=40, wickets=60, balls=2000, conceded=1700),
     bowler(innings=200, wickets=300, balls=10000, conceded=8500)),
])
def test_same_quality_over_a_longer_career_earns_more_impact(short, long):
    assert rated(long)["impact_score"] > rated(short)["impact_score"]


@pytest.mark.parametrize("recent", [
    {"recent_batting_innings": 25, "recent_runs": 2000,
     "recent_balls_faced": 1500, "recent_not_outs": 5},
    {"recent_batting_innings": 25, "recent_runs": 100,
     "recent_balls_faced": 1000, "recent_not_outs": 0},
    {"recent_bowling_innings": 25, "recent_wickets": 60,
     "recent_balls_bowled": 1000, "recent_runs_conceded": 700},
])
def test_recent_form_does_not_rewrite_a_career_with_unchanged_totals(recent):
    original = batter()
    result = rated({**original, **recent})
    assert result["impact_score"] == rated(original)["impact_score"]
    assert result["impact_details"]["weights"]["recent_form"] == 0


def test_career_batting_rewards_average_and_run_production():
    good = rated(batter())["impact_score"]
    fewer_runs = rated(batter(runs=7000))["impact_score"]
    fewer_dismissals = rated(batter(not_outs=45))["impact_score"]
    assert fewer_runs < good < fewer_dismissals


def test_career_bowling_rewards_wickets_cost_and_strike_efficiency():
    good = rated(bowler())["impact_score"]
    fewer_wickets = rated(bowler(wickets=220))["impact_score"]
    expensive = rated(bowler(conceded=11000))["impact_score"]
    # Same wicket total and economy, but fewer deliveries/runs per wicket.
    more_penetrative = rated(bowler(balls=8800, conceded=6400))["impact_score"]
    assert good > fewer_wickets
    assert good > expensive
    assert more_penetrative > good


def test_specialists_are_not_penalized_for_a_weak_secondary_discipline():
    bat = batter()
    with_part_time_bowling = {**bat, "bowling_innings": 20, "wickets": 0,
                             "balls_bowled": 120, "runs_conceded": 240}
    bowl = bowler()
    with_tail_end_batting = {**bowl, "batting_innings": 150, "runs": 300,
                            "balls_faced": 700, "not_outs": 25}
    assert rated(with_part_time_bowling)["impact_score"] >= rated(bat)["impact_score"]
    assert rated(with_tail_end_batting)["impact_score"] >= rated(bowl)["impact_score"]


def test_substantive_second_discipline_adds_value_without_double_counting_career_totals():
    bat = batter(innings=200, runs=8000, balls=8000, not_outs=10)
    allrounder = {**bat, "bowling_innings": 160, "wickets": 200,
                 "balls_bowled": 9600, "runs_conceded": 8000}
    assert rated(allrounder)["impact_score"] > rated(bat)["impact_score"]
    assert rated(allrounder)["impact_score"] <= 100


@pytest.mark.parametrize("innings", [3, 5, 19, 29])
def test_very_short_exceptional_samples_do_not_receive_sustained_elite_status(innings):
    bat = batter(innings=innings, runs=innings * 200, balls=innings * 100,
                 not_outs=innings - 1)
    bowl = bowler(innings=innings, wickets=innings * 8, balls=innings * 30,
                  conceded=innings * 16)
    assert rated(bat)["impact_score"] < 80
    assert rated(bowl)["impact_score"] < 80


@pytest.mark.parametrize("innings", [30, 60])
def test_elite_rates_can_clear_the_provisional_boundary_with_sustained_evidence(innings):
    row = bowler(innings=innings, wickets=innings * 8, balls=innings * 30,
                 conceded=innings * 16)
    assert rated(row)["impact_score"] >= 80


def test_missing_and_insufficient_data_are_distinct_from_zero_wickets():
    assert rated({"id": "none", "format": "ODI"})["impact_score"] is None
    assert rated(bowler(innings=1, wickets=5, balls=60, conceded=20))["impact_score"] is None
    assert rated(bowler(wickets=0))["impact_score"] == 0
    assert rated(batter(runs=0))["impact_score"] == 0


def test_fixed_career_anchors_are_independent_of_names_order_and_cohort_membership():
    base = batter()
    unrelated = [{**batter(runs=4000 + index * 100, balls=9000), "id": f"peer-{index}"}
                 for index in range(10)]
    alone = rated(base)["impact_score"]
    population = score_population([deepcopy(base), *unrelated], context="career")
    assert population[0]["impact_score"] == alone
    renamed = {**base, "id": "another-id", "name": "Anonymous Example"}
    assert rated(renamed)["impact_score"] == alone


def test_scoring_rates_are_evaluated_in_their_own_format():
    scores = {fmt: rated(batter(fmt=fmt, runs=6000, balls=10000, not_outs=20))["impact_score"]
              for fmt in ("Test", "ODI", "T20I")}
    assert scores["Test"] > scores["ODI"] > scores["T20I"]
