"""Tournament labels must reflect the selected edition, never a canonical IPL fallback."""

from uuid import NAMESPACE_DNS, uuid4, uuid5

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from setup import _create_sqlite_schema
from backend.models import entities  # noqa: F401 -- register compact scorecard tables
from backend.services import tournaments
from backend.utils.database import Base


def identity(value):
    return str(uuid5(NAMESPACE_DNS, f"crease-tournament-team-{value}"))


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    raw = engine.raw_connection()
    _create_sqlite_schema(raw)
    raw.close()
    Base.metadata.create_all(engine)
    monkeypatch.setattr(tournaments, "get_player_image_url", lambda *_args: None)
    with Session(engine) as session:
        for name, kind in (("India", "national"), ("England", "national"),
                           ("Australia", "national"), ("Mumbai Indians", "franchise"),
                           ("Chennai Super Kings", "franchise"),
                           ("Rising Pune Supergiants", "franchise"),
                           ("Sunrisers Hyderabad", "franchise")):
            session.execute(text("""INSERT INTO teams
                (id, canonical_name, short_name, country, team_type)
                VALUES (:id, :name, :short, :country, :kind)"""),
                {"id": identity(name), "name": name, "short": name[:3],
                 "country": name if kind == "national" else "India", "kind": kind})
        yield session
    engine.dispose()


def edition(db, name="ICC Cricket World Cup", year="2019", fmt="ODI"):
    cid, sid = identity(name), identity(f"{name}-{year}")
    if not db.execute(text("SELECT 1 FROM competitions WHERE id=:id"), {"id": cid}).scalar():
        db.execute(text("INSERT INTO competitions (id, name, format) VALUES (:id, :name, :fmt)"),
                   {"id": cid, "name": name, "fmt": fmt})
    db.execute(text("INSERT INTO seasons (id, competition_id, name) VALUES (:id, :cid, :name)"),
               {"id": sid, "cid": cid, "name": year})
    return cid, sid


def test_held_composite_never_appears_in_tournament_or_ipl_leaders(db):
    from backend.routes.players import _competition_season_players
    from backend.services.career_records import clear_schema_cache
    cid, sid = edition(db, "Indian Premier League", "2025", "T20")
    pid = player(db)
    card(db, pid, cid, sid, team="Mumbai Indians", fmt="T20", when="2025-04-01")
    db.execute(text("""INSERT INTO season_player_stats(player_id,season_id,matches,batting_innings,
        bowling_innings,runs,not_outs,balls_faced,wickets,balls_bowled,runs_conceded)
        VALUES(:pid,:sid,1,1,0,80,0,70,0,0,0)"""), {"pid": pid, "sid": sid})
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES(:id,'Namesakes','{}','2026-12-24')"), {"id": pid})
    clear_schema_cache()
    result = tournaments.tournament_dashboard(db, cid, sid)
    assert result["top_batters"] == [] and result["top_bowlers"] == []
    result = _competition_season_players(db, "IPL", "2025", "runs", "desc", 20, 0)
    assert result["players"] == []


def player(db, name="Rohit Sharma", current_team="Mumbai Indians", country="Mumbai Indians", alias=None):
    pid = identity(name)
    db.execute(text("""INSERT INTO players
        (id, canonical_name, full_name, team_id, country, role, is_active)
        VALUES (:id, :name, :name, :team, :country, 'batsman', true)"""),
        {"id": pid, "name": name, "team": identity(current_team), "country": country})
    if alias:
        db.execute(text("""INSERT INTO player_name_mappings
            (id, player_id, source, name_variant) VALUES (:id, :pid, 'reference', :name)"""),
            {"id": str(uuid4()), "pid": pid, "name": alias})
    return pid


