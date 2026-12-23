"""Full careers remain independent of catalog date/opposition coverage."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from backend.providers.career_stats import parse_profile
from backend.services.career_records import career_ctes, clear_schema_cache
from backend.services.player_statistics import clear_population_cache, player_population
from backend.routes.players import get_player, get_player_batting, get_player_bowling, get_player_impact
from backend.services import analytics
from data_pipeline.ingestion.career_summaries import identity_matches, save_snapshots, snapshot_rows


def source_fields():
    def table(headers, rows):
        return {"headers": ["ROWHEADER", *headers], "values": [{"values": [name, *map(str, values)]} for name, values in rows.items()]}
    formats = ["Test", "ODI", "T20", "IPL"]
    batting = {
        "Matches": [200, 463, 1, 78], "Innings": [329, 452, 1, 78], "Runs": [15921, 18426, 10, 2334],
        "Balls": [29437, 21367, 12, 1948], "Highest": [248, 200, 10, 100], "Not Out": [33, 41, 0, 11],
        "Fours": [2058, 2016, 2, 295], "Sixes": [69, 195, 0, 29], "50s": [68, 96, 0, 13], "100s": [51, 49, 0, 1],
    }
    bowling = {
        "Matches": [200, 463, 1, 78], "Innings": [145, 270, 1, 4], "Balls": [4240, 8054, 15, 36],
        "Runs": [2492, 6850, 12, 58], "Maidens": [83, 24, 0, 0], "Wickets": [46, 154, 1, 0],
        "BBI": ["3/10", "5/32", "1/12", "0/7"], "4w": [0, 4, 0, 0], "5w": [0, 2, 0, 0],
    }
    return {
        "playerData": {"id": "25", "name": "Sachin Tendulkar", "fullName": "Sachin Ramesh Tendulkar",
                       "intlTeam": "India", "DoBFormat": "April 24, 1973", "teamNameIds": [{"teamName": "India"}]},
        "battingStats": table(formats, batting), "bowlingStats": table(formats, bowling),
        "playerCareerData": {"values": [{"name": "test", "lastPlayed": "vs West Indies, 2013-11-14, Mumbai"}]},
    }


def published_html(fields):
    return "<script>self.__next_f.push(" + json.dumps([1, json.dumps(fields)]) + ")</script>"


def parsed(fields=None, checked="2026-12-23T12:00:00+00:00"):
    return parse_profile(published_html(fields or source_fields()), "25", "https://www.cricbuzz.com/profiles/25/sachin-tendulkar", checked_at=checked)


def test_international_and_ipl_summaries_are_distinct_and_not_year_filtered():
    result = parsed()
    international = [r for r in result["formats"] if r["scope"] == "international"]
    assert sum(r["matches"] for r in international) == 664
    assert sum(r["batting"]["runs"] for r in international) == 34357
    assert sum(r["bowling"]["wickets"] for r in international) == 201
    assert next(r for r in result["formats"] if r["scope"] == "ipl")["batting"]["runs"] == 2334


def test_verification_time_alone_does_not_change_source_fingerprint():
    assert parsed()["fingerprint"] == parsed(checked="2026-12-24T12:00:00+00:00")["fingerprint"]
    fields = source_fields(); fields["battingStats"]["values"][2]["values"][2] = "18427"
    assert parsed(fields)["fingerprint"] != parsed()["fingerprint"]


@pytest.mark.parametrize("mutate", [
    lambda f: f["playerData"].update(id="26"),
    lambda f: f["battingStats"]["values"][1]["values"].__setitem__(2, "999"),
    lambda f: f["battingStats"]["values"][5]["values"].__setitem__(2, "999"),
    lambda f: f["bowlingStats"]["values"][5]["values"].__setitem__(2, "9999"),
    lambda f: f["battingStats"]["values"][2]["values"].__setitem__(2, "-1"),
    lambda f: f["battingStats"].update(values=[]),
    lambda f: f["bowlingStats"]["values"].append(deepcopy(f["bowlingStats"]["values"][0])),
])
def test_invalid_or_mismatched_published_records_are_rejected(mutate):
    fields = source_fields(); mutate(fields)
    with pytest.raises(ValueError):
        parsed(fields)


def test_unavailable_source_metrics_remain_unknown_instead_of_coming_from_catalog():
    fields = source_fields(); fields["battingStats"]["values"][3]["values"][1] = "-"
    fields["battingStats"]["values"][6]["values"][1] = "-"
    test = next(r for r in parsed(fields)["formats"] if r["format"] == "Test")
    assert test["batting"]["balls_faced"] is None
    assert test["batting"]["fours"] is None
    assert test["impact_ready"] is False


def test_identity_requires_corresponding_name_country_or_published_birth_evidence():
    plan = {"name": "SR Tendulkar", "aliases": ["SR Tendulkar"], "country": "India",
            "source_candidates": ["25"], "method": "requires_full_profile_identity_check"}
    assert identity_matches(plan, parsed())
    wrong = parsed(); wrong["identity"]["full_name"] = "Arjun Tendulkar"
    assert not identity_matches(plan, wrong)
    wrong = parsed(); wrong["identity"]["country"] = "England"
    assert not identity_matches(plan, wrong)
    wrong = parsed(); wrong["source_player_id"] = "123"
    assert not identity_matches(plan, wrong)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    clear_schema_cache(); clear_population_cache()
    with Session(engine) as session:
        yield session
    clear_schema_cache(); clear_population_cache(); engine.dispose()


def player_with_partial_career(db):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name,country,role) VALUES (:id,'SR Tendulkar','India','batsman')"), {"id": pid})
    db.execute(text("""INSERT INTO player_batting_stats(id,player_id,format,period,matches,innings,not_outs,runs,balls_faced,powerplay_runs,dot_ball_pct)
        VALUES (:id,:pid,'ODI','career',100,100,10,5000,6000,800,40)"""), {"id": str(uuid4()), "pid": pid})
    return pid


def test_full_careers_replace_partial_reads_and_impact_without_adding_overlapping_counts(db):
    pid = player_with_partial_career(db)
    save_snapshots(db, snapshot_rows(pid, parsed()))
    profile = get_player(pid, "International", db)
    assert (profile["matches"], profile["innings"], profile["runs"], profile["hundreds"]) == (664, 782, 34357, 100)
    assert profile["bowling"]["wickets"] == 201
    assert profile["career_coverage"]["complete"] is True
    assert profile["powerplay_runs"] is None
    assert profile["dot_ball_pct"] is None
    assert profile["impact_score"] > 80
    assert get_player_impact(pid, "International", db)["impact_score"] == profile["impact_score"]
    assert get_player_batting(pid, "ODI", "career", db)["runs"] == 18426
    assert get_player_bowling(pid, "ODI", "career", db)["wickets"] == 154
    assert analytics.player_career(db.connection(), pid)["batting"]["Test"]["runs"] == 15921
    assert db.execute(text("SELECT runs FROM player_batting_stats WHERE player_id=:pid"), {"pid": pid}).scalar() == 5000
    # A later partial scorecard refresh must not overwrite the full source.
    db.execute(text("UPDATE player_batting_stats SET runs=5100 WHERE player_id=:pid"), {"pid": pid})
    clear_population_cache()
    assert get_player(pid, "ODI", db)["runs"] == 18426


def test_snapshot_replays_are_idempotent_and_unchanged_checks_do_not_advance_revision(db):
    pid = player_with_partial_career(db)
    save_snapshots(db, snapshot_rows(pid, parsed()))
    before = db.execute(text("SELECT MAX(data_updated_at) FROM player_career_records")).scalar()
    save_snapshots(db, snapshot_rows(pid, parsed(checked="2026-12-24T12:00:00+00:00")))
    assert db.execute(text("SELECT COUNT(*) FROM player_career_records")).scalar() == 4
    assert db.execute(text("SELECT MAX(data_updated_at) FROM player_career_records")).scalar() == before
    assert "2026-12-24" in str(db.execute(text("SELECT MAX(source_checked_at) FROM player_career_records")).scalar())


def test_recent_and_tournament_scope_do_not_inherit_full_career_totals(db):
    pid = player_with_partial_career(db)
    save_snapshots(db, snapshot_rows(pid, parsed()))
    assert player_population(db, "International", recent_only=True, use_cache=False) == []
    assert get_player(pid, "T20", db)["runs"] == 2334


def test_single_profile_career_score_matches_the_directory_without_loading_other_players(db):
    first = player_with_partial_career(db)
    save_snapshots(db, snapshot_rows(first, parsed()))
    second = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name,country,role) VALUES (:id,'Another Player','India','batsman')"), {"id": second})
    save_snapshots(db, snapshot_rows(second, parsed()))
    all_players = player_population(db, "International", use_cache=False)
    selected = player_population(db, "International", player_id=first, use_cache=False)
    assert len(all_players) == 2 and len(selected) == 1
    assert selected[0]["id"] == first
    assert selected[0]["impact_score"] == next(r["impact_score"] for r in all_players if r["id"] == first)
    assert selected[0]["career_coverage"] == next(r["career_coverage"] for r in all_players if r["id"] == first)
