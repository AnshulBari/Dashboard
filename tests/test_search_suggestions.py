"""Autocomplete resolves identities and editions without calculating stats."""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from setup import _create_sqlite_schema
from backend.routes import search
from backend.utils.database import get_db


@pytest.fixture
def catalog(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    raw = engine.raw_connection()
    _create_sqlite_schema(raw)
    raw.execute("""CREATE TABLE player_name_mappings
        (id TEXT PRIMARY KEY, player_id TEXT, name_variant TEXT, source TEXT)""")
    raw.commit()
    raw.close()
    statements = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cursor, sql, _p, _ctx, _many: statements.append(sql))
    monkeypatch.setattr(search, "get_player_image_url", lambda *_args: None)
    with Session(engine) as db:
        for team in ("India", "England", "Chennai Super Kings", "Scotland"):
            db.execute(text("INSERT INTO teams (id, canonical_name, short_name, country) VALUES (:team, :team, :team, :team)"), {"team": team})
        app = FastAPI()
        app.include_router(search.router, prefix="/api/search")
        app.dependency_overrides[get_db] = lambda: db
        yield db, TestClient(app), statements
    engine.dispose()


def player(db, name, *, full_name=None, country="India", team="India", active=True, aliases=()):
    pid = str(uuid4())
    db.execute(text("""INSERT INTO players
        (id, canonical_name, full_name, country, team_id, role, is_active)
        VALUES (:id, :name, :full, :country, :team, 'batsman', :active)"""),
        {"id": pid, "name": name, "full": full_name, "country": country, "team": team, "active": active})
    for alias in aliases:
        db.execute(text("""INSERT INTO player_name_mappings (id, player_id, name_variant, source)
            VALUES (:id, :player, :name, 'test')"""),
            {"id": str(uuid4()), "player": pid, "name": alias})
    return pid


def competition(db, name="ICC Cricket World Cup", fmt="ODI", editions=("2019", "2023")):
    cid = str(uuid4())
    db.execute(text("INSERT INTO competitions (id, name, format) VALUES (:id, :name, :fmt)"),
               {"id": cid, "name": name, "fmt": fmt})
    seasons = {}
    for season in editions:
        sid = seasons[season] = str(uuid4())
        db.execute(text("INSERT INTO seasons (id, competition_id, name) VALUES (:id, :cid, :season)"),
                   {"id": sid, "cid": cid, "season": season})
        db.execute(text("""INSERT INTO matches
            (id, external_id, season_id, competition_id, match_date, format)
            VALUES (:id, :id, :sid, :cid, '2023-11-19', :fmt)"""),
            {"id": str(uuid4()), "sid": sid, "cid": cid, "fmt": fmt})
    return cid, seasons


def suggestions(client, term, fmt="International"):
    response = client.get("/api/search/suggestions", params={"q": term, "format": fmt})
    assert response.status_code == 200, response.text
    return response.json()["suggestions"]


def test_exact_then_prefix_then_contains_are_stable(catalog):
    db, client, _ = catalog
    inside = player(db, "Joe Root", country="England", team="England")
    prefix = player(db, "Root Junior")
    exact = player(db, "Root")
    result = suggestions(client, "Root")
    assert [row["id"] for row in result] == [exact, prefix, inside]


def test_readable_names_rank_before_initial_variants_without_hiding_them(catalog):
    db, client, _ = catalog
    abbreviated = player(db, "JE Root", country="England", team="England")
    canonical = player(db, "Joe Root", country="England", team="England")
    result = suggestions(client, "Root")
    assert [row["id"] for row in result] == [canonical, abbreviated]
    assert suggestions(client, "JE Root")[0]["id"] == abbreviated


def test_active_players_win_relevance_ties_but_retired_exact_matches_still_lead(catalog):
    db, client, _ = catalog
    retired = player(db, "Alex Kumar", active=False)
    active = player(db, "Zane Kumar", active=True)
    assert [r["id"] for r in suggestions(client, "Kumar")] == [active, retired]
    assert suggestions(client, "Alex Kumar")[0]["id"] == retired


def test_source_aliases_return_one_canonical_retired_player(catalog):
    db, client, _ = catalog
    pid = player(db, "MS Dhoni", full_name="Mahendra Singh Dhoni", active=False,
                 team="Chennai Super Kings", aliases=("M S Dhoni", "Dhoni"))
    result = suggestions(client, "M S Dhoni")
    assert len(result) == 1
    assert result[0]["id"] == pid
    assert result[0]["label"] == "Mahendra Singh Dhoni"
    assert result[0]["subtitle"] == "India · Batter"
    assert "Chennai" not in str(result)


