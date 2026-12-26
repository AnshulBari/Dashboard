"""Reviewed name aliases share one profile without merging unrelated careers."""

import pytest
from sqlalchemy import text

from backend.routes import players, search
from backend.services.career_records import clear_schema_cache
from backend.services.player_identity import identity_ctes, resolve_player_data_id
from backend.services.player_statistics import player_population
from test_career_reads import source
from test_player_statistics import db, player, bat, bowl, population, api_list  # noqa: F401


def link(db, alias, canonical):
    db.execute(text("""INSERT INTO player_identity_links
        (alias_player_id,canonical_player_id,evidence,created_at)
        VALUES (:alias,:canonical,'{"method":"reviewed-provider-identity"}','2026-12-26')"""),
        {"alias": alias, "canonical": canonical})


def named_pair(db, raw="G Gambhir", display="Gautam Gambhir"):
    canonical = player(db, raw)
    alias = player(db, display)
    db.execute(text("UPDATE players SET full_name=:display WHERE id=:id"),
               {"display": display, "id": canonical})
    return canonical, alias


def test_populated_alias_and_abbreviation_open_one_verified_full_career(db):
    canonical, alias = named_pair(db)
    source(db, canonical, "ODI")
    source(db, canonical, "Test")
    source(db, alias, "ODI")
    # An overlapping duplicate full summary is not additional career output.
    db.execute(text("UPDATE player_career_records SET runs=9000 WHERE player_id=:id"), {"id": alias})
    link(db, alias, canonical)
    assert resolve_player_data_id(db, alias) == canonical
    for identifier in (canonical, alias):
        profile = players.get_player(identifier, "International", db)
        assert profile["id"] == profile["canonical_id"] == canonical
        assert profile["requested_id"] == identifier
        assert profile["name"] == profile["full_name"] == "Gautam Gambhir"
        assert profile["runs"] == 2000
        assert profile["bowling"]["wickets"] == 60
        assert players.get_player_batting(identifier, "International", "career", db)["runs"] == 2000
        assert players.get_player_bowling(identifier, "International", "career", db)["wickets"] == 60
    rows = player_population(db, "International", use_cache=False)
    assert len(rows) == 1 and rows[0]["id"] == canonical
    assert rows[0]["career_runs"] == 2000
    assert players.get_player_impact(alias, "International", db)["impact_score"] == rows[0]["impact_score"]
    # The importer and historical foreign keys retain every original record.
    assert db.execute(text("SELECT COUNT(*) FROM player_career_records")).scalar() == 3


def test_recent_alias_cards_combine_disjoint_appearances_and_deduplicate_overlap(db):
    canonical, alias = named_pair(db)
    link(db, alias, canonical)
    first = bat(db, canonical, "2026-10-01", runs=10, balls=20)
    bat(db, alias, "2026-10-01", match_id=first, runs=999, balls=999)
    bowl(db, canonical, first, "2026-10-01", wickets=1, runs=20)
    bowl(db, alias, first, "2026-10-01", wickets=9, runs=999)
    second = bat(db, alias, "2026-11-01", runs=30, balls=30)
    bowl(db, alias, second, "2026-11-01", wickets=2, runs=30)
    third = bat(db, canonical, "2026-12-01", runs=50, balls=50)
    bowl(db, canonical, third, "2026-12-01", wickets=3, runs=40)
    row, = population(db)
    assert row["id"] == canonical and row["name"] == "Gautam Gambhir"
    assert (row["matches"], row["batting_innings"], row["bowling_innings"]) == (3, 3, 3)
    assert (row["runs"], row["balls_faced"], row["wickets"], row["runs_conceded"]) == (90, 100, 6, 90)
    assert row["bowling_average"] == 15
    for identifier in (canonical, alias):
        selected, = player_population(db, "ODI", recent_only=True, player_id=identifier, use_cache=False)
        assert selected["runs"] == 90 and selected["id"] == canonical
    assert db.execute(text("SELECT COUNT(*) FROM match_batting_summary")).scalar() == 4
    assert db.execute(text("SELECT COUNT(*) FROM match_bowling_summary")).scalar() == 4


@pytest.mark.parametrize("query", ["G Gambhir", "G. Gambhir", "G.Gambhir", "Gautam Gambhir"])
def test_verified_name_variants_have_one_search_and_directory_target(db, query):
    canonical, alias = named_pair(db)
    source(db, canonical)
    source(db, alias)
    link(db, alias, canonical)
    suggestions = search._players(db, query, "International")
    assert len(suggestions) == 1
    assert suggestions[0]["id"] == canonical and suggestions[0]["label"] == "Gautam Gambhir"
    assert suggestions[0]["href"] == f"/players/{canonical}"
    result = api_list(db, search=query, recent_only=False)
    assert result["total"] == 1
    assert result["players"][0]["id"] == canonical
    assert result["players"][0]["name"] == "Gautam Gambhir"


@pytest.mark.parametrize("query", ["S R Tendulkar", "S.R.Tendulkar", "Sachin Tendulkar"])
def test_spacing_variants_only_resolve_existing_verified_strings(db, query):
    canonical = player(db, "SR Tendulkar")
    db.execute(text("UPDATE players SET full_name='Sachin Tendulkar' WHERE id=:id"), {"id": canonical})
    source(db, canonical)
    suggestions = search._players(db, query, "International")
    assert len(suggestions) == 1 and suggestions[0]["id"] == canonical
    assert suggestions[0]["label"] == "Sachin Tendulkar"
    assert api_list(db, search=query, recent_only=False)["total"] == 1


def test_namesakes_are_not_linked_by_initial_or_shared_published_id(db):
    first = player(db, "S Arora")
    second = player(db, "Sanyam Arora")
    db.execute(text("UPDATE players SET icc_id='100' WHERE id IN (:one,:two)"), {"one": first, "two": second})
    source(db, first)
    source(db, second)
    assert resolve_player_data_id(db, first) == first
    assert resolve_player_data_id(db, second) == second
    assert {row["id"] for row in search._players(db, "Arora", "International")} == {first, second}
    assert len(player_population(db, "ODI", use_cache=False)) == 2


def test_malformed_cycles_and_review_holds_fail_closed(db):
    first, second = named_pair(db)
    third = player(db, "Other Player")
    source(db, first)
    source(db, second)
    source(db, third)
    link(db, first, second)
    link(db, second, first)
    assert resolve_player_data_id(db, first) == first
    assert resolve_player_data_id(db, second) == second
    db.execute(text("DELETE FROM player_identity_links"))
    link(db, second, third)
    db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
        VALUES (:id,'Ambiguous published identity','{}','2026-12-26')"""), {"id": third})
    assert resolve_player_data_id(db, second) == second
    # A metadata-only alias cannot bypass the same hold through the old fallback.
    empty = player(db, "Empty metadata")
    db.execute(text("UPDATE players SET icc_id='101' WHERE id IN (:one,:two)"), {"one": empty, "two": third})
    assert resolve_player_data_id(db, empty) == empty


def test_pre_migration_database_remains_readable_without_guessing_links(db):
    canonical, alias = named_pair(db)
    source(db, canonical)
    source(db, alias)
    db.execute(text("DROP TABLE player_identity_links"))
    clear_schema_cache()
    assert resolve_player_data_id(db, alias) == alias
    assert "FROM player_identity_links" not in identity_ctes(db)
    assert players.get_player(alias, "ODI", db)["id"] == alias
    assert len(player_population(db, "ODI", use_cache=False)) == 2
