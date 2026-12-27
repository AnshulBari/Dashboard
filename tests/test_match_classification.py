"""Reviewed unofficial fixtures keep scorecards without leaking into official totals."""

import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import matches, players
from backend.routes import matchups
from backend.services import analytics
from backend.services.career_records import clear_schema_cache
from backend.services.match_classification import (
    official_match_clause, player_classification_review,
)
from backend.services.player_statistics import clear_population_cache, player_population
from test_career_reads import db, legacy, player, source  # noqa: F401


def test_unofficial_pair_and_held_identities_cannot_leak_through_matchup_aggregates(db):
    batter, bowler = player(db, "University batter"), player(db, "University bowler")
    ids = fixture(db, batter)
    db.execute(text("""INSERT INTO match_bowling_summary(id,match_id,innings_id,player_id,bowling_team_id,
        balls_bowled,runs_conceded,wickets) VALUES (:id,:mid,:iid,:pid,:team,24,20,1)"""),
        {"id": str(uuid4()), "mid": ids["match"], "iid": ids["innings"], "pid": bowler, "team": ids["opponent"]})
    for fmt in ("T20I", "ODI"):
        db.execute(text("""INSERT INTO batter_bowler_matchups(id,batter_id,bowler_id,format,total_balls,total_runs,total_wickets)
            VALUES (:id,:b,:w,:fmt,24,20,1)"""), {"id": str(uuid4()), "b": batter, "w": bowler, "fmt": fmt})
    assert matchups.get_matchup(batter, bowler, "T20I", db)["total_runs"] == 20
    review(db, ids["match"])
    assert matchups.list_matchups("T20I", 20, db)["matchups"] == []
    assert matchups.get_matchup(batter, bowler, "T20I", db)["total_runs"] == 0
    assert matchups.get_matchup(batter, bowler, "ODI", db)["total_runs"] == 20
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES (:id,'Mixed identity','{}','2026-12-27')"), {"id": batter})
    assert matchups.get_matchup(batter, bowler, "ODI", db)["total_runs"] == 0
    assert db.execute(text("SELECT COUNT(*) FROM batter_bowler_matchups")).scalar() == 2


def fixture(db, pid, *, when="2024-03-17", external="reviewed-fixture", runs=107):
    ids = {key: str(uuid4()) for key in ("match", "team", "opponent", "venue", "competition", "season", "innings")}
    for key, name in (("team", "South Africa"), ("opponent", "Ghana")):
        existing = db.execute(text("SELECT id FROM teams WHERE canonical_name=:name"), {"name": name}).scalar()
        if existing:
            ids[key] = str(existing)
        else:
            db.execute(text("INSERT INTO teams(id,canonical_name,short_name) VALUES (:id,:name,:short)"),
                       {"id": ids[key], "name": name, "short": name[:3]})
    db.execute(text("INSERT INTO venues(id,name) VALUES (:id,'Reviewed ground')"), {"id": ids["venue"]})
    db.execute(text("INSERT INTO competitions(id,name,format) VALUES (:id,:name,'T20I')"),
               {"id": ids["competition"], "name": f"African Games {external}"})
    db.execute(text("INSERT INTO seasons(id,competition_id,name) VALUES (:id,:competition,'2024')"),
               {"id": ids["season"], "competition": ids["competition"]})
    db.execute(text("""INSERT INTO matches(id,external_id,match_date,format,team_a_id,team_b_id,
        winner_id,result_type,is_live,venue_id,competition_id,season_id)
        VALUES (:match,:external,:when,'T20I',:team,:opponent,:team,'win',false,:venue,:competition,:season)"""),
        {**ids, "external": external, "when": when})
    db.execute(text("""INSERT INTO innings(id,match_id,innings_number,batting_team_id,bowling_team_id,
        total_runs,total_wickets,total_overs) VALUES (:innings,:match,1,:team,:opponent,:runs,2,20)"""),
        {**ids, "runs": runs})
    db.execute(text("""INSERT INTO match_batting_summary
        (id,match_id,innings_id,player_id,batting_team_id,runs,balls,is_not_out,batting_position)
        VALUES (:id,:match,:innings,:pid,:team,:runs,57,true,1)"""),
        {**ids, "id": str(uuid4()), "pid": pid, "runs": runs})
    return ids


def review(db, mid):
    db.execute(text("""INSERT INTO match_classification_reviews(match_id,reason,scope,evidence,reviewed_at)
        VALUES (:mid,'University exhibition fixture; not an official T20I.','unofficial_t20',:evidence,'2026-12-27')"""),
        {"mid": mid, "evidence": json.dumps({"source_urls": ["https://example.com/status"],
                                              "sources": [{"url": "https://example.com/roster"}]})})
    clear_population_cache()


def match_list(db):
    return matches.list_matches(format="T20I", competition=None, season=None, team=None, venue=None,
                                limit=50, offset=0, full_members_only=False, recent_only=False,
                                completed_only=False, db=db)


