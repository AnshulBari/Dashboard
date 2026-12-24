"""Public version dispatch, rollback and unchanged period ratings."""
from copy import deepcopy

import pytest

from backend.services.career_impact_v4 import DEFAULT_CAREER_V4_CONFIG
from backend.services.impact_experiments import experiment_scenarios, score_experiment
from backend.services.player_impact import impact_model_version, score_career_v3_population, score_population
from backend.services import player_statistics


def samples():
    return [{"id": f"p-{fmt}", "format": fmt, "name": "Anonymous", "role": "allrounder",
             "batting_innings": 200, "runs": 8000, "balls_faced": 10000, "not_outs": 20,
             "bowling_innings": 160, "wickets": 200, "balls_bowled": 8000, "runs_conceded": 6000}
            for fmt in ("Test", "ODI", "T20I", "T20")]


def test_public_v4_matches_the_selected_frozen_population_scenario(monkeypatch):
    monkeypatch.delenv("CREASE_CAREER_IMPACT_MODEL", raising=False)
    selected = next(c for c in experiment_scenarios() if c.name == "adaptive_012_broad_quality_gate")
    expected = score_experiment(samples(), selected)
    actual = score_population(samples(), context="career")
    assert impact_model_version("career") == "career-impact-v4"
    assert DEFAULT_CAREER_V4_CONFIG.quality_weight == .8
    for shadow, live in zip(expected, actual):
        assert live["impact_score"] == shadow["impact_score"]
        assert live["impact_details"]["model_version"] == "career-impact-v4"
        assert live["impact_details"]["unrounded_score"] == shadow["experiment_score_unrounded"]
        assert live["impact_details"]["recent_form_scope"] is None


def test_rollback_returns_exact_frozen_v3_scores_and_metadata(monkeypatch):
    expected = score_career_v3_population(samples())
    monkeypatch.setenv("CREASE_CAREER_IMPACT_MODEL", "v3")
    assert impact_model_version("career") == "career-impact-v3"
    assert score_population(samples(), context="career") == expected
    monkeypatch.setenv("CREASE_CAREER_IMPACT_MODEL", "unknown")
    with pytest.raises(ValueError):
        score_population(samples(), context="career")


@pytest.mark.parametrize("context", ["recent", "season"])
def test_career_rollout_does_not_change_recent_or_ipl_season_scores(monkeypatch, context):
    monkeypatch.setenv("CREASE_CAREER_IMPACT_MODEL", "v3")
    old = score_population(samples(), context=context)
    monkeypatch.setenv("CREASE_CAREER_IMPACT_MODEL", "v4")
    assert score_population(samples(), context=context) == old
    assert impact_model_version(context) == ("recent-impact-v3" if context == "recent" else "scorecard-impact-v2")


def test_role_labels_and_names_do_not_change_the_rating():
    original = samples()
    changed = deepcopy(original)
    for row in changed:
        row.update(name="Different name", role="bowler", country="Different country")
    old, new = score_population(original, context="career"), score_population(changed, context="career")
    assert [r["impact_score"] for r in new] == [r["impact_score"] for r in old]


def test_runtime_model_switch_cannot_reuse_a_warm_old_population(monkeypatch):
    from types import SimpleNamespace
    calls = []
    db = SimpleNamespace(get_bind=lambda: "rollout-model-test")
    monkeypatch.setattr(player_statistics, "_build_population", lambda *_: calls.append(impact_model_version("career")) or [{"id": "p", "model": calls[-1]}])
    player_statistics.clear_population_cache()
    monkeypatch.setenv("CREASE_CAREER_IMPACT_MODEL", "v3")
    assert player_statistics.player_population(db, "Test")[0]["model"] == "career-impact-v3"
    monkeypatch.setenv("CREASE_CAREER_IMPACT_MODEL", "v4")
    assert player_statistics.player_population(db, "Test")[0]["model"] == "career-impact-v4"
    assert calls == ["career-impact-v3", "career-impact-v4"]
    player_statistics.clear_population_cache()
