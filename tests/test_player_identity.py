"""Metadata aliases recover one verified career without adding overlapping totals."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from setup import _create_sqlite_schema
from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from backend.services.player_identity import resolve_player_data_id, resolve_player_data_ids
from backend.services import analytics, player_identity, player_statistics
from backend.routes import matchups, players


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    raw = engine.raw_connection()
    _create_sqlite_schema(raw)
    raw.close()
    Base.metadata.create_all(engine)
    player_statistics.clear_population_cache()
    with Session(engine) as session:
        yield session
    player_statistics.clear_population_cache()
    engine.dispose()


def metadata(db, name, icc_id=None):
    pid = str(uuid4())
    db.execute(text("""INSERT INTO players
        (id,canonical_name,role,country,icc_id)
        VALUES (:id,:name,'batsman','India',:icc)"""),
        {"id": pid, "name": name, "icc": icc_id})
    return pid


def career(db, pid, fmt="ODI", runs=120, wickets=11):
    db.execute(text("""INSERT INTO player_batting_stats
        (id,player_id,format,period,matches,innings,not_outs,runs,balls_faced,
         highest_score,fours,sixes,fifties,hundreds)
        VALUES (:id,:pid,:fmt,'career',3,3,1,:runs,100,80,10,2,1,0)"""),
        {"id": str(uuid4()), "pid": pid, "fmt": fmt, "runs": runs})
    db.execute(text("""INSERT INTO player_bowling_stats
        (id,player_id,format,period,matches,innings,balls_bowled,wickets,runs_conceded)
        VALUES (:id,:pid,:fmt,'career',3,3,180,:wickets,90)"""),
        {"id": str(uuid4()), "pid": pid, "fmt": fmt, "wickets": wickets})


def linked_pair(db, name="Bhuvneshwar Kumar", source="B Kumar", icc="5132"):
    shown = metadata(db, name, icc)
    donor = metadata(db, source, icc)
    career(db, donor)
    career(db, donor, "Test", 80, 3)
    career(db, donor, "T20", 200, 12)
    return shown, donor


@pytest.mark.parametrize("name,source,icc", [
    ("Bhuvneshwar Kumar", "B Kumar", "5132"),
    ("Shane Watson", "SR Watson", "3355"),
])
def test_empty_searchable_identity_opens_one_canonical_profile(db, name, source, icc):
    shown, donor = linked_pair(db, name, source, icc)
    for fmt, runs, wickets in [("International", 200, 14), ("ODI", 120, 11), ("Test", 80, 3), ("T20", 200, 12)]:
        result = players.get_player(shown, fmt, db)
        assert result["id"] == result["canonical_id"] == donor
        assert result["requested_id"] == shown and result["name"] == source
        assert result["runs"] == runs
        assert result["bowling"]["wickets"] == wickets
        assert result["impact_score"] is not None
        assert result["impact_score"] == players.get_player(donor, fmt, db)["impact_score"]
        assert players.get_player_batting(shown, fmt, "career", db)["player_id"] == shown
        assert players.get_player_bowling(shown, fmt, "career", db)["player_id"] == shown
        assert players.get_player_impact(shown, fmt, db)["player_id"] == shown
    # A real format gap remains a gap; a related career is not applied to T20Is.
    missing = players.get_player(shown, "T20I", db)
    assert missing["runs"] is None and "bowling" not in missing


def test_existing_populated_ids_keep_their_own_totals_instead_of_summing_aliases(db):
    first = metadata(db, "Existing Original", "100")
    second = metadata(db, "Existing Alias", "100")
    career(db, first, runs=120)
    career(db, second, runs=120)
    assert resolve_player_data_id(db, first) == first
    assert resolve_player_data_id(db, second) == second
    assert players.get_player(first, "ODI", db)["runs"] == 120
    assert players.get_player(second, "ODI", db)["runs"] == 120
    # Even when only the alias has a selected format, do not override an
    # existing player's independent dataset based on that missing format.
    career(db, second, "Test", runs=80)
    assert players.get_player(first, "Test", db)["runs"] is None


def test_multiple_populated_candidates_are_not_guessed_or_added(db):
    shown = metadata(db, "Metadata only", "101")
    for name in ("Source One", "Source Two"):
        career(db, metadata(db, name, "101"))
    assert resolve_player_data_id(db, shown) == shown
    assert players.get_player(shown, "ODI", db)["runs"] is None


@pytest.mark.parametrize("icc", [None, "unknown", "-", "0"])
def test_namesakes_and_placeholder_ids_never_link(db, icc):
    shown = metadata(db, "Same Name", icc)
    donor = metadata(db, "Same Name", icc)
    career(db, donor)
    assert resolve_player_data_id(db, shown) == shown


def test_career_analytics_and_name_search_use_the_same_resolved_data(db):
    shown, donor = linked_pair(db)
    result = analytics.player_career(db.connection(), shown)
    assert result["player_id"] == shown
    assert result["batting"]["ODI"]["runs"] == 120
    assert result["bowling"]["ODI"]["wickets"] == 11
    assert result["impact"]["ODI"]["impact_score"] is not None
    result = players.list_players(format="International", role=None, country=None,
        search="Bhuvneshwar Kumar", sort_by="impact_score", sort_order="desc",
        limit=50, offset=0, full_members_only=False, recent_only=False,
        competition=None, season=None, compact=False, db=db)
    assert result["total"] == 1 and result["players"][0]["id"] == donor
    assert result["players"][0]["career_runs"] == 200


def test_retired_full_member_search_uses_national_affiliation_without_changing_ipl_team(db):
    shown, donor = linked_pair(db, "Shane Watson", "SR Watson", "3355")
    national, franchise = str(uuid4()), str(uuid4())
    db.execute(text("INSERT INTO teams (id,canonical_name,short_name) VALUES (:national,'Australia','AUS'),(:franchise,'Royal Challengers Bangalore','RCB')"), {"national": national, "franchise": franchise})
    db.execute(text("UPDATE players SET country='',team_id=:franchise WHERE id=:donor"), {"franchise": franchise, "donor": donor})
    for fmt in ("Test", "ODI", "T20I", "T20"):
        db.execute(text("""INSERT INTO player_team_affiliations
            (id,player_id,team_id,format,is_current) VALUES (:id,:pid,:team,:fmt,true)"""),
            {"id": str(uuid4()), "pid": donor, "team": franchise if fmt == "T20" else national, "fmt": fmt})
    for fmt, runs in [("International", 200), ("ODI", 120), ("Test", 80), ("T20", 200)]:
        result = players.list_players(format=fmt, role=None, country=None,
            search="Shane Watson", sort_by="impact_score", sort_order="desc",
            limit=50, offset=0, full_members_only=True, recent_only=False,
            competition=None, season=None, compact=False, db=db)
        assert result["total"] == 1
        player = result["players"][0]
        assert player["id"] == donor
        assert player["team_name"] == ("Royal Challengers Bangalore" if fmt == "T20" else "Australia")
        assert player["national_team"] == "Australia"
        assert player["career_runs"] == runs
        assert player["impact_score"] == players.get_player(shown, fmt, db)["impact_score"]
    franchise_row, = player_statistics.player_population(db, "T20", player_id=donor, use_cache=False)
    assert franchise_row["team_name"] == "Royal Challengers Bangalore"
    assert franchise_row["career_runs"] == 200
    # Retired records remain absent from a rolling recent-only roster.
    assert player_statistics.player_population(db, "International", recent_only=True,
        full_members_only=True, player_id=donor, use_cache=False) == []


def test_compact_history_and_analytics_resolve_source_without_repeating_innings(db):
    shown, donor = linked_pair(db)
    mid, iid = str(uuid4()), str(uuid4())
    team, opponent, venue = str(uuid4()), str(uuid4()), str(uuid4())
    db.execute(text("INSERT INTO teams (id,canonical_name,short_name) VALUES (:id,'India','IND'),(:opponent,'England','ENG')"), {"id": team, "opponent": opponent})
    db.execute(text("INSERT INTO venues (id,name) VALUES (:id,'Test Ground')"), {"id": venue})
    db.execute(text("INSERT INTO matches (id,match_date,format,is_live,result_type,venue_id) VALUES (:id,'2020-01-01','ODI',false,'win',:venue)"), {"id": mid, "venue": venue})
    db.execute(text("INSERT INTO innings (id,match_id,innings_number,batting_team_id,bowling_team_id) VALUES (:id,:mid,1,:team,:opponent)"), {"id": iid, "mid": mid, "team": team, "opponent": opponent})
    db.execute(text("""INSERT INTO match_batting_summary
        (id,match_id,innings_id,player_id,batting_team_id,runs,balls,batting_position)
        VALUES (:id,:mid,:iid,:pid,:team,40,35,6)"""),
        {"id": str(uuid4()), "mid": mid, "iid": iid, "pid": donor, "team": team})
    conn = db.connection()
    assert analytics.player_by_year(conn, shown, "ODI")[0]["runs"] == 40
    assert analytics.player_by_competition(conn, shown, "ODI")[0]["runs"] == 40
    assert analytics.player_by_season(conn, shown, "ODI")[0]["runs"] == 40
    assert analytics.player_match_history(conn, shown, "ODI")[0]["runs"] == 40
    assert analytics.player_at_venue(conn, shown, "ODI")[0]["runs"] == 40
    assert analytics.player_vs_opponent(conn, shown, "ODI")[0]["runs"] == 40
    assert analytics.player_career_progression(conn, shown, "ODI")[0]["cumulative_runs"] == 40
    # The independent official career aggregate is retained: no scorecard
    # backfill is added on top of an overlapping precomputed career.
    assert players.get_player(shown, "ODI", db)["runs"] == 120


def test_bulk_resolver_does_not_issue_one_query_per_search_match(db):
    pairs = [linked_pair(db, f"Readable {n}", f"Abbrev {n}", str(50000 + n)) for n in range(80)]
    statements = []
    # Exclude the one-time schema compatibility probe from identity query work.
    from backend.services.career_records import records_available
    records_available(db)
    bind = db.get_bind()
    def record(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)
    event.listen(bind, "before_cursor_execute", record)
    try:
        result = resolve_player_data_ids(db, [shown for shown, _donor in pairs])
    finally:
        event.remove(bind, "before_cursor_execute", record)
    assert result == dict(pairs)
    # Link discovery is indexed and batched, independent of the eighty aliases.
    assert len(statements) <= 5
    assert all("EXISTS" in statement for statement in statements)


def test_reviewed_register_link_guards_names_and_conflicting_ids(db, monkeypatch):
    shown, donor = linked_pair(db, icc=None)
    monkeypatch.setattr(player_identity, "PLAYER_DATA_LINKS", {
        shown: {"source_id": donor, "name": "Bhuvneshwar Kumar", "source_name": "B Kumar"},
    })
    assert resolve_player_data_id(db, shown) == donor
    db.execute(text("UPDATE players SET canonical_name='Renamed identity' WHERE id=:pid"), {"pid": donor})
    assert resolve_player_data_id(db, shown) == shown
    db.execute(text("UPDATE players SET canonical_name='B Kumar',icc_id='111' WHERE id=:pid"), {"pid": donor})
    db.execute(text("UPDATE players SET icc_id='222' WHERE id=:pid"), {"pid": shown})
    assert resolve_player_data_id(db, shown) == shown


def test_role_fallback_uses_canonical_profile_metadata(db, monkeypatch):
    shown, donor = linked_pair(db, "Reviewed Allrounder", "RA Allrounder", None)
    db.execute(text("UPDATE players SET role='allrounder' WHERE id=:pid"), {"pid": shown})
    monkeypatch.setattr(player_identity, "PLAYER_DATA_LINKS", {
        shown: {"source_id": donor, "name": "Reviewed Allrounder", "source_name": "RA Allrounder"},
    })
    seen = []
    def classify(_db, row):
        seen.append(row)
        return {"role_label": "Bowling Allrounder", "primary_skill": "bowling"}
    monkeypatch.setattr(players, "profile_role_fields", classify)
    result = players.get_player(shown, "International", db)
    assert seen[0]["id"] == donor
    assert seen[0]["role"] == "batsman" and seen[0]["name"] == "RA Allrounder"
    assert result["id"] == result["canonical_id"] == donor
    assert result["requested_id"] == shown and result["name"] == "RA Allrounder"
    assert result["primary_skill"] == "bowling"


def test_head_to_head_and_profile_matchups_use_verified_data_and_echo_requested_ids(db):
    batter, batter_source = linked_pair(db, "Shane Watson", "SR Watson", "3355")
    bowler, bowler_source = linked_pair(db)
    for identifier, published in ((batter_source, "Shane Watson"), (bowler_source, "Bhuvneshwar Kumar")):
        db.execute(text("UPDATE players SET full_name=:name WHERE id=:id"), {"name": published, "id": identifier})
    for fmt, runs in [("ODI", 30), ("Test", 20), ("T20", 10)]:
        db.execute(text("""INSERT INTO batter_bowler_matchups
            (id,batter_id,bowler_id,format,total_balls,total_runs,total_wickets,dot_balls,boundaries,sixes)
            VALUES (:id,:batter,:bowler,:fmt,20,:runs,1,8,3,1)"""),
            {"id": str(uuid4()), "batter": batter_source, "bowler": bowler_source,
             "fmt": fmt, "runs": runs})
    result = matchups.get_matchup(batter, bowler, "International", db)
    assert result["batter_id"] == batter and result["bowler_id"] == bowler
    assert result["batter_name"] == "Shane Watson" and result["bowler_name"] == "Bhuvneshwar Kumar"
    assert result["total_runs"] == 50 and result["total_balls"] == 40
    assert matchups.get_matchup(batter, bowler, "T20", db)["total_runs"] == 10
    assert players.get_player_matchups(batter, "batting", "ODI", db)["matchups"][0]["total_runs"] == 30
    assert players.get_player_matchups(bowler, "bowling", "ODI", db)["matchups"][0]["total_runs"] == 30
    empty = matchups.get_matchup(batter, bowler, "T20I", db)
    assert empty["total_runs"] == 0 and empty["batter_id"] == batter
