"""Targeted fills require reviewed identity and never overwrite legacy facts."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from backend.services.career_metadata import save_profile_metadata
from test_career_reads import db, player, legacy, source  # noqa: F401
from test_career_schedule import payload

spec = importlib.util.spec_from_file_location("full_member_backfill", Path(__file__).parents[1] / "scripts/backfill_full_member_careers.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fixture(db, tmp_path):
    pid = player(db, "SR Tendulkar")
    data = payload()
    data["profile_fields"] = {"date_of_birth": "1973-04-24", "role": "batsman"}
    (tmp_path / "cricbuzz-25.json").write_text(json.dumps(data))
    decision = {"player_id": pid, "catalog_name": "SR Tendulkar", "action": "fill_missing_formats", "formats": ["ODI"],
        "source_candidates": [{"source": "Cricbuzz", "source_player_id": "25", "published_name": "Sachin Tendulkar",
            "published_full_name": "Sachin Ramesh Tendulkar", "date_of_birth": "1973-04-24", "country": "India"}],
        "evidence": [{"source": "Reviewed fixture", "url": "https://example.com/player/25"}], "source_ids": {"ICC": "2962"}}
    return pid, data, decision


def test_verified_fill_is_idempotent_and_preserves_legacy_tables(db, tmp_path):
    pid, data, decision = fixture(db, tmp_path)
    legacy(db, pid)
    before = db.execute(text("SELECT * FROM player_batting_stats")).fetchall()
    plan = module.build_plan(db, [{"decisions": [decision]}], tmp_path)
    assert module.apply_plan(db, plan)["career_formats_written"] == 1
    assert db.execute(text("SELECT * FROM player_batting_stats")).fetchall() == before
    assert db.execute(text("SELECT full_name FROM players WHERE id=:id"), {"id": pid}).scalar() == "Sachin Tendulkar"
    assert db.execute(text("SELECT COUNT(*) FROM career_sync_players")).scalar() == 1
    again = module.build_plan(db, [{"decisions": [decision]}], tmp_path)
    assert module.apply_plan(db, again)["career_formats_written"] == 0
    assert db.execute(text("SELECT COUNT(*) FROM player_career_records")).scalar() == 1
    assert db.execute(text("SELECT COUNT(*) FROM career_sync_players")).scalar() == 1


def test_changed_identity_and_unpublished_format_are_rejected_before_write(db, tmp_path):
    pid, data, decision = fixture(db, tmp_path)
    for key, bad in [("country", "England"), ("date_of_birth", "1990-04-24")]:
        changed = deepcopy(data); changed["identity"][key] = bad
        (tmp_path / "cricbuzz-25.json").write_text(json.dumps(changed))
        with pytest.raises(ValueError, match="identity changed"):
            module.build_plan(db, [{"decisions": [decision]}], tmp_path)
    (tmp_path / "cricbuzz-25.json").write_text(json.dumps(data))
    decision["formats"] = ["Test"]
    with pytest.raises(ValueError, match="publish every reviewed format"):
        module.build_plan(db, [{"decisions": [decision]}], tmp_path)
    assert db.execute(text("SELECT COUNT(*) FROM player_career_records")).scalar() == 0


def test_fill_cannot_replace_existing_source_or_held_identity(db, tmp_path):
    pid, data, decision = fixture(db, tmp_path)
    source(db, pid)
    with pytest.raises(ValueError, match="cannot replace"):
        module.build_plan(db, [{"decisions": [decision]}], tmp_path)
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES (:id,'Composite','{}','2026-12-27')"), {"id": pid})
    with pytest.raises(ValueError, match="held"):
        module.build_plan(db, [{"decisions": [decision]}], tmp_path)


def test_reviewed_primary_birth_date_survives_a_later_syndicated_refresh(db, tmp_path):
    pid, data, decision = fixture(db, tmp_path)
    decision["profile_overrides"] = [{"field": "date_of_birth", "value": "1973-04-23", "source": "PCB", "source_player_id": "55558", "source_url": "https://www.pcb.com.pk/player/55558"}]
    module.apply_plan(db, module.build_plan(db, [{"decisions": [decision]}], tmp_path))
    save_profile_metadata(db, pid, {**data, "profile_fields_source": {"source": "Cricbuzz", "source_player_id": "25", "source_url": data["source_url"], "representation": "profile"}})
    assert str(db.execute(text("SELECT date_of_birth FROM players WHERE id=:id"), {"id": pid}).scalar()) == "1973-04-23"
    facts = json.loads(db.execute(text("SELECT field_sources FROM player_profile_records WHERE player_id=:id"), {"id": pid}).scalar())
    assert facts["date_of_birth"]["source"] == "PCB"
