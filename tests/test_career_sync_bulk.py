"""Bulk source-identity saves preserve scheduling and transaction semantics."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from data_pipeline.ingestion.career_summaries import save_sync_identities, save_sync_identity


NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def make_identity(db, number=1, *, last_match="2026-12-20"):
    pid = str(uuid4())
    source_id = str(number)
    name = f"Verified Player {number}"
    db.execute(text("INSERT INTO players(id,canonical_name,country) VALUES (:pid,:name,'India')"), {"pid": pid, "name": name})
    payload = {"source_player_id": source_id, "source_url": f"https://public-source.example/players/{source_id}",
               "identity": {"name": name}, "formats": [{"last_match_date": last_match}]}
    evidence = {"method": "exact_name_country", "source_candidates": [source_id], "aliases": [name], "country": "India"}
    return pid, payload, evidence


def queue(db):
    return [dict(row) for row in db.execute(text("SELECT * FROM career_sync_players ORDER BY player_id")).mappings()]


def test_bulk_matches_individual_saves_and_uses_a_bounded_number_of_round_trips(db):
    identities = [make_identity(db, number) for number in range(161)]
    writes = []

    def count_writes(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("INSERT INTO career_sync_players"):
            writes.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_writes)
    try:
        assert save_sync_identities(db, identities, now=NOW) == 161
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_writes)
    assert len(writes) == 3
    expected = queue(db)
    db.execute(text("DELETE FROM career_sync_players"))
    for pid, payload, evidence in identities:
        save_sync_identity(db, pid, payload, evidence, now=NOW)
    assert queue(db) == expected


def test_latest_appearance_selects_active_or_retired_refresh_interval(db):
    active = make_identity(db, 1)
    cutoff = make_identity(db, 2, last_match=(NOW.date() - timedelta(days=365)).isoformat())
    retired = make_identity(db, 3, last_match="2013-11-14")
    unknown = make_identity(db, 4, last_match=None)
    active[1]["formats"].insert(0, {"last_match_date": "2010-01-01"})
    save_sync_identities(db, [active, cutoff, retired, unknown], now=NOW)
    rows = {row["player_id"]: row for row in queue(db)}
    for item in (active, cutoff):
        assert datetime.fromisoformat(rows[item[0]]["next_check_at"]) == NOW + timedelta(days=1)
    for item in (retired, unknown):
        assert datetime.fromisoformat(rows[item[0]]["next_check_at"]) == NOW + timedelta(days=30)
    assert rows[active[0]]["last_match_date"] == "2026-12-20"
    assert rows[unknown[0]]["last_match_date"] is None


def test_successful_replay_resets_backoff_and_replaces_reviewed_identity_metadata(db):
    item = make_identity(db)
    assert save_sync_identities(db, [item], now=NOW) == 1
    db.execute(text("UPDATE career_sync_players SET attempts=4,last_error='temporary source failure'"))
    later = NOW + timedelta(days=2)
    updated = deepcopy(item)
    updated[1].update(source_player_id="2962", source_url="https://www.icc-cricket.com/players/2962")
    updated[1]["identity"]["name"] = "Verified Full Name"
    updated[1]["formats"] = [{"last_match_date": "2026-12-24"}]
    updated[2].update(source_provider="ICC", source_candidates=["2962"], method="existing_icc_id")
    save_sync_identities(db, [updated], now=later)
    rows = queue(db)
    assert len(rows) == 1
    row = rows[0]
    assert row["source_player_id"] == "2962" and row["source_name"] == "Verified Full Name"
    assert row["source_url"] == "https://www.icc-cricket.com/players/2962"
    assert row["identity_method"] == "existing_icc_id"
    assert json.loads(row["identity_evidence"]) == updated[2]
    assert row["attempts"] == 0 and row["last_error"] is None
    assert datetime.fromisoformat(row["last_checked_at"]) == later
    assert datetime.fromisoformat(row["last_success_at"]) == later
    assert datetime.fromisoformat(row["next_check_at"]) == later + timedelta(days=1)
    # Replaying a verified batch cannot create an additional refresh entry.
    save_sync_identities(db, [updated], now=later)
    assert queue(db) == rows


def test_repeated_career_owner_uses_last_verified_identity_without_duplicate_conflicts(db):
    original = make_identity(db)
    replacement = deepcopy(original)
    replacement[1]["identity"]["name"] = "Latest Verified Name"
    others = [make_identity(db, number) for number in range(2, 83)]
    assert save_sync_identities(db, [original, *others, replacement], now=NOW) == 82
    rows = queue(db)
    assert len(rows) == 82
    assert next(row for row in rows if row["player_id"] == original[0])["source_name"] == "Latest Verified Name"


def test_bulk_participates_in_callers_transaction_and_empty_batch_has_no_writes(db):
    item = make_identity(db)
    db.commit()
    assert save_sync_identities(db, [], now=NOW) == 0
    assert queue(db) == []
    save_sync_identities(db, [item], now=NOW)
    assert len(queue(db)) == 1
    db.rollback()
    assert queue(db) == []
    assert db.execute(text("SELECT COUNT(*) FROM players")).scalar() == 1
