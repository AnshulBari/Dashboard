"""Published names stay identity-bound and namesakes retain separate aliases."""
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.services.career_metadata import merge_profile, profile_revision, save_profile_metadata
from backend.services.career_records import clear_schema_cache
from backend.services.player_names import name_alias_rows, save_name_aliases
from backend.utils.database import Base
from data_pipeline.ingestion.profile_metadata import save_profiles_metadata


def payload(display="Sachin Tendulkar", legal="Sachin Ramesh Tendulkar", *, verified=True, source_id="25", source="Cricbuzz"):
    return {"profile_fields": {"display_name": display, "legal_name": legal},
            "profile_fields_source": {"source": source, "source_player_id": source_id,
                "source_url": f"https://www.cricbuzz.com/profiles/{source_id}",
                "representation": "profile", "name_identity_verified": verified}}


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    clear_schema_cache()
    with Session(engine) as session:
        yield session
    engine.dispose()
    clear_schema_cache()


def player(db, name="SR Tendulkar"):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name,country) VALUES (:id,:name,'India')"), {"id": pid, "name": name})
    return pid


def test_names_require_identity_proof_and_refresh_only_the_locked_provider():
    assert json.loads(merge_profile(None, payload(verified=False))["fields"]) == {}
    existing = merge_profile(None, payload())
    assert json.loads(existing["fields"])["display_name"] == "Sachin Tendulkar"
    refreshed = merge_profile(existing, payload("Sachin Tendulkar", verified=False))
    assert refreshed["fingerprint"] == existing["fingerprint"]
    unreviewed = merge_profile(existing, payload("Arjun Tendulkar", verified=False, source_id="13747"))
    assert unreviewed["fingerprint"] == existing["fingerprint"]


@pytest.mark.parametrize("save", [save_profile_metadata, lambda db, pid, source: save_profiles_metadata(db, [(pid, source)])])
def test_professional_name_materializes_without_losing_original_or_legal_search_aliases(db, save):
    pid = player(db)
    save(db, pid, payload())
    record = db.execute(text("SELECT canonical_name,full_name FROM players WHERE id=:id"), {"id": pid}).one()
    assert tuple(record) == ("SR Tendulkar", "Sachin Tendulkar")
    names = {row[0] for row in db.execute(text("SELECT name_variant FROM player_name_mappings WHERE player_id=:id"), {"id": pid})}
    assert names == {"SR Tendulkar", "Sachin Tendulkar", "Sachin Ramesh Tendulkar"}
    before = profile_revision(db)
    save(db, pid, payload())
    assert profile_revision(db) == before
    assert db.execute(text("SELECT COUNT(*) FROM player_name_mappings")).scalar() == 3


def test_same_alias_text_can_belong_to_distinct_people_and_punctuation_replay_is_idempotent(db):
    first, second = player(db, "A Smith"), player(db, "A Smith")
    save_name_aliases(db, name_alias_rows(first, ["A Smith", "A. Smith"]))
    save_name_aliases(db, name_alias_rows(second, ["A Smith"]))
    save_name_aliases(db, name_alias_rows(first, ["A. Smith"]))
    owners = {str(row[0]) for row in db.execute(text("SELECT player_id FROM player_name_mappings"))}
    assert owners == {first, second}
    assert db.execute(text("SELECT COUNT(*) FROM player_name_mappings")).scalar() == 2


def test_reviewed_link_changes_revision_without_changing_a_profile(db):
    first, second = player(db), player(db, "S Tendulkar")
    assert profile_revision(db) is None
    db.execute(text("INSERT INTO player_identity_links(alias_player_id,canonical_player_id,evidence,created_at) VALUES (:a,:c,'{}','2026-12-26T12:00:00Z')"), {"a": second, "c": first})
    assert profile_revision(db) == "2026-12-26T12:00:00Z"


def test_invalid_html_name_never_materializes(db):
    pid = player(db)
    save_profile_metadata(db, pid, payload('<a href="bad">Sachin</a>', None))
    assert db.execute(text("SELECT full_name FROM players WHERE id=:id"), {"id": pid}).scalar() is None
