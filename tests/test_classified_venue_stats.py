"""Affected venues use official innings while preserving original scorecards."""
from uuid import uuid4
from sqlalchemy import text
from backend.routes import venues
from backend.services import analytics
from backend.services.classified_venue_stats import venue_stats_source
from test_match_classification import db, fixture, review, player  # noqa: F401


def test_venue_rebuild_excludes_reviewed_fixture_and_does_not_retain_guessed_phase_metrics(db):
    pid = player(db)
    excluded = fixture(db, pid)
    official = fixture(db, pid, external="official", runs=150)
    db.execute(text("UPDATE matches SET venue_id=:venue WHERE id=:id"), {"venue": excluded["venue"], "id": official["match"]})
    db.execute(text("""INSERT INTO venue_stats(id,venue_id,format,total_matches,avg_first_innings_score,pace_wickets_pct)
        VALUES (:id,:venue,'T20I',99,999,50)"""), {"id": str(uuid4()), "venue": excluded["venue"]})
    review(db, excluded["match"])
    result = venues.get_venue_analytics(excluded["venue"], "T20I", db)
    assert result["total_matches"] == 1 and result["avg_first_innings_score"] == 150
    assert result["highest_total"] == 150 and result["pace_wickets_pct"] is None
    by_format = analytics.venue_by_format(db.connection(), excluded["venue"])
    assert by_format[0]["total_matches"] == 1 and by_format[0]["avg_first_innings_score"] == 150
    assert db.execute(text("SELECT total_matches FROM venue_stats")).scalar() == 99
    assert db.execute(text("SELECT COUNT(*) FROM match_batting_summary")).scalar() == 2


def test_unaffected_venue_remains_indexed_and_zero_official_matches_has_unknown_averages(db):
    pid = player(db)
    excluded = fixture(db, pid)
    assert venue_stats_source(db, excluded["venue"]) == ("", "venue_stats")
    review(db, excluded["match"])
    result = venues.get_venue_analytics(excluded["venue"], "T20I", db)
    assert result["total_matches"] == 0 and result["avg_first_innings_score"] is None