def test_contaminated_legacy_format_is_held_without_changing_published_careers(db):
    pid = player(db)
    ids = fixture(db, pid)
    legacy(db, pid, "T20I")
    legacy(db, pid, "T20")
    source(db, pid, "ODI")
    review(db, ids["match"])

    profile = players.get_player(pid, "International", db)
    assert profile["runs"] == 1000
    assert players.get_player(pid, "T20", db)["runs"] == 100
    with pytest.raises(HTTPException) as exc:
        players.get_player_batting(pid, "T20I", "career", db)
    assert exc.value.status_code == 404
    assert player_population(db, "T20I", use_cache=False) == []
    source(db, pid, "T20I")
    clear_population_cache()
    assert players.get_player(pid, "T20I", db)["runs"] == 1000
    assert db.execute(text("SELECT runs FROM player_batting_stats WHERE player_id=:pid AND format='T20I'"),
                      {"pid": pid}).scalar() == 100
    assert db.execute(text("SELECT format FROM matches WHERE id=:id"), {"id": ids["match"]}).scalar() == "T20I"


def test_reviewed_alias_appearance_holds_the_canonical_legacy_format_and_explains_it(db):
    canonical = player(db, "Canonical player")
    alias = player(db, "Reviewed alias")
    ids = fixture(db, alias)
    legacy(db, canonical, "T20I")
    legacy(db, alias, "T20I")
    db.execute(text("""INSERT INTO player_identity_links(alias_player_id,canonical_player_id,evidence,created_at)
        VALUES (:alias,:canonical,'{}','2026-12-26')"""), {"alias": alias, "canonical": canonical})
    review(db, ids["match"])

    assert players.get_player(canonical, "T20I", db)["runs"] is None
    for pid in (canonical, alias):
        note = player_classification_review(db, pid, "International")
        assert note["status"] == "match_classification_review"
        assert note["formats"] == ["T20I"] and note["match_ids"] == [ids["match"]]
        assert note["source_urls"] == ["https://example.com/roster", "https://example.com/status"]
        assert player_classification_review(db, pid, "ODI") is None


def test_official_lists_and_historical_aggregates_exclude_only_the_reviewed_fixture(db):
    pid = player(db)
    bad = fixture(db, pid)
    good = fixture(db, pid, when="2024-04-01", external="official-fixture", runs=40)
    review(db, bad["match"])
    conn = db.connection()

    listed = match_list(db)
    assert listed["total"] == 1 and listed["matches"][0]["id"] == good["match"]
    for read in (analytics.player_by_year, analytics.player_by_competition,
                 analytics.player_by_season, analytics.player_vs_opponent, analytics.player_at_venue):
        rows = read(conn, pid, "T20I")
        assert sum(r["runs"] for r in rows) == 40
    assert analytics.player_match_history(conn, pid, "T20I")[0]["match_id"] == good["match"]
    assert analytics.team_by_year(conn, bad["team"], "T20I")[0]["matches"] == 1
    assert analytics.team_vs_team(conn, bad["team"], bad["opponent"])["by_format"][0]["matches"] == 1
    assert len(analytics.team_by_competition(conn, bad["team"])) == 1
    assert analytics.team_at_venue(conn, bad["team"], "T20I")[0]["venue"] == "Reviewed ground"
    assert analytics.team_match_history(conn, bad["team"], "T20I")[0]["match_id"] == good["match"]
    assert analytics.competition_summary(conn, bad["competition"])["seasons"][0]["matches"] == 0
    assert analytics.competition_season_matches(conn, bad["season"])["total"] == 0
    assert analytics.venue_team_performance(conn, bad["venue"], "T20I") == []
    assert analytics.venue_player_performance(conn, bad["venue"], "T20I") == []


def test_original_scorecard_remains_accessible_with_explicit_scope_provenance(db):
    pid = player(db)
    ids = fixture(db, pid)
    review(db, ids["match"])

    for detail in (matches.get_match(ids["match"], db), analytics.match_detail(db.connection(), ids["match"])):
        assert detail["format"] == detail["original_format"] == "T20I"
        assert detail["classification_scope"] == "unofficial_t20"
        assert "not an official T20I" in detail["scope_note"]
    assert analytics.match_detail(db.connection(), ids["match"])["innings"][0]["batting"][0]["runs"] == 107
    assert db.execute(text("SELECT COUNT(*) FROM match_batting_summary")).scalar() == 1


def test_pre_migration_database_keeps_the_existing_contract(db):
    pid = player(db)
    fixture(db, pid)
    legacy(db, pid, "T20I")
    db.execute(text("DROP TABLE match_classification_reviews"))
    clear_schema_cache()

    assert official_match_clause(db) == ""
    assert player_classification_review(db, pid, "International") is None
    assert match_list(db)["total"] == 1
    assert players.get_player(pid, "T20I", db)["runs"] == 100


def test_match_alias_must_be_a_trusted_identifier(db):
    with pytest.raises(ValueError, match="trusted SQL"):
        official_match_clause(db, "m; SELECT 1")
