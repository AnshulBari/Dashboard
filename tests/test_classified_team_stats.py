"""Classified fixtures cannot survive through cached historical team totals."""
from uuid import uuid4
from sqlalchemy import text
from backend.routes import teams
from backend.services import analytics
from backend.services.classified_team_stats import team_performance_ctes
from test_match_classification import db, fixture, review, player  # noqa: F401


def test_all_team_readers_rebuild_affected_counts_without_subtracting_old_summary(db):
    pid = player(db)
    excluded = fixture(db, pid)
    official = fixture(db, pid, external="official", runs=150)
    db.execute(text("UPDATE teams SET is_active=true"))
    review(db, excluded["match"])
    for fmt, games in (("T20I", 99), ("Test", 3), ("T20", 4)):
        db.execute(text("""INSERT INTO team_performance(id,team_id,format,period,matches,wins,losses,ties,no_results,
            batting_strength_score,bowling_strength_score,overall_strength_score)
            VALUES (:id,:team,:fmt,'career',:games,:games,0,0,0,80,70,75)"""),
            {"id": str(uuid4()), "team": excluded["team"], "fmt": fmt, "games": games})
    detail = teams.get_team(excluded["team"], "T20I", db)
    assert (detail["matches"], detail["wins"], detail["win_rate"]) == (1, 1, 100)
    assert detail["overall_strength_score"] is None
    assert detail["statistics_source"] == "official_catalog_recomputed"
    intl = teams.get_team(excluded["team"], "International", db)
    assert intl["matches"] == 4 and intl["overall_strength_score"] is None
    stats = teams.get_team_analytics(excluded["team"], "T20I", "career", db)
    assert stats["matches"] == 1 and stats["avg_first_innings_score"] == 150
    listed = teams.list_teams("T20I", "win_rate", "desc", 50, 0, False, False, db)
    assert next(r for r in listed["teams"] if r["id"] == excluded["team"])["matches"] == 1
    by_format = analytics.team_by_format(db.connection(), excluded["team"])
    assert {r["format"]: r["matches"] for r in by_format} == {"T20I": 1, "Test": 3, "T20": 4}
    assert db.execute(text("SELECT matches FROM team_performance WHERE format='T20I'")).scalar() == 99


def test_unaffected_team_keeps_stored_path_and_zero_official_games_are_not_fake_strength(db):
    pid = player(db)
    excluded = fixture(db, pid)
    ctes, _ = team_performance_ctes(db, "T20I", team_id=excluded["team"])
    assert "official_team_matches" not in ctes
    review(db, excluded["match"])
    detail = teams.get_team(excluded["team"], "T20I", db)
    assert detail["matches"] == 0 and detail["win_rate"] is None and detail["overall_strength_score"] is None
