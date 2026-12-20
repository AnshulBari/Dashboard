"""Biography imports must not confuse namesakes or manufacture technique."""

import asyncio
import json
from pathlib import Path
import runpy
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.providers.icc_profiles import ICCProfilesProvider
from backend.routes import players
from backend.services.player_profiles import index_profiles, published_fields, resolve_profile, role_label
from backend.utils.database import Base
from setup import _create_sqlite_schema


ROOT = Path(__file__).resolve().parents[1]


def published(identifier="63751", name="Hardik Pandya", country="India", teams=("India",)):
    return {
        "id": identifier, "name": name, "full_name": name,
        "nationality": country, "batting_style_name": "Right Handed",
        "bowling_style_name": "Right-arm medium fast", "skill": "All-Rounder",
        "teams_played_for": [{"name": team} for team in teams],
    }


def resolve(name, rows, *, variants=None, nationalities=None, teams=None):
    catalog, names = index_profiles(rows)
    return resolve_profile({"canonical_name": name}, variants or set(), catalog, names,
                           teams or set(), nationalities or set())


def test_register_alias_matches_full_source_name_without_fuzzy_guessing():
    row = published()
    assert resolve("HH Pandya", [row], variants={"Hardik Pandya"}) == row
    assert resolve("H Pand", [row]) is None


def test_nationality_disambiguates_same_name_and_rejects_wrong_country():
    india = published("3852", "Rohit Sharma")
    indonesia = published("139606", "Rohit Sharma", "Indonesia")
    assert resolve("Rohit Sharma", [india, indonesia], nationalities={"India"}) == india
    assert resolve("Rohit Sharma", [indonesia], nationalities={"India"}) is None


def test_actual_franchise_disambiguates_namesakes_from_same_country():
    ipl = published("66799", "Abhishek Sharma", teams=("India", "Sunrisers Hyderabad"))
    other = published("4151", "Abhishek Sharma", teams=("India",))
    assert resolve("Abhishek Sharma", [ipl, other], nationalities={"India"},
                   teams={"India", "Sunrisers Hyderabad"}) == ipl
    assert resolve("Abhishek Sharma", [ipl, other], nationalities={"India"}) is None


def test_profile_national_team_keeps_a_shared_name_from_switching_country():
    india = published("3852", "Rohit Sharma")
    indonesia = published("139606", "Rohit Sharma", "Indonesia")
    catalog, names = index_profiles([india, indonesia])
    result = resolve_profile({"canonical_name": "Rohit Sharma", "profile_country": "India"},
                             set(), catalog, names, {"India", "Indonesia"}, {"India", "Indonesia"})
    assert result == india


def test_country_aliases_are_equivalent_without_fuzzy_identity_matching():
    usa = published("100", "Example Player", "USA")
    assert resolve("Example Player", [usa], nationalities={"United States of America"}) == usa


@pytest.mark.parametrize("skill,expected", [("All-Rounder", "All-rounder"),
    ("allrounder", "All-rounder"), ("Wicket-Keeper", "Wicketkeeper"),
    ("batsman", "Batter"), ("bowler", "Bowler"), (None, None)])
def test_human_readable_roles(skill, expected):
    assert role_label(skill) == expected


def test_batting_and_bowling_styles_are_published_values_with_canonical_roles():
    result = published_fields(published())
    assert result == {"icc_id": "63751", "batting_style": "Right-hand bat",
                      "bowling_style": "Right-arm medium fast", "bowling_type": "pace",
                      "role": "allrounder"}
    row = published()
    row.update(batting_style_name="Left Handed", bowling_style_name="Slow left-arm orthodox")
    assert published_fields(row)["batting_style"] == "Left-hand bat"
    assert published_fields(row)["bowling_type"] == "spin"


def test_unpublished_technique_is_never_inferred_from_role_or_statistics():
    row = published()
    row.update(batting_style_name="Unknown", bowling_style_name="", runs=15000, wickets=200)
    result = published_fields(row)
    assert "batting_style" not in result and "bowling_style" not in result
    assert "bowling_type" not in result


