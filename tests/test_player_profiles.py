"""Biography imports must not confuse namesakes or manufacture technique."""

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
from backend.player_roles_snapshot import PLAYER_ROLES_SNAPSHOT
from backend.routes import players
from backend.services.player_profiles import (
    index_profiles, profile_role_fields, published_fields, resolve_profile, role_label,
)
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
    ("Batting Allrounder", "Batting Allrounder"), ("bowling_allrounder", "Bowling Allrounder"),
    ("Batting All-Rounder", "Batting Allrounder"),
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


@pytest.mark.parametrize("skill,detail", [
    ("Batting Allrounder", "batting_allrounder"),
    ("Bowling All-Rounder", "bowling_allrounder"),
])
def test_reference_retains_subtype_without_breaking_broad_role_filters(skill, detail):
    row = published()
    row["skill"] = skill
    fields = published_fields(row)
    assert fields["role"] == "allrounder"
    assert fields["role_detail"] == detail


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


def test_primary_skill_for_specialists_does_not_depend_on_batting_statistics(db):
    for role, skill, label in (("bowler", "bowling", "Bowler"), ("batsman", "batting", "Batter"),
                               ("wicketkeeper", "batting", "Wicketkeeper"), (None, None, None)):
        data = profile_role_fields(db, {"id": str(uuid4()), "role": role})
        assert data["primary_skill"] == skill
        assert data["role_label"] == label
        assert data["role_detail"] is None


@pytest.mark.parametrize("icc_id,expected", [("66799", "batting"), ("65859", "bowling"), ("57903", "bowling")])
def test_reviewed_allrounder_subtypes_take_precedence_without_catalog_positions(db, icc_id, expected):
    fields = profile_role_fields(db, {"id": str(uuid4()), "role": "allrounder", "icc_id": icc_id})
    assert fields["primary_skill"] == expected
    assert fields["role_detail"] == f"{expected}_allrounder"
    assert fields["role_source"] == "published"
    assert "cricinfo.com/ci/content/player/" in fields["role_source_url"]


def test_explicit_subtype_takes_precedence_over_reviewed_snapshot(db):
    fields = profile_role_fields(db, {"id": str(uuid4()), "role": "Bowling All-Rounder", "icc_id": "66799"})
    assert fields["primary_skill"] == "bowling"
    assert fields["role_label"] == "Bowling Allrounder"


def _position_evidence(db, positions, *, role="allrounder", live=False, when="2023-06-01"):
    pid, team = str(uuid4()), str(uuid4())
    db.execute(text("INSERT INTO players (id,canonical_name,role) VALUES (:id,'Example Player',:role)"), {"id": pid, "role": role})
    db.execute(text("INSERT INTO teams (id,canonical_name,short_name) VALUES (:id,:name,'EXM')"), {"id": team, "name": f"Example Team {team}"})
    for index, position in enumerate(positions):
        match, innings, summary = (str(uuid4()) for _ in range(3))
        db.execute(text("""INSERT INTO matches (id,external_id,match_date,format,is_live)
            VALUES (:id,:id,:when,:format,:live)"""),
            {"id": match, "when": when, "format": ("Test", "ODI", "T20I", "T20")[index % 4], "live": live})
        db.execute(text("""INSERT INTO innings (id,match_id,innings_number,batting_team_id,bowling_team_id)
            VALUES (:id,:match,1,:team,:team)"""), {"id": innings, "match": match, "team": team})
        db.execute(text("""INSERT INTO match_batting_summary
            (id,innings_id,match_id,player_id,batting_team_id,batting_position,runs,balls)
            VALUES (:id,:innings,:match,:player,:team,:position,10,10)"""),
            {"id": summary, "innings": innings, "match": match, "player": pid, "team": team, "position": position})
    return pid


@pytest.mark.parametrize("positions,skill", [([1, 2, 3, 5, 6], "batting"), ([7, 8, 7, 6, 8], "bowling")])
def test_generic_allrounders_use_lifetime_positions_with_explicit_catalog_provenance(db, positions, skill):
    pid = _position_evidence(db, positions)
    data = profile_role_fields(db, {"id": pid, "role": "allrounder"})
    assert data["primary_skill"] == skill
    assert data["role_label"] == f"{skill.title()} Allrounder"
    assert data["role_source"] == "catalog"
    assert data["role_source_url"] is None


@pytest.mark.parametrize("positions,extra", [([1, 2, 3, 4], {}), ([None, 0, -1, 12, 4, 5, 6], {}),
                                           ([1] * 5, {"live": True}), ([1] * 5, {"when": "2999-01-01"})])
def test_insufficient_invalid_or_uncompleted_position_evidence_stays_unknown(db, positions, extra):
    pid = _position_evidence(db, positions, **extra)
    data = profile_role_fields(db, {"id": pid, "role": "allrounder"})
    assert data["role_label"] == "All-rounder"
    assert data["primary_skill"] is None and data["role_detail"] is None