def test_national_affiliation_is_used_when_country_missing(catalog):
    db, client, _ = catalog
    pid = player(db, "MS Dhoni", country=None, team="Chennai Super Kings")
    db.execute(text("""INSERT INTO player_team_affiliations
        (id, player_id, team_id, format) VALUES (:id, :pid, 'India', 'ODI')"""),
        {"id": str(uuid4()), "pid": pid})
    assert suggestions(client, "Dhoni")[0]["subtitle"] == "India · Batter"


def test_full_member_affiliation_overrides_historical_representative_country(catalog):
    db, client, _ = catalog
    pid = player(db, "MS Dhoni", country="Asia XI", team="Chennai Super Kings")
    db.execute(text("""INSERT INTO player_team_affiliations
        (id, player_id, team_id, format) VALUES (:id, :pid, 'India', 'ODI')"""),
        {"id": str(uuid4()), "pid": pid})
    assert suggestions(client, "Dhoni")[0]["subtitle"] == "India · Batter"


@pytest.mark.parametrize("fmt,suffix", [("Test", "?format=Test"), ("ODI", "?format=ODI"),
                                       ("T20I", "?format=T20I"), ("T20", ""), ("International", "")])
def test_player_links_keep_international_format_and_ipl_profile_default(catalog, fmt, suffix):
    db, client, _ = catalog
    pid = player(db, "Virat Kohli")
    assert suggestions(client, "Kohli", fmt)[0]["href"] == f"/players/{pid}{suffix}"


def test_cwc_abbreviation_and_edition_resolve(catalog):
    db, client, _ = catalog
    cid, seasons = competition(db)
    result = suggestions(client, "CWC 23")
    assert len(result) == 1
    assert result[0]["kind"] == "competition"
    assert result[0]["label"] == "ICC Cricket World Cup 2023"
    assert result[0]["href"] == f"/competitions/{cid}?season={seasons['2023']}"
    assert suggestions(client, "cw")[0]["label"].endswith("2023")


def test_editions_are_unique_and_no_unplayed_seasons_are_suggested(catalog):
    db, client, _ = catalog
    cid, _ = competition(db, "Indian Premier League", "T20", ("2024", "2025", "2026", "2027"))
    db.execute(text("INSERT INTO seasons (id, competition_id, name) VALUES (:id, :cid, '2099')"),
               {"id": str(uuid4()), "cid": cid})
    result = suggestions(client, "IPL")
    assert len(result) == 3
    assert [row["label"].split()[-1] for row in result] == ["2027", "2026", "2025"]
    assert len({row["id"] for row in result}) == 3


def test_explicit_tournament_alias_precedes_incidental_player_name_substring(catalog):
    db, client, _ = catalog
    player(db, "HB Shipley")
    competition(db, "Indian Premier League", "T20", ("2026",))
    result = suggestions(client, "IPL")
    assert result[0]["kind"] == "competition"
    assert result[-1]["label"] == "HB Shipley"


def test_empty_and_literal_wildcard_inputs_do_not_match_everything(catalog):
    db, client, _ = catalog
    player(db, "Virat Kohli")
    competition(db)
    for query in ("No such person", "' OR 1=1 --", "%%", "__", "  "):
        assert suggestions(client, query) == []
    assert suggestions(client, "  kohli  ")[0]["label"] == "Virat Kohli"


def test_results_are_bounded_and_do_not_query_heavy_stat_tables(catalog):
    db, client, statements = catalog
    for index in range(20):
        player(db, f"Cup player {index:02}")
    competition(db)
    # Compatibility discovery is cached once per engine; the serving path is
    # still one identity query and one small competition metadata query.
    suggestions(client, "cup")
    statements.clear()
    result = suggestions(client, "cup")
    assert len([r for r in result if r["kind"] == "player"]) == 5
    assert len(result) <= 8
    sql = "\n".join(statements).lower()
    assert all(table not in sql for table in ("player_form", "player_batting_stats", "match_batting_summary", "deliveries"))
    assert len(statements) == 2


def test_query_and_format_validation(catalog):
    _, client, _ = catalog
    for query in ("a", "x" * 101):
        assert client.get("/api/search/suggestions", params={"q": query}).status_code == 422
    assert client.get("/api/search/suggestions", params={"q": "Kohli", "format": "bad"}).status_code == 400
