"""Rate leaders need relevant evidence; count/Impact views stay unrestricted."""
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.routes import players as routes
from backend.services.leaderboard_qualification import MIN_BALLS, MIN_RUNS, MIN_WICKETS, qualify_players


def row(**changes):
    return {"id": str(uuid4()), "name": "Qualified Player", "full_name": None,
            "country": "India", "team_name": "India", "role": "allrounder",
            "impact_score": 60, "career_runs": 1000, "batting_innings": 10,
            "balls_faced": 1200, "not_outs": 1, "batting_average": 111.11,
            "strike_rate": 83.33, "career_wickets": 20, "bowling_innings": 10,
            "balls_bowled": 900, "runs_conceded": 500, "bowling_average": 25,
            "bowling_strike_rate": 45, "economy": 3.33, **changes}


@pytest.mark.parametrize("format,minimum", MIN_RUNS.items())
@pytest.mark.parametrize("metric", ["batting_average", "strike_rate"])
def test_batting_run_threshold_is_inclusive_and_applies_in_every_format(format, minimum, metric):
    good, low = row(career_runs=minimum), row(career_runs=minimum - 1)
    qualified, policy = qualify_players([low, good], metric, format, "18_months")
    assert qualified == [good]
    assert policy["min_runs"] == minimum and policy["min_innings"] == 5
    assert policy["scope"] == "18_months" and "Crease qualification" in policy["description"]


@pytest.mark.parametrize("format,minimum", MIN_WICKETS.items())
@pytest.mark.parametrize("metric", ["bowling_average", "bowling_strike_rate"])
def test_bowling_rate_leaders_need_wickets_as_well_as_innings(format, minimum, metric):
    good = row(career_wickets=minimum)
    qualified, policy = qualify_players([row(career_wickets=minimum - 1), good, row(bowling_innings=4)], metric, format, "career")
    assert qualified == [good]
    assert policy["min_wickets"] == minimum and "Lower is better" in policy["description"]


@pytest.mark.parametrize("format,minimum", MIN_BALLS.items())
def test_economy_qualification_uses_bowling_exposure_without_a_wicket_minimum(format, minimum):
    good = row(career_wickets=0, balls_bowled=minimum)
    qualified, policy = qualify_players([row(balls_bowled=minimum - 1), good, row(bowling_innings=4)], "economy", format, "18_months")
    assert qualified == [good]
    assert policy["min_balls"] == minimum and "min_wickets" not in policy
    assert "balls bowled" in policy["description"]


@pytest.mark.parametrize("metric,changes", [
    ("batting_average", {"not_outs": None}),
    ("batting_average", {"not_outs": 10}),
    ("batting_average", {"batting_innings": 4}),
    ("batting_average", {"batting_average": None}),
    ("strike_rate", {"balls_faced": None}),
    ("strike_rate", {"balls_faced": 0}),
    ("bowling_average", {"runs_conceded": None}),
    ("bowling_average", {"balls_bowled": 0}),
    ("bowling_average", {"career_wickets": None}),
    ("bowling_strike_rate", {"balls_bowled": None}),
    ("economy", {"economy": float("inf")}),
    ("economy", {"balls_bowled": 10}),
    ("economy", {"runs_conceded": None}),
])
def test_unknown_or_unusable_rate_evidence_does_not_enter_leaderboard(metric, changes):
    assert qualify_players([row(**changes)], metric, "ODI", "18_months")[0] == []


def test_batting_average_does_not_require_unrecorded_balls_and_bowling_sr_does_not_require_conceded():
    batter = row(balls_faced=None)
    bowler = row(runs_conceded=None)
    assert qualify_players([batter], "batting_average", "ODI", "career")[0] == [batter]
    assert qualify_players([bowler], "bowling_strike_rate", "ODI", "career")[0] == [bowler]


def test_bowling_average_uses_its_own_known_numerator_and_wicket_denominator():
    known_average = row(balls_bowled=None)
    assert qualify_players([known_average], "bowling_average", "ODI", "career")[0] == [known_average]
    assert qualify_players([row(balls_bowled=None, runs_conceded=None)], "bowling_average", "ODI", "career")[0] == []


@pytest.mark.parametrize("metric", ["career_runs", "career_wickets", "impact_score", "name"])
def test_count_and_impact_views_do_not_hide_low_volume_players(metric):
    tiny = row(career_runs=1, batting_innings=1, career_wickets=0, bowling_innings=0)
    qualified, policy = qualify_players([tiny], metric, "ODI", "18_months")
    assert qualified == [tiny] and policy is None