def test_profile_primary_skill_is_the_same_across_every_format(db, monkeypatch):
    pid = _position_evidence(db, [7, 7, 8, 6, 7])
    monkeypatch.setattr(players, "player_population", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(players, "get_player_image_url", lambda *_args: None)
    results = [players.get_player(pid, format, db) for format in ("International", "Test", "ODI", "T20I", "T20")]
    assert {row["primary_skill"] for row in results} == {"bowling"}
    assert {row["role_label"] for row in results} == {"Bowling Allrounder"}
    assert {row["role"] for row in results} == {"allrounder"}


def test_verified_aliases_share_career_evidence_without_counting_duplicate_innings(db):
    pid = _position_evidence(db, [7, 7, 8, 6, 7])
    alias = str(uuid4())
    db.execute(text("UPDATE players SET icc_id='3850' WHERE id=:pid"), {"pid": pid})
    db.execute(text("INSERT INTO players (id,canonical_name,role,icc_id) VALUES (:id,'Legacy Alias','allrounder','3850')"), {"id": alias})
    fields = profile_role_fields(db, {"id": alias, "role": "allrounder", "icc_id": "3850"})
    assert fields["primary_skill"] == "bowling"
    assert fields["role_source"] == "catalog"

    # Duplicating one innings under an old alias cannot turn two independent
    # innings into the five innings required to infer a role.
    sparse = _position_evidence(db, [1, 1])
    db.execute(text("UPDATE players SET icc_id='999999' WHERE id=:pid"), {"pid": sparse})
    sparse_alias = str(uuid4())
    db.execute(text("INSERT INTO players (id,canonical_name,role,icc_id) VALUES (:id,'Sparse Alias','allrounder','999999')"), {"id": sparse_alias})
    rows = db.execute(text("SELECT innings_id,match_id,batting_team_id,batting_position FROM match_batting_summary WHERE player_id=:pid"), {"pid": sparse}).mappings().all()
    for row in rows:
        db.execute(text("""INSERT INTO match_batting_summary (id,innings_id,match_id,player_id,batting_team_id,batting_position)
            VALUES (:id,:innings_id,:match_id,:player_id,:batting_team_id,:batting_position)"""),
            {**row, "id": str(uuid4()), "player_id": sparse_alias})
    fields = profile_role_fields(db, {"id": sparse_alias, "role": "allrounder", "icc_id": "999999"})
    assert fields["primary_skill"] is None


def test_bumrah_profile_remains_bowling_first_even_with_batting_totals(db, monkeypatch):
    pid = _position_evidence(db, [1, 2, 3, 4, 5], role="bowler")
    monkeypatch.setattr(players, "player_population", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(players, "get_player_image_url", lambda *_args: None)
    data = players.get_player(pid, "International", db)
    assert data["role_label"] == "Bowler"
    assert data["primary_skill"] == "bowling"


def test_reviewed_subtypes_keep_identity_and_source_provenance():
    snapshot = PLAYER_ROLES_SNAPSHOT
    reference = json.loads((ROOT / "data/reference/player_profiles.json").read_text(encoding="utf-8"))
    identities = {row["icc_id"] for row in reference["players"].values() if row["role"] == "allrounder"}
    for icc_id, row in snapshot["players"].items():
        assert icc_id in identities
        assert row["espn_id"].isdigit()
        assert row["role_detail"] in {"batting_allrounder", "bowling_allrounder"}
        assert row["feed_url"].endswith("/" + row["espn_id"])


def test_backfill_is_idempotent_preserves_teams_and_skips_renamed_identities(db, monkeypatch, tmp_path):
    namespace = runpy.run_path(str(ROOT / "scripts/backfill_player_profiles.py"))
    monkeypatch.setattr(namespace["tempfile"], "gettempdir", lambda: str(tmp_path))
    pid, renamed, team = str(uuid4()), str(uuid4()), str(uuid4())
    db.execute(text("INSERT INTO teams (id,canonical_name,short_name,country) VALUES (:id,'India','IND','India')"), {"id": team})
    for player_id, name in ((pid, "Hardik Pandya"), (renamed, "Different Player")):
        db.execute(text("INSERT INTO players (id,canonical_name,role,team_id) VALUES (:id,:name,'batsman',:team)"),
                   {"id": player_id, "name": name, "team": team})
    source = published()
    source["skill"] = "Batting Allrounder"
    reference = {"players": {
        pid: {"name": "Hardik Pandya", **published_fields(source)},
        renamed: {"name": "Former Name", **published_fields(published())},
    }}
    assert reference["players"][pid]["role_detail"] == "batting_allrounder"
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
    monkeypatch.setattr(players, "player_population", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(players, "get_player_image_url", lambda *_args: None)
    data = players.get_player(pid, None, db)
    assert data["batting_style"] == "Right-hand bat"
    assert data["bowling_style"] == "Right-arm medium fast"
    assert data["role_label"] == "All-rounder"
    # A numeric ID alone does not prove these particular technique fields were
    # published there. Only stored, verified per-field metadata earns a source.
    assert data["profile_source_url"] is None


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