def card(db, pid, cid, sid, team="India", *, kind="batting", fmt="ODI", number=1,
         when="2019-06-01", match_id=None):
    mid = match_id or str(uuid4())
    opposition = "England" if team == "India" else "India"
    if not db.execute(text("SELECT 1 FROM matches WHERE id=:id"), {"id": mid}).scalar():
        db.execute(text("""INSERT INTO matches
            (id, competition_id, season_id, match_date, format,
             team_a_id, team_b_id, winner_id, result_type, is_live)
            VALUES (:id, :cid, :sid, :date, :fmt, :team, :other, :team, 'win', false)"""),
            {"id": mid, "cid": cid, "sid": sid, "date": when, "fmt": fmt,
             "team": identity(team), "other": identity(opposition)})
    iid = str(uuid4())
    batting_team, bowling_team = (team, opposition) if kind == "batting" else (opposition, team)
    db.execute(text("""INSERT INTO innings
        (id, match_id, innings_number, batting_team_id, bowling_team_id, total_runs, total_wickets)
        VALUES (:id, :mid, :number, :bat, :bowl, 100, 1)"""),
        {"id": iid, "mid": mid, "number": number,
         "bat": identity(batting_team), "bowl": identity(bowling_team)})
    if kind == "batting":
        db.execute(text("""INSERT INTO match_batting_summary
            (id, match_id, innings_id, player_id, batting_team_id, runs, balls, is_not_out)
            VALUES (:id, :mid, :iid, :pid, :team, 80, 70, false)"""),
            {"id": str(uuid4()), "mid": mid, "iid": iid, "pid": pid, "team": identity(team)})
    else:
        db.execute(text("""INSERT INTO match_bowling_summary
            (id, match_id, innings_id, player_id, bowling_team_id,
             wickets, balls_bowled, runs_conceded)
            VALUES (:id, :mid, :iid, :pid, :team, 3, 60, 40)"""),
            {"id": str(uuid4()), "mid": mid, "iid": iid, "pid": pid, "team": identity(team)})
    return mid


def affiliation(db, pid, cid, year, team, fmt="ODI"):
    db.execute(text("""INSERT INTO player_team_affiliations
        (id, player_id, team_id, format, competition_id, season, is_current)
        VALUES (:id, :pid, :team, :fmt, :cid, :year, true)"""),
        {"id": str(uuid4()), "pid": pid, "team": identity(team),
         "fmt": fmt, "cid": cid, "year": year})


def test_world_cup_batter_uses_match_team_instead_of_ipl_profile_or_country(db):
    cid, sid = edition(db)
    pid = player(db)
    card(db, pid, cid, sid)
    row = tournaments._season_player_teams(db, sid)[pid]
    assert row["team_id"] == identity("India")
    assert row["team_name"] == "India"


def test_bowler_only_appearance_resolves_national_team(db):
    cid, sid = edition(db)
    pid = player(db, "Jasprit Bumrah")
    card(db, pid, cid, sid, kind="bowling")
    assert tournaments._season_player_teams(db, sid)[pid]["team_name"] == "India"


def test_historical_ipl_uses_that_seasons_franchise_not_latest_or_national_team(db):
    cid, old = edition(db, "Indian Premier League", "2016", "T20")
    _, new = edition(db, "Indian Premier League", "2026", "T20")
    pid = player(db, "MS Dhoni", "Chennai Super Kings", "India")
    card(db, pid, cid, old, "Rising Pune Supergiants", fmt="T20", when="2016-04-01")
    card(db, pid, cid, new, "Chennai Super Kings", fmt="T20", when="2026-04-01")
    assert tournaments._season_player_teams(db, old)[pid]["team_name"] == "Rising Pune Supergiants"
    assert tournaments._season_player_teams(db, new)[pid]["team_name"] == "Chennai Super Kings"


def test_other_editions_and_super_overs_cannot_supply_a_team(db):
    cid, old = edition(db)
    _, new = edition(db, year="2023")
    pid = player(db)
    card(db, pid, cid, old, team="India")
    card(db, pid, cid, old, team="Australia", number=3, when="2019-07-01")
    card(db, pid, cid, new, team="England", when="2023-11-01")
    assert tournaments._season_player_teams(db, old)[pid]["team_name"] == "India"


def test_explicit_edition_affiliation_is_a_fallback_but_cannot_override_scorecards(db):
    cid, sid = edition(db)
    recorded = player(db)
    missing = player(db, "Missing scorecard batter")
    affiliation(db, recorded, cid, "2019", "England")
    affiliation(db, missing, cid, "2019", "India")
    card(db, recorded, cid, sid, "India")
    result = tournaments._season_player_teams(db, sid)
    assert result[recorded]["team_name"] == "India"
    assert result[missing]["team_name"] == "India"


def test_affiliation_from_different_edition_is_not_a_fallback(db):
    cid, sid = edition(db)
    pid = player(db)
    affiliation(db, pid, cid, "2023", "India")
    assert pid not in tournaments._season_player_teams(db, sid)


