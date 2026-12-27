"""Profile classification notices distinguish valid players from identity holds."""
import json

from sqlalchemy import text

from backend.routes.players import get_player
from backend.services.career_records import clear_schema_cache
from backend.services.player_statistics import clear_population_cache
from test_career_reads import db, legacy, player, source  # noqa: F401
from test_career_quality import card


def reviewed_fixture(db, pid):
    match_id = card(db, pid, "T20I", date="2024-03-17")
    db.execute(text("""INSERT INTO match_classification_reviews(match_id,scope,reason,evidence,reviewed_at)
        VALUES(:id,'unofficial_t20',:reason,:evidence,'2026-12-27')"""),
               {"id": match_id, "reason": "The reviewed African Games fixture has no international status.",
                "evidence": json.dumps({"source_urls": ["https://example.com/public-classification"],
                                        "private": "must-not-leak"})})
    clear_schema_cache()
    clear_population_cache()
    return match_id


def test_valid_player_gets_classification_notice_and_unknown_totals_not_identity_hold(db):
    pid = player(db, "University Player")
    legacy(db, pid, "T20I")
    match_id = reviewed_fixture(db, pid)
    result = get_player(pid, "T20I", db)
    assert result["name"] == "University Player" and result["identity_review"] is None
    assert result["runs"] is result["matches"] is result["innings"] is None
    assert result["impact_score"] is None
    assert result["impact_details"]["eligibility_status"] == "match_classification_review"
    assert result["classification_review"]["withheld_formats"] == ["T20I"]
    assert result["classification_review"]["match_ids"] == [match_id]
    assert result["classification_review"]["source_urls"] == ["https://example.com/public-classification"]
    assert result["career_coverage"]["withheld_formats"] == ["T20I"]
    assert result["career_coverage"]["scope_note"] == result["scope_note"]
    assert "non-international" in result["scope_note"]
    assert "identity" not in result["scope_note"].lower()
    assert "must-not-leak" not in json.dumps(result, default=str)


def test_published_full_career_totals_and_impact_remain_unchanged(db):
    pid = player(db)
    source(db, pid, "T20I")
    before = get_player(pid, "T20I", db)
    reviewed_fixture(db, pid)
    after = get_player(pid, "T20I", db)
    assert after["runs"] == before["runs"] == 1000
    assert after["bowling"]["wickets"] == before["bowling"]["wickets"] == 30
    assert after["impact_score"] == before["impact_score"]
    assert after["career_coverage"]["complete"] is True
    assert after["career_coverage"]["scope"] == "full_career"
    assert after["classification_review"]["withheld_formats"] == []
    assert "verified full-career totals shown here remain available" in after["scope_note"]


def test_mixed_international_scope_keeps_verified_formats_and_identifies_withheld_format(db):
    pid = player(db)
    source(db, pid, "ODI")
    legacy(db, pid, "T20I")
    reviewed_fixture(db, pid)
    result = get_player(pid, "International", db)
    assert result["runs"] == 1000 and result["impact_score"] is not None
    assert result["career_coverage"]["complete"] is False
    assert result["career_coverage"]["withheld_formats"] == ["T20I"]
    assert [source["format"] for source in result["career_coverage"]["sources"]] == ["ODI"]
    assert result["identity_review"] is None


def test_unaffected_profile_format_has_no_classification_notice(db):
    pid = player(db)
    source(db, pid, "Test")
    reviewed_fixture(db, pid)
    result = get_player(pid, "Test", db)
    assert result["scope_note"] is result["classification_review"] is None
    assert result["career_coverage"]["complete"] is True


def test_older_schema_keeps_profiles_readable_without_classification_table(db):
    pid = player(db)
    source(db, pid, "ODI")
    db.execute(text("DROP TABLE match_classification_reviews"))
    clear_schema_cache()
    clear_population_cache()
    result = get_player(pid, "ODI", db)
    assert result["scope_note"] is result["classification_review"] is None
    assert result["runs"] == 1000
