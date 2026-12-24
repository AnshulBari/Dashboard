"""Bulk biographies retain verified detail without per-player round trips."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.services.career_metadata import save_profile_metadata
from backend.services.career_records import clear_schema_cache
from backend.utils.database import Base
from data_pipeline.ingestion import profile_metadata
from data_pipeline.ingestion.profile_metadata import save_profiles_metadata


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    clear_schema_cache()
    with Session(engine) as session:
        yield session
    clear_schema_cache()
    engine.dispose()


def player(db, number=1):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name,country,role) VALUES (:id,:name,'India','batsman')"),
        {"id": pid, "name": f"Player {number}"})
    return pid


def payload(fields=None, *, source="ICC", representation="profile", checked="2026-12-24T12:00:00+00:00"):
    return {"checked_at": checked,
        "profile_fields": fields if fields is not None else {"role": "allrounder", "batting_style": "Right-hand bat",
            "bowling_style": "Right-arm fast", "bowling_type": "pace", "date_of_birth": "1952-10-05"},
        "profile_fields_source": {"source": source, "source_player_id": "1555",
            "source_url": "https://www.icc-cricket.com/players/1555", "representation": representation}}


def profiles(db):
    return [dict(row) for row in db.execute(text("SELECT * FROM player_profile_records ORDER BY player_id")).mappings()]


def materialized(db, pid):
    return dict(db.execute(text("SELECT role,batting_style,bowling_style,bowling_type,date_of_birth FROM players WHERE id=:id"),
        {"id": pid}).mappings().one())


def test_bulk_batches_once_per_80_players_with_only_one_profile_preload(db):
    items = [(player(db, i), payload()) for i in range(161)]
    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("SELECT player_id,") or statement.startswith("INSERT INTO player_profile_records") or statement.startswith("UPDATE players SET"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        assert save_profiles_metadata(db, items) == 161
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
    assert len([s for s in statements if s.startswith("SELECT")]) == 1
    assert len([s for s in statements if s.startswith("INSERT")]) == 3
    assert len([s for s in statements if s.startswith("UPDATE")]) == 3
    assert len(profiles(db)) == 161
    assert materialized(db, items[-1][0])["date_of_birth"] == "1952-10-05"


def test_replay_keeps_revision_but_refreshes_verified_checked_time(db):
    pid = player(db)
    assert save_profiles_metadata(db, [(pid, payload())]) == 1
    before = profiles(db)[0]
    later = payload(checked="2026-12-25T12:00:00+00:00")
    assert save_profiles_metadata(db, [(pid, later)]) == 0
    after = profiles(db)[0]
    assert after["fingerprint"] == before["fingerprint"]
    assert after["data_updated_at"] == before["data_updated_at"]
    assert after["source_checked_at"] == "2026-12-25T12:00:00+00:00"
    assert materialized(db, pid) == payload()["profile_fields"]


def test_empty_missing_and_lower_priority_fields_do_not_overwrite_verified_facts(db):
    pid = player(db)
    detailed = payload({"role": "allrounder", "role_detail": "bowling_allrounder", "bowling_style": "Right-arm fast"})
    save_profiles_metadata(db, [(pid, detailed)])
    catalog = payload({"role": "batsman", "role_detail": "batting_allrounder", "bowling_style": "", "date_of_birth": "1952-10-05"}, representation="catalog")
    assert save_profiles_metadata(db, [(pid, catalog)]) == 1  # DOB fills a previously unknown field.
    row = profiles(db)[0]
    facts, sources = json.loads(row["fields"]), json.loads(row["field_sources"])
    assert facts == {"role": "allrounder", "role_detail": "bowling_allrounder", "bowling_style": "Right-arm fast", "date_of_birth": "1952-10-05"}
    assert sources["role"]["representation"] == "profile"
    assert sources["date_of_birth"]["representation"] == "catalog"
    before = materialized(db, pid)
    assert save_profiles_metadata(db, [(pid, payload({"bowling_style": None}))]) == 0
    assert save_profiles_metadata(db, [(pid, payload({}))]) == 0
    assert materialized(db, pid) == before


def test_duplicate_player_payloads_merge_in_input_order_without_losing_better_detail(db):
    pid = player(db)
    catalog = payload({"role": "allrounder", "batting_style": "Right-hand bat"}, representation="catalog")
    detail = payload({"role": "allrounder", "role_detail": "batting_allrounder"}, source="Cricbuzz")
    assert save_profiles_metadata(db, [(pid, catalog), (pid, detail), (pid, catalog)]) == 1
    assert len(profiles(db)) == 1
    assert json.loads(profiles(db)[0]["fields"])["role_detail"] == "batting_allrounder"
    assert save_profiles_metadata(db, [(pid, catalog), (pid, detail), (pid, catalog)]) == 0


def test_bulk_merge_matches_individual_merge_results_and_materialization(db):
    pid = player(db)
    items = [(pid, payload({"role": "allrounder", "role_detail": "batting_allrounder"}, source="Cricbuzz")),
        (pid, payload({"role": "allrounder", "role_detail": "bowling_allrounder", "date_of_birth": "1952-10-05"}))]
    save_profiles_metadata(db, items)
    expected = profiles(db)[0]
    expected_player = materialized(db, pid)
    db.execute(text("DELETE FROM player_profile_records"))
    db.execute(text("UPDATE players SET role='batsman',batting_style=NULL,bowling_style=NULL,bowling_type=NULL,date_of_birth=NULL"))
    for owner, source in items:
        save_profile_metadata(db, owner, source)
    actual = profiles(db)[0]
    for field in ("player_id", "fields", "field_sources", "fingerprint", "source_checked_at"):
        assert actual[field] == expected[field]
    assert materialized(db, pid) == expected_player


def test_bulk_has_no_hidden_commit_and_invalid_provenance_prevents_partial_write(db):
    pid = player(db)
    db.commit()
    invalid = payload(); invalid["profile_fields_source"] = {}
    with pytest.raises(ValueError, match="provenance"):
        save_profiles_metadata(db, [(pid, payload()), (pid, invalid)])
    assert profiles(db) == []
    save_profiles_metadata(db, [(pid, payload())])
    assert len(profiles(db)) == 1
    db.rollback()
    assert profiles(db) == []
    assert materialized(db, pid)["role"] == "batsman"


def test_empty_or_unmigrated_metadata_is_a_noop(db, monkeypatch):
    assert save_profiles_metadata(db, []) == 0
    monkeypatch.setattr(profile_metadata, "metadata_available", lambda _db: False)
    assert save_profiles_metadata(db, [("unwritten", payload())]) == 0
    assert profiles(db) == []


def test_postgres_sql_uses_typed_values_and_does_not_execute_per_player():
    class Result:
        def mappings(self):
            return []

    class Bind:
        class dialect:
            name = "postgresql"

    class RecordingDB:
        def __init__(self):
            self.statements = []

        def get_bind(self):
            return Bind()

        def execute(self, statement, params):
            self.statements.append((str(statement), params))
            return Result()

    db = RecordingDB()
    row = {"player_id": str(uuid4()), "fields": "{}", "field_sources": "{}", "fingerprint": "a" * 64,
        "source_checked_at": "2026-12-24T12:00:00+00:00", "data_updated_at": "2026-12-24T12:00:00+00:00"}
    profile_metadata._upsert(db, [row, {**row, "player_id": str(uuid4())}], postgres=True)
    profile_metadata._materialize(db, [{"player_id": row["player_id"], "date_of_birth": "1952-10-05"}], postgres=True)
    insert, update = [sql for sql, _ in db.statements]
    assert "CAST(:fields_0 AS json)" in insert and "CAST(:field_sources_1 AS json)" in insert
    assert "CAST(:source_checked_at_0 AS timestamptz)" in insert
    assert "CAST(:player_id_0 AS uuid)" in update and "CAST(:date_of_birth_0 AS date)" in update
    assert "FROM (VALUES" in update and "WHERE p.id=v.player_id" in update
    assert "COALESCE(v.role, p.role)" in update
