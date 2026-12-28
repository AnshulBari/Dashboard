"""Public consumers must retain recent/career context and discipline semantics."""


import pytest

from backend.routes import dashboard, rankings
from backend.services import analytics


def _player(player_id, overall, batting, bowling, *, bat_innings=20, bowl_innings=20):
    return {
        "id": player_id, "name": player_id, "country": "India", "team_name": "India",
        "impact_score": overall, "impact_context": "career", "career_runs": 1000,
        "career_wickets": 20, "batting_innings": bat_innings,
        "bowling_innings": bowl_innings, "balls_bowled": 600,
        "impact_details": {"formats": [{
            "format": "ODI", "weight": 1.0,
            "batting_score": batting, "bowling_score": bowling,
        }]},
    }


def test_platform_batting_uses_batting_evidence_not_a_bowlers_overall_impact(monkeypatch):
    players = [
        _player("bowling-star", 95, 20, 95),
        _player("batting-star", 85, 85, 20),
        _player("debut", 99, 99, None, bat_innings=1),
    ]
    monkeypatch.setattr(rankings, "player_population", lambda *_args, **_kwargs: players)
    result = rankings.get_platform_rankings(
        format="ODI", category="batting", limit=10, db=object(),
    )
    assert [row["id"] for row in result["rankings"]] == ["batting-star", "bowling-star"]
    assert result["rankings"][0]["rating"] == 85
    assert result["rankings"][1]["impact_score"] == 95
    assert result["impact_context"] == "career"


def test_platform_category_rating_normalizes_only_observed_discipline_weights():
    row = {"impact_score": 90, "impact_details": {"formats": [
        {"weight": .6, "batting_score": 80, "bowling_score": None},
        {"weight": .3, "batting_score": 60, "bowling_score": 70},
        {"weight": .1, "batting_score": None, "bowling_score": None},
    ]}}
    assert rankings._discipline_rating(row, "batting") == pytest.approx(73.333333)
    assert rankings._discipline_rating(row, "bowling") == 70


def test_platform_discipline_rating_preserves_smooth_evidence_and_provisional_status(monkeypatch):
    from backend.services.player_impact import score_population
    from backend.services.player_statistics import _combine

    # V4 preserves the provisional disclosure through the category API while
    # using the continuous discipline ceiling, rather than a 79.9 score cliff.
    source = {"id": "limited-bowler", "name": "Limited Bowler", "format": "Test",
              "bowling_innings": 29, "wickets": 180, "balls_bowled": 4320,
              "runs_conceded": 2160}
    score_population([source], context="career")
    row, = _combine([source], "career", {})
    assert row["impact_details"]["provisional"] is True
    assert 79.9 < row["impact_score"] < 100
    ceiling = source["impact_details"]["sustained"]["bowling"]["evidence_ceiling"]
    assert row["impact_score"] <= ceiling
    assert rankings._discipline_rating(row, "bowling") == pytest.approx(row["impact_score"], abs=.005)

    monkeypatch.setattr(rankings, "player_population", lambda *_args, **_kwargs: [row])
    result = rankings.get_platform_rankings(
        format="Test", category="bowling", limit=10, db=object(),
    )
    rated, = result["rankings"]
    assert rated["rating"] == rated["impact_score"]
    assert rated["impact_details"]["provisional"] is True
    assert rated["rating"] <= ceiling
    assert rated["impact_details"]["model_version"] == "career-impact-v4"


def test_legacy_icc_route_does_not_force_refresh_with_a_query_default(monkeypatch):
    calls = []

    class Service:
        def get_player_rankings(self, **kwargs):
            calls.append(kwargs)
            return {"rankings": [], "cached": True}

        def is_available(self):
            return True

    monkeypatch.setattr(rankings, "_rankings_service", Service())
    result = rankings.get_rankings(format="ODI", category="batting", limit=25,
                                   source="icc", db=object())
    assert result["cached"] is True
    assert calls == [{"format": "ODI", "category": "batting", "force_refresh": False}]


class _DashboardResult:
    def fetchone(self):
        return (10, 12, 30, 8)

    def fetchall(self):
        return []


class _DashboardDB:
    def execute(self, statement, params):
        assert "player_form" not in str(statement)
        return _DashboardResult()


def test_dashboard_summary_requests_recent_full_member_scores(monkeypatch):
    calls = []

    def population(db, scope, **kwargs):
        calls.append((scope, kwargs))
        return [
            {"id": "old-order", "name": "Old", "impact_score": 20},
            {"id": "best", "name": "Best", "impact_score": 90},
            {"id": "unknown", "name": "Unknown", "impact_score": None},
        ]

    monkeypatch.setattr(dashboard, "player_population", population)
    monkeypatch.setattr(dashboard, "recent_coverage_snapshot", lambda *_args: {"status": "unavailable"})
    result = dashboard.dashboard_summary(format="ODI", db=_DashboardDB())
    assert calls == [("ODI", {"recent_only": True, "full_members_only": True})]
    assert [row["id"] for row in result["top_players"]] == ["best", "old-order"]
    assert result["coverage"]["status"] == "unavailable"


def test_career_analytics_uses_new_scores_for_each_observed_format(monkeypatch):
    calls = []

    def query(_conn, sql, _params):
        assert "player_form" not in sql
        return [{"format": "ODI", "runs": 1000}] if "player_batting_stats" in sql else []

    def population(_conn, scope, *, player_id):
        assert player_id == "batter"
        calls.append(scope)
        return [{"id": "batter", "impact_score": 81, "impact_context": "career"}]

    monkeypatch.setattr(analytics, "_query", query)
    monkeypatch.setattr(analytics, "player_population", population)
    result = analytics.player_career(object(), "batter")
    assert calls == ["ODI"]
    assert result["impact"]["ODI"]["impact_score"] == 81
    assert result["impact"]["ODI"]["impact_context"] == "career"


def test_ipl_season_impact_uses_same_model_with_edition_only_context():
    from backend.routes.players import _season_impact_scores
    row = {"id": "batter", "career_runs": 650, "career_wickets": 0,
           "batting_innings": 14, "bowling_innings": 0, "not_outs": 3,
           "balls_faced": 410, "balls_bowled": 0, "runs_conceded": 0}
    _season_impact_scores([row])
    assert row["impact_context"] == "season"
    assert row["impact_details"]["model_version"] == "scorecard-impact-v2"
    assert row["impact_details"]["weights"] == {"sustained": 1, "recent_form": 0}
    assert 0 < row["impact_score"] < 100
