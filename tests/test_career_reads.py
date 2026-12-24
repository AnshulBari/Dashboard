"""Full-career readers preserve unknown source fields and independent identities."""
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.models import entities  # noqa: F401
from backend.routes.players import get_player, get_player_batting, get_player_bowling
from backend.services import analytics
from backend.services.career_records import clear_schema_cache
from backend.services.player_identity import resolve_player_data_id
from backend.services.player_impact import score_population
from backend.services.player_statistics import clear_population_cache, player_population
from backend.utils.database import Base


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    clear_schema_cache(); clear_population_cache()
    with Session(engine) as session:
        yield session
    clear_schema_cache(); clear_population_cache(); engine.dispose()


def player(db, name="Verified Player", icc_id=None):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id, canonical_name, country, role, icc_id) VALUES (:pid,:name,NULL,'allrounder',:icc)"),
               {"pid": pid, "name": name, "icc": icc_id})
    return pid


def source(db, pid, fmt="ODI", **kwargs):
    values = {"pid": pid, "format": fmt, "scope": "ipl" if fmt == "T20" else "international",
              "country": "India", "balls_faced": 1000, "runs_conceded": 600, "balls_bowled": 900,
              "last_match_date": "2020-01-01", **kwargs}
    db.execute(text("""INSERT INTO player_career_records
        (player_id,format,scope,source,source_player_id,source_url,source_name,source_country,
         source_checked_at,data_updated_at,last_match_date,fingerprint,matches,batting_innings,
         not_outs,runs,balls_faced,highest_score,fours,sixes,fifties,hundreds,
         bowling_innings,balls_bowled,runs_conceded,wickets,missing_fields,impact_ready)
        VALUES (:pid,:format,:scope,'Published source','1','https://example.com/player/1','Verified Player',:country,
          '2026-12-23T12:00:00+00:00','2026-12-23T12:00:00+00:00',:last_match_date,'verified',
          20,20,2,1000,:balls_faced,100,80,20,4,1,15,:balls_bowled,:runs_conceded,30,'[]',true)"""), values)


def legacy(db, pid, fmt="Test"):
    db.execute(text("""INSERT INTO player_batting_stats
        (id,player_id,format,period,matches,innings,not_outs,runs,balls_faced,
         chasing_runs,chasing_strike_rate,first_innings_runs,first_innings_strike_rate,
         consistency_score,powerplay_runs,powerplay_strike_rate,dot_ball_pct)
        VALUES (:id,:pid,:format,'career',5,5,0,100,200,60,50,40,50,70,30,60,40)"""),
               {"id": str(uuid4()), "pid": pid, "format": fmt})
    db.execute(text("""INSERT INTO player_bowling_stats
        (id,player_id,format,period,matches,innings,wickets,balls_bowled,runs_conceded,
         powerplay_overs,powerplay_wickets,powerplay_economy)
        VALUES (:id,:pid,:format,'career',5,5,5,200,100,10,2,3.8)"""),
               {"id": str(uuid4()), "pid": pid, "format": fmt})


def test_unknown_format_exposure_never_becomes_a_partial_international_rate(db):
    pid = player(db)
    source(db, pid, "ODI")
    source(db, pid, "Test", balls_faced=None, runs_conceded=None)
    profile = get_player(pid, "International", db)
    population, = player_population(db, "International", use_cache=False)
    assert profile["runs"] == population["career_runs"] == 2000
    assert profile["balls_faced"] is population["balls_faced"] is None
    assert profile["strike_rate"] is population["strike_rate"] is None
    assert profile["bowling"]["wickets"] == population["career_wickets"] == 60
    assert profile["bowling"]["runs_conceded"] is population["runs_conceded"] is None
    assert profile["bowling"]["bowling_average"] is population["bowling_average"] is None
    assert profile["bowling"]["economy"] is population["economy"] is None
    # A complete published count summary can omit secondary metrics. The
    # unusable Test disciplines do not silently receive zero-cost ratings.
    assert profile["career_coverage"]["complete"] is True
    assert {entry["format"] for entry in profile["career_coverage"]["sources"]} == {"Test", "ODI"}
    assert [entry["format"] for entry in profile["impact_details"]["formats"]] == ["ODI"]
    assert analytics.player_career(db.connection(), pid)["batting"]["Test"]["strike_rate"] is None


