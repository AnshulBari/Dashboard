"""Metadata is independently sourced and conflicting identities never earn totals."""
from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from backend.services.career_metadata import career_spans, merge_profile, profile_metadata, save_profile_metadata
from backend.services.career_records import career_ctes, clear_schema_cache
from backend.services.player_statistics import player_population, clear_population_cache
from backend.routes.players import get_player
from backend.services.career_health import career_health_snapshot
from data_pipeline.ingestion.scheduled_careers import _claim


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    clear_schema_cache(); clear_population_cache()
    with Session(engine) as session:
        yield session
    clear_schema_cache(); clear_population_cache(); engine.dispose()


def player(db):
    pid = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name,role,icc_id) VALUES(:id,'Test Bowler','batsman','999')"), {"id": pid})
    return pid


def payload(role="bowler", representation="profile", checked="2026-12-24T08:00:00+00:00"):
    return {"checked_at": checked, "profile_fields": {"role": role, "batting_style": "Right-hand bat"},
            "profile_fields_source": {"source": "ICC", "source_player_id": "999", "source_url": "https://www.icc-cricket.com/players/999", "representation": representation}}


def test_verified_metadata_materializes_role_with_real_source_without_fabricated_debut(db):
    pid = player(db)
    assert save_profile_metadata(db, pid, payload())
    result = get_player(pid, "Test", db)
    assert result["role"] == "bowler" and result["primary_skill"] == "bowling"
    assert result["role_source"] == "published"
    assert result["profile_source_url"] == "https://www.icc-cricket.com/players/999"
    assert result["career_spans"] == []
    assert profile_metadata(db, pid)["profile_field_sources"]["role"]["source_player_id"] == "999"


def test_catalog_cannot_downgrade_detail_or_advance_data_revision_on_unchanged_check():
    first = merge_profile(None, payload(), now="2026-12-24T09:00:00+00:00")
    same = merge_profile(first, payload(checked="2026-12-25T08:00:00+00:00"))
    assert same["fingerprint"] == first["fingerprint"]
    assert same["data_updated_at"] == first["data_updated_at"]
    assert same["source_checked_at"] != first["source_checked_at"]
    catalog = merge_profile(first, payload(role="batsman", representation="catalog"))
    assert json.loads(catalog["fields"])["role"] == "bowler"


def test_small_legacy_adapters_keep_their_existing_cte_contract():
    class Adapter:
        def get_bind(self):
            return None
    assert "player_batting_stats" in career_ctes(Adapter())


def test_held_identity_cannot_receive_catalog_stats_or_impact(db):
    pid = player(db)
    db.execute(text("""INSERT INTO player_batting_stats(id,player_id,format,period,matches,innings,runs,not_outs,balls_faced)
        VALUES(:id,:pid,'Test','career',100,180,9000,10,17000)"""), {"id": str(uuid4()), "pid": pid})
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES(:id,'Namesakes require a split','{}',:now)"),
               {"id": pid, "now": datetime.now(timezone.utc).isoformat()})
    assert player_population(db, "Test", use_cache=False) == []
    profile = get_player(pid, "Test", db)
    assert profile["runs"] is None and profile["impact_score"] is None
    assert profile["identity_review"]["status"] == "under_review"
    assert db.execute(text("SELECT runs FROM player_batting_stats WHERE player_id=:id"), {"id": pid}).scalar() == 9000
    health = career_health_snapshot(db, use_cache=False)
    assert health["coverage"]["identity_reviews"] == 1
    db.execute(text("""INSERT INTO career_sync_players(player_id,source_player_id,source_url,source_name,identity_method,
        identity_evidence,next_check_at,attempts) VALUES(:id,'999','https://example.com/999','Test Bowler','reviewed','{}','2020-01-01',0)"""), {"id": pid})
    assert _claim(db, 20, datetime.now(timezone.utc), False) == []


def test_aggregate_span_exposes_only_verified_dates_in_selected_formats(db):
    pid = player(db)
    assert career_spans(db, pid, "International") == []
    for fmt, scope, first, last in (("Test", "international", "1989-11-15", "2013-11-14"), ("T20", "ipl", "2008-05-14", "2013-05-26")):
        db.execute(text("""INSERT INTO player_career_records(player_id,format,scope,source,source_player_id,source_url,source_name,
            source_checked_at,data_updated_at,fingerprint,matches,batting_innings,not_outs,runs,bowling_innings,wickets,
            missing_fields,impact_ready,first_match_date,last_match_date)
            VALUES(:pid,:fmt,:scope,'ICC','999','https://example.com/999','Test Bowler','2026-12-24','2026-12-24','hash',
            100,180,10,9000,1,0,'[]',true,:first,:last)"""), {"pid": pid, "fmt": fmt, "scope": scope, "first": first, "last": last})
    international, = career_spans(db, pid, "International")
    assert international["format"] == "Test" and international["first_match_date"] == "1989-11-15"
    ipl, = career_spans(db, pid, "T20")
    assert ipl["first_match_date"] == "2008-05-14"