def test_provider_collects_all_pages_and_rejects_duplicate_or_incomplete_catalog(monkeypatch):
    original = httpx.Client
    requests = []
    duplicate = False

    def handler(request):
        page = int(request.url.params["page_number"])
        requests.append(page)
        data = [published("1"), published("2")] if page == 1 else [published("2" if duplicate else "3")]
        return httpx.Response(200, json={"data": data, "meta": {"count": 3}})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    provider = ICCProfilesProvider()
    provider.PAGE_SIZE = 2
    assert [row["id"] for row in provider.fetch_catalog()] == ["1", "2", "3"]
    assert requests == [1, 2]
    duplicate = True
    with pytest.raises(ValueError, match="incomplete or duplicated"):
        provider.fetch_catalog()


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    raw = engine.raw_connection()
    _create_sqlite_schema(raw)
    raw.close()
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_backfill_is_idempotent_preserves_teams_and_skips_renamed_identities(db, monkeypatch, tmp_path):
    namespace = runpy.run_path(str(ROOT / "scripts/backfill_player_profiles.py"))
    monkeypatch.setattr(namespace["tempfile"], "gettempdir", lambda: str(tmp_path))
    pid, renamed, team = str(uuid4()), str(uuid4()), str(uuid4())
    db.execute(text("INSERT INTO teams (id,canonical_name,short_name,country) VALUES (:id,'India','IND','India')"), {"id": team})
    for player_id, name in ((pid, "Hardik Pandya"), (renamed, "Different Player")):
        db.execute(text("INSERT INTO players (id,canonical_name,role,team_id) VALUES (:id,:name,'batsman',:team)"),
                   {"id": player_id, "name": name, "team": team})
    reference = {"players": {
        pid: {"name": "Hardik Pandya", **published_fields(published())},
        renamed: {"name": "Former Name", **published_fields(published())},
    }}
    first = namespace["apply_reference"](db, reference)
    assert first["updated"] == 1
    previous = json.loads(Path(first["rollback_file"]).read_text())
    assert previous[0]["previous"]["batting_style"] is None
    assert previous[0]["previous"]["role"] == "batsman"
    row = db.execute(text("SELECT role,batting_style,bowling_style,team_id FROM players WHERE id=:id"), {"id": pid}).mappings().one()
    assert row["role"] == "allrounder" and row["batting_style"] == "Right-hand bat"
    assert row["team_id"] == team
    assert db.execute(text("SELECT batting_style FROM players WHERE id=:id"), {"id": renamed}).scalar() is None
    assert namespace["apply_reference"](db, reference)["updated"] == 0


def test_profile_endpoint_exposes_technique_readable_role_and_source(db, monkeypatch):
    pid = str(uuid4())
    db.execute(text("""INSERT INTO players
        (id, canonical_name, role, batting_style, bowling_style, icc_id)
        VALUES (:id,'Hardik Pandya','allrounder','Right-hand bat','Right-arm medium fast','63751')
    """), {"id": pid})
    monkeypatch.setattr(players, "player_population", lambda *_args: [])
    monkeypatch.setattr(players, "get_player_image_url", lambda *_args: None)
    data = asyncio.run(players.get_player(pid, None, db))
    assert data["batting_style"] == "Right-hand bat"
    assert data["bowling_style"] == "Right-arm medium fast"
    assert data["role_label"] == "All-rounder"
    assert data["profile_source_url"] == "https://www.icc-cricket.com/rankings/63751/player"


def test_legacy_sqlite_catalog_gets_the_missing_profile_identity_column(monkeypatch):
    from backend.utils import database
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE players (id TEXT PRIMARY KEY, canonical_name TEXT)")
        connection.exec_driver_sql("INSERT INTO players VALUES ('old-id','Existing Player')")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "IS_SQLITE", True)
    database.init_db()
    database.init_db()
    with engine.connect() as connection:
        row = connection.execute(text("SELECT canonical_name,icc_id FROM players WHERE id='old-id'")).one()
        assert row == ("Existing Player", None)
    engine.dispose()


def test_reviewed_reference_has_consistent_styles_for_every_resolved_identity():
    reference = json.loads((ROOT / "data/reference/player_profiles.json").read_text(encoding="utf-8"))
    by_icc_id = {}
    for row in reference["players"].values():
        assert row["icc_id"].isdigit()
        fields = tuple(row.get(field) for field in ("batting_style", "bowling_style", "bowling_type", "role"))
        if row["icc_id"] in by_icc_id:
            assert by_icc_id[row["icc_id"]] == fields
        by_icc_id[row["icc_id"]] = fields
    by_name = {row["name"]: row for row in reference["players"].values()}
    assert by_name["Hardik Pandya"]["bowling_style"] == "Right-arm medium fast"
    assert by_name["Ravindra Jadeja"]["batting_style"] == "Left-hand bat"
    assert by_name["Rohit Sharma"]["icc_id"] == "3852"