@pytest.mark.parametrize("role,detail,available", [
    ("batsman", None, False), ("bowler", None, True),
    ("allrounder", "batting_allrounder", False), ("allrounder", "bowling_allrounder", True),
])
def test_missing_primary_inputs_do_not_turn_part_time_bowling_into_a_career_rating(db, role, detail, available):
    from backend.services.career_metadata import save_profile_metadata
    pid = player(db)
    source(db, pid, balls_faced=None)
    fields = {"role": role}
    if detail:
        fields["role_detail"] = detail
    save_profile_metadata(db, pid, {"checked_at": "2026-12-24T12:00:00+00:00", "profile_fields": fields,
        "profile_fields_source": {"source": "ICC", "representation": "profile", "source_player_id": "1", "source_url": "https://example.com/1"}})
    row, = player_population(db, "ODI", use_cache=False)
    profile = get_player(pid, "ODI", db)
    assert (row["impact_score"] is not None) is available
    assert profile["impact_score"] == row["impact_score"]
    if not available:
        assert row["impact_details"]["available_discipline_score"] is not None
        assert row["impact_details"]["eligibility_status"] == "missing_primary_inputs"
        assert row["impact_details"]["formats"][0]["bowling_score"] is not None
    assert row["impact_details"]["model_version"] == "career-impact-v4"


def test_mixed_catalog_and_full_sources_do_not_publish_partial_advanced_totals(db):
    pid = player(db)
    source(db, pid)
    legacy(db, pid)
    batting = get_player_batting(pid, "International", "career", db)
    bowling = get_player_bowling(pid, "International", "career", db)
    assert batting["runs"] == 1100
    for field in ("chasing_runs", "chasing_strike_rate", "first_innings_runs",
                  "first_innings_strike_rate", "powerplay_runs", "powerplay_strike_rate",
                  "consistency_score", "dot_ball_pct"):
        assert batting[field] is None, field
    for field in ("powerplay_overs", "powerplay_wickets", "powerplay_economy"):
        assert bowling[field] is None, field
    profile = get_player(pid, "International", db)
    assert profile["career_coverage"]["complete"] is False
    assert profile["career_coverage"]["unverified_formats"] == ["Test"]


def test_verified_country_overrides_a_legacy_franchise_only_in_international_views(db):
    pid = player(db)
    team = str(uuid4())
    db.execute(text("INSERT INTO teams(id,canonical_name,short_name) VALUES (:id,'Mumbai Indians','MI')"), {"id": team})
    db.execute(text("UPDATE players SET team_id=:team, country='Mumbai Indians' WHERE id=:pid"), {"team": team, "pid": pid})
    source(db, pid)
    source(db, pid, "T20")
    international = get_player(pid, "International", db)
    assert international["team_name"] == international["country"] == "India"
    record, = player_population(db, "International", full_members_only=True, use_cache=False)
    assert record["team_name"] == record["country"] == "India"
    assert get_player(pid, "T20", db)["team_name"] == "Mumbai Indians"


def test_a_source_only_owner_is_not_resolved_to_an_overlapping_legacy_alias(db):
    owner = player(db, "Verified owner", "123")
    legacy_owner = player(db, "Legacy owner", "123")
    source(db, owner)
    legacy(db, legacy_owner, "ODI")
    assert resolve_player_data_id(db, owner) == owner
    assert get_player(owner, "ODI", db)["runs"] == 1000
    # A metadata-only third name has two independently populated owners, so
    # choosing one would be an unverified merge.
    ambiguous = player(db, "Unresolved metadata", "123")
    assert resolve_player_data_id(db, ambiguous) == ambiguous


@pytest.mark.parametrize("missing", ["wickets", "runs_conceded", "balls_bowled", "bowling_innings"])
def test_missing_bowling_inputs_cannot_earn_a_free_zero_cost_bowling_rating(missing):
    row = {"format": "ODI", "batting_innings": 30, "runs": 1200, "not_outs": 2, "balls_faced": 1400,
           "bowling_innings": 30, "wickets": 60, "balls_bowled": 1600, "runs_conceded": 1300}
    batting_only = {key: value for key, value in row.items() if key not in
                    {"bowling_innings", "wickets", "balls_bowled", "runs_conceded"}}
    row[missing] = None
    score_population([batting_only, row], context="career")
    assert row["impact_details"]["bowling_score"] is None
    assert row["impact_score"] == batting_only["impact_score"]
