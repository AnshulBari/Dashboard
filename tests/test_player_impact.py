"""Behavioral checks for aggregate-based recent, season and career impact."""

from copy import deepcopy
import math

import pytest

from backend.services.player_impact import score_population


def batter(player="batter", fmt="ODI", innings=30, runs=1500, balls=1500, not_outs=3):
    return {"id": player, "format": fmt, "batting_innings": innings, "runs": runs,
            "balls_faced": balls, "not_outs": not_outs}


def bowler(player="bowler", fmt="ODI", innings=30, wickets=60, balls=1600, conceded=1300):
    return {"id": player, "format": fmt, "bowling_innings": innings,
            "wickets": wickets, "balls_bowled": balls, "runs_conceded": conceded}


def rated(row, context="recent"):
    return score_population([deepcopy(row)], context)[0]


def test_no_data_and_debut_do_not_receive_a_free_average_score():
    missing = rated({"id": "none", "format": "ODI"})
    debut = rated(batter(innings=1, runs=150, balls=120, not_outs=1))
    assert missing["impact_score"] is None
    assert debut["impact_score"] is None
    assert debut["impact_details"]["eligible"] is False
    assert debut["impact_details"]["reason"]


def test_sustained_evidence_outranks_tiny_exceptional_sample():
    tiny = rated(batter(innings=3, runs=300, balls=180, not_outs=1))
    established = rated(batter(innings=30, runs=1500, balls=1500))
    assert tiny["impact_score"] < established["impact_score"]
    assert tiny["impact_details"]["sustained"]["batting"]["confidence"] < .34


def test_batting_output_and_scoring_efficiency_are_meaningful():
    good = rated(batter())
    fewer_runs = rated(batter(runs=900))
    slower = rated(batter(balls=2100))
    assert good["impact_score"] > fewer_runs["impact_score"]
    assert good["impact_score"] > slower["impact_score"]


def test_bowling_rewards_wickets_and_economy_with_actual_exposure():
    good = rated(bowler())
    fewer_wickets = rated(bowler(wickets=30))
    expensive = rated(bowler(conceded=1900))
    cameo = rated(bowler(innings=8, wickets=8, balls=24, conceded=12))
    assert good["impact_score"] > fewer_wickets["impact_score"]
    assert good["impact_score"] > expensive["impact_score"]
    assert cameo["impact_score"] is None


def test_secondary_discipline_adds_a_bonus_instead_of_penalizing_allrounder():
    batting = batter()
    allrounder = {**batting, **{k: v for k, v in bowler(wickets=20).items() if k not in {"id", "format"}}}
    bat_score = rated(batting)["impact_score"]
    combined = rated(allrounder)
    assert combined["impact_score"] >= bat_score
    assert combined["impact_details"]["sustained"]["support_bonus"] > 0
    assert combined["impact_details"]["batting_score"] is not None
    assert combined["impact_details"]["bowling_score"] is not None


def test_recent_and_career_use_their_own_period_statistics():
    career = batter(innings=200, runs=10000, balls=11000, not_outs=25)
    recent = batter(innings=20, runs=500, balls=600, not_outs=2)
    career.update({f"recent_{key}": value for key, value in recent.items() if key not in {"id", "format"}})
    career_result = rated(career, "career")
    recent_result = rated(recent, "recent")
    assert career_result["impact_score"] != recent_result["impact_score"]
    assert career_result["impact_details"]["context"] == "career"
    assert recent_result["impact_details"]["context"] == "recent"
    assert career_result["impact_details"]["recent_form_scope"] is None
    assert career_result["impact_details"]["recent_form"] is None


def test_recent_form_has_bounded_influence_and_does_not_replace_period_output():
    base = batter()
    improved = deepcopy(base)
    improved.update({"recent_batting_innings": 10, "recent_runs": 750,
                     "recent_balls_faced": 600, "recent_not_outs": 1})
    result = rated(improved)
    details = result["impact_details"]
    expected = .85 * details["sustained"]["score"] + .15 * details["recent_form"]["score"]
    assert result["impact_score"] == pytest.approx(expected, abs=.006)
    assert details["weights"] == {"sustained": .85, "recent_form": .15}
    assert abs(result["impact_score"] - rated(base)["impact_score"]) <= 15
    assert details["recent_form_scope"] == "last_90_days"


def test_retired_player_without_recent_data_keeps_career_rating():
    result = rated(batter(), "career")
    assert result["impact_score"] is not None
    assert result["impact_details"]["weights"] == {"sustained": 1, "recent_form": 0}
    assert result["impact_details"]["recent_form"] is None


def test_formats_are_scored_independently_and_order_does_not_matter():
    test_player = batter(fmt="Test")
    odi_players = [batter(str(i), innings=15, runs=1500 + i, balls=800) for i in range(8)]
    alone = rated(test_player)
    population = [deepcopy(test_player), *odi_players]
    result = score_population(population)
    assert result is population
    assert result[0]["impact_score"] == alone["impact_score"]
    reverse = score_population(deepcopy(list(reversed(population))))
    assert {r["id"]: r["impact_score"] for r in result} == {r["id"]: r["impact_score"] for r in reverse}


def test_format_efficiency_benchmarks_distinguish_test_and_t20_scoring():
    slow_t20 = rated(batter(fmt="T20I", innings=40, runs=1200, balls=1500, not_outs=4))
    test = rated(batter(fmt="Test", innings=40, runs=1200, balls=1500, not_outs=4))
    assert test["impact_details"]["sustained"]["batting"]["components"]["strike_rate"]["score"] > (
        slow_t20["impact_details"]["sustained"]["batting"]["components"]["strike_rate"]["score"])


def test_not_outs_and_invalid_numbers_cannot_create_infinite_scores():
    for row in (
        batter(not_outs=1000), batter(runs=math.inf), batter(balls=-2),
        {**bowler(), "wickets": math.nan}, {"format": "Unknown", "id": "u"},
    ):
        result = rated(row)
        score = result["impact_score"]
        assert score is None or (math.isfinite(score) and 0 <= score <= 100)


def test_season_scope_ignores_a_recent_slice():
    row = batter()
    row.update({"recent_batting_innings": 30, "recent_runs": 50,
                "recent_balls_faced": 2000})
    result = rated(row, "season")
    assert result["impact_details"]["weights"] == {"sustained": 1, "recent_form": 0}


def test_invalid_context_is_rejected():
    with pytest.raises(ValueError):
        score_population([], "mystery")