def test_team_choice_counts_distinct_matches_then_uses_latest_date(db):
    cid, sid = edition(db)
    pid = player(db)
    shared = card(db, pid, cid, sid, team="India", when="2019-07-01")
    card(db, pid, cid, sid, team="India", kind="bowling", number=2,
         when="2019-07-01", match_id=shared)
    card(db, pid, cid, sid, team="Australia", when="2019-06-01")
    card(db, pid, cid, sid, team="Australia", when="2019-06-02")
    assert tournaments._season_player_teams(db, sid)[pid]["team_name"] == "Australia"

    other = player(db, "Edition transfer")
    card(db, other, cid, sid, team="India", when="2019-06-01")
    card(db, other, cid, sid, team="England", when="2019-07-01")
    assert tournaments._season_player_teams(db, sid)[other]["team_name"] == "England"


def test_world_cup_reference_alias_prefers_identity_present_in_that_edition(db):
    cid, sid = edition(db)
    actual = player(db, "Rohit Sharma")
    legacy = player(db, "RG Sharma")
    # This is the production mismatch: the abbreviated legacy record belongs
    # to IPL metadata, while World Cup scorecards identify Rohit Sharma.
    card(db, actual, cid, sid, team="India")
    reference = {"batting": [["RG Sharma", 9, 9, 1, 648, "140", 659, 67, 14, 1, 5]]}
    result = tournaments._official_player_rows(
        db, reference, "batting", season_teams=tournaments._season_player_teams(db, sid),
    )
    assert result[0]["id"] == actual
    assert result[0]["id"] != legacy


def test_shared_name_without_edition_evidence_cannot_replace_reference_identity(db):
    cid, sid = edition(db)
    other = player(db, "Rohit Sharma")
    legacy = player(db, "RG Sharma")
    reference = {"batting": [["RG Sharma", 9, 9, 1, 648, "140", 659, 67, 14, 1, 5]]}
    result = tournaments._official_player_rows(
        db, reference, "batting", season_teams=tournaments._season_player_teams(db, sid),
    )
    assert result[0]["id"] == legacy
    assert result[0]["id"] != other
    assert result[0]["team_name"] is None
    assert result[0]["country"] is None


def test_conflicting_edition_affiliations_do_not_leak_a_profile_franchise(db):
    cid, sid = edition(db)
    pid = player(db)
    affiliation(db, pid, cid, "2019", "India")
    affiliation(db, pid, cid, "2019", "England")
    context = tournaments._season_player_teams(db, sid)
    assert pid not in context
    row = {"id": pid, "country": "Mumbai Indians"}
    tournaments._apply_season_team(row, context)
    assert row["team_id"] is None
    assert row["team_name"] is None
    assert row["country"] is None
    # Tournament labels never rewrite the player's underlying profile.
    assert db.execute(text("SELECT country FROM players WHERE id=:id"), {"id": pid}).scalar() == "Mumbai Indians"


def test_official_reference_leaders_get_edition_teams_after_override(db, monkeypatch):
    cid, sid = edition(db)
    batter = player(db, alias="RG Sharma")
    bowler = player(db, "Jasprit Bumrah", alias="JJ Bumrah")
    card(db, batter, cid, sid)
    card(db, bowler, cid, sid, kind="bowling")
    for pid, batting, bowling in ((batter, 1, 0), (bowler, 0, 1)):
        db.execute(text("""INSERT INTO season_player_stats
            (season_id, player_id, matches, batting_innings, not_outs, runs,
             balls_faced, bowling_innings, wickets, balls_bowled, runs_conceded)
            VALUES (:sid, :pid, 1, :bat, 0, :runs, 70, :bowl, :wickets, 60, 40)"""),
            {"sid": sid, "pid": pid, "bat": batting, "bowl": bowling,
             "runs": 80 if batting else 0, "wickets": 3 if bowling else 0})
    reference = {"scheduled_matches": 48, "statistical_matches": 45, "teams_count": 10,
                 "runs": 20000, "wickets": 500,
                 "batting": [["RG Sharma", 9, 9, 1, 648, "140", 659, 67, 14, 1, 5]],
                 "bowling": [["JJ Bumrah", 9, 9, "84.0", 9, 371, 18, "4/55"]]}
    monkeypatch.setattr(tournaments, "cwc_edition", lambda *_args: reference)
    result = tournaments.tournament_dashboard(db, cid, sid)
    batting = result["top_batters"][0]
    bowling = result["top_bowlers"][0]
    assert (batting["id"], batting["runs"], batting["team_name"]) == (batter, 648, "India")
    assert (bowling["id"], bowling["wickets"], bowling["team_name"]) == (bowler, 18, "India")
    assert batting["country"] != "Mumbai Indians"
    assert bowling["country"] != "Mumbai Indians"
