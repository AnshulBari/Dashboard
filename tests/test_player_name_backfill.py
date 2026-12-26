"""Name migration reuses verified identities and rejects unsafe merges."""
import copy
import json
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

spec = importlib.util.spec_from_file_location("name_backfill", Path(__file__).parents[1] / "scripts/backfill_player_names.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
apply_plan, name_payload = module.apply_plan, module.name_payload
validate_links, verified_names = module.validate_links, module.verified_names
from test_career_reads import source
from test_player_statistics import db, player, bat  # noqa: F401


def binding():
    player_row = {"date_of_birth": "1981-10-14"}
    queue = {"source_name": "Gautam Gambhir", "source_player_id": "308", "source_url": "https://www.cricbuzz.com/profiles/308",
             "identity_evidence": {"method": "exact_name_country", "source_candidates": ["308"],
                 "aliases": ["G Gambhir", "Gautam Gambhir"], "country": "India"}}
    records = [{"source": "Cricbuzz", "source_player_id": "308", "source_name": "Gautam Gambhir"}]
    snapshot = {"source": "Cricbuzz", "source_player_id": "308", "source_url": queue["source_url"],
                "identity": {"name": "Gautam Gambhir", "full_name": "Gautam Gambhir", "country": "India", "date_of_birth": "1981-10-14"}}
    return player_row, queue, records, snapshot


def test_only_an_already_imported_matching_source_can_publish_a_name():
    data = binding()
    assert verified_names(*data) == {"display_name": "Gautam Gambhir", "legal_name": "Gautam Gambhir"}
    assert verified_names(data[0], data[1], [], data[3]) is None
    for change in ("source", "dob", "queue_name", "country"):
        p, q, records, snapshot = copy.deepcopy(data)
        if change == "source": snapshot["source_player_id"] = "25"
        if change == "dob": snapshot["identity"]["date_of_birth"] = "1990-10-14"
        if change == "queue_name": q["source_name"] = "Sachin Tendulkar"
        if change == "country": snapshot["identity"]["country"] = "England"
        assert verified_names(p, q, records, snapshot) is None


def reference(alias, canonical):
    return {"blocked_player_ids": [], "approved_links": [{"alias_player_id": alias, "canonical_player_id": canonical,
        "display_name": "Gautam Gambhir", "source_ids": {"ICC": "2962", "Cricbuzz": "25", "Published source": "1"}}]}


def test_reviewed_link_requires_full_source_coverage_of_every_legacy_format(db):
    canonical, alias = player(db, "G Gambhir"), player(db, "Gautam Gambhir")
    source(db, canonical, "ODI")
    db.execute(text("INSERT INTO player_batting_stats(id,player_id,format,period,matches,runs) VALUES ('legacy',:id,'Test','career',1,50)"), {"id": alias})
    records = [dict(r) for r in db.execute(text("SELECT * FROM player_career_records")).mappings()]
    with pytest.raises(ValueError, match="Full career source missing"):
        validate_links(db, reference(alias, canonical), {canonical: {}, alias: {}}, records, {})


def test_reviewed_links_reject_holds_chains_and_inconsistent_shared_innings(db):
    canonical, alias = player(db, "G Gambhir"), player(db, "Gautam Gambhir")
    ref = reference(alias, canonical)
    ref["blocked_player_ids"] = [alias]
    with pytest.raises(ValueError, match="held"):
        validate_links(db, ref, {canonical: {}, alias: {}}, [], {})
    ref["blocked_player_ids"] = []
    with pytest.raises(ValueError, match="itself be an alias"):
        validate_links(db, ref, {canonical: {}, alias: {}}, [], {canonical: "other"})
    mid = bat(db, canonical, runs=50)
    bat(db, alias, match_id=mid, runs=60)
    with pytest.raises(ValueError, match="Conflicting original innings"):
        validate_links(db, ref, {canonical: {}, alias: {}}, [], {})


def test_apply_is_idempotent_keeps_original_ids_and_does_not_add_career_totals(db):
    # This shared local-setup fixture predates the biography migration.
    db.execute(text("ALTER TABLE players ADD COLUMN date_of_birth DATE"))
    canonical, alias = player(db, "G Gambhir"), player(db, "Gautam Gambhir")
    source(db, canonical, "ODI")
    source(db, alias, "ODI")
    plan = {"items": [(pid, name_payload({"display_name": "Gautam Gambhir", "legal_name": "Gautam Gambhir"},
             "Cricbuzz", "308", "https://www.cricbuzz.com/profiles/308", "2026-12-26T12:00:00Z")) for pid in (canonical, alias)],
            "aliases": [], "copies": [], "links": reference(alias, canonical)["approved_links"]}
    before = db.execute(text("SELECT SUM(runs),COUNT(*) FROM player_career_records")).one()
    apply_plan(db, plan)
    checked = db.execute(text("SELECT created_at FROM player_identity_links")).scalar()
    assert apply_plan(db, plan) == 0
    assert db.execute(text("SELECT created_at FROM player_identity_links")).scalar() == checked
    assert db.execute(text("SELECT SUM(runs),COUNT(*) FROM player_career_records")).one() == before
    assert {str(r[0]) for r in db.execute(text("SELECT id FROM players"))} == {canonical, alias}
    assert db.execute(text("SELECT full_name FROM players WHERE id=:id"), {"id": canonical}).scalar() == "Gautam Gambhir"