def api(monkeypatch, population, **changes):
    monkeypatch.setattr(routes, "player_population", lambda *_args, **_kwargs: deepcopy(population))
    monkeypatch.setattr(routes, "get_player_image_url", lambda *_args: None)
    monkeypatch.setattr(routes, "recent_coverage_snapshot", lambda *_args: {"status": "unavailable"})
    params = {"format": "ODI", "role": None, "country": None, "search": None,
              "sort_by": "bowling_average", "sort_order": None, "limit": 50, "offset": 0,
              "full_members_only": True, "recent_only": True, "competition": None,
              "season": None, "compact": False, "db": None, **changes}
    return routes.list_players(**params)


def test_api_qualification_precedes_total_pagination_and_default_bowling_order(monkeypatch):
    population = [row(name="Medium", bowling_average=25), row(name="Low sample", bowling_average=1, career_wickets=2),
                  row(name="Best", bowling_average=18), row(name="Third", bowling_average=30)]
    result = api(monkeypatch, population, limit=1, offset=1)
    assert result["total"] == 3 and result["players"][0]["name"] == "Medium"
    assert result["sort_order"] == "asc" and result["qualification"]["min_wickets"] == 15
    assert population[1]["career_wickets"] == 2  # No mutation of the shared cohort.


def test_explicit_bowling_descending_order_is_respected(monkeypatch):
    result = api(monkeypatch, [row(name="Better", bowling_average=18), row(name="Worse", bowling_average=30)], sort_order="desc")
    assert [p["name"] for p in result["players"]] == ["Worse", "Better"]


def test_batting_defaults_to_descending_and_uses_selected_recent_window(monkeypatch):
    result = api(monkeypatch, [row(name="Sample", career_runs=499, strike_rate=200), row(name="Qualified", strike_rate=100)],
                 sort_by="strike_rate")
    assert result["sort_order"] == "desc"
    assert [p["name"] for p in result["players"]] == ["Qualified"]
    assert result["qualification"]["scope"] == "18_months"


def test_rate_search_still_requires_the_same_qualification(monkeypatch):
    class Result:
        def fetchall(self):
            return []
    class DB:
        def execute(self, *_args, **_kwargs):
            return Result()
    result = api(monkeypatch, [row(name="Target", career_runs=99)], sort_by="batting_average", search="Target", db=DB())
    assert result["players"] == [] and result["total"] == 0


# Real SQLite season aggregates exercise SQL aliases and retained card metrics.
from test_tournament_player_teams import db, edition, player, card  # noqa: E402,F401


def season_row(db, pid, sid, *, runs, wickets, innings=8, conceded=300, balls=240):
    db.execute(text("""INSERT INTO season_player_stats(season_id,player_id,matches,batting_innings,
        bowling_innings,runs,balls_faced,not_outs,wickets,balls_bowled,runs_conceded)
        VALUES(:sid,:pid,8,:innings,:innings,:runs,240,1,:wickets,:balls,:conceded)"""),
        {"sid": sid, "pid": pid, "innings": innings, "runs": runs, "wickets": wickets, "balls": balls, "conceded": conceded})


def test_ipl_rate_qualification_and_bowling_metrics_match_recent_api_contract(db):
    cid, sid = edition(db, "Indian Premier League", "2025", "T20")
    for name, runs, wickets in (("Best", 300, 12), ("Too few wickets", 400, 9), ("Too few runs", 299, 11)):
        pid = player(db, name=name)
        card(db, pid, cid, sid, team="Mumbai Indians", fmt="T20", when="2025-04-01")
        season_row(db, pid, sid, runs=runs, wickets=wickets)
    wicketless = player(db, name="Wicketless economy")
    card(db, wicketless, cid, sid, team="Mumbai Indians", fmt="T20", when="2025-04-01")
    season_row(db, wicketless, sid, runs=0, wickets=0, conceded=60, balls=120)
    bowling = routes._competition_season_players(db, "IPL", "2025", "bowling_average", None, 1, 0)
    assert bowling["total"] == 2 and bowling["players"][0]["name"] == "Best"
    p = bowling["players"][0]
    assert (p["bowling_average"], p["bowling_strike_rate"], p["economy"], p["career_wickets"]) == (25, 20, 7.5, 12)
    assert p["bowling_innings"] == 8 and p["balls_bowled"] == 240
    assert bowling["qualification"]["min_wickets"] == 10 and bowling["sort_order"] == "asc"
    batting = routes._competition_season_players(db, "IPL", "2025", "batting_average", None, 50, 0)
    assert batting["total"] == 2 and {p["name"] for p in batting["players"]} == {"Best", "Too few wickets"}
    assert batting["qualification"]["min_runs"] == 300 and batting["qualification"]["scope"] == "season"
    economy = routes._competition_season_players(db, "IPL", "2025", "economy", None, 50, 0)
    assert economy["players"][0]["name"] == "Wicketless economy"
    assert economy["players"][0]["economy"] == 3 and economy["players"][0]["career_wickets"] == 0
    assert economy["qualification"]["min_balls"] == 120 and "min_wickets" not in economy["qualification"]
