"""Scorecards retain source IDs while names and profile links are canonical."""
from sqlalchemy import text
from datetime import datetime, timezone
from backend.services import analytics
from backend.services.career_health import _snapshot
from data_pipeline.ingestion.scheduled_careers import _claim, _enqueue_completed_players
from test_canonical_player_identity import link
from test_career_reads import source
from test_player_statistics import db, player, bat, bowl  # noqa: F401


def test_alias_match_history_year_competition_and_scorecard_include_each_innings_once(db):
    canonical, alias = player(db, "SR Tendulkar"), player(db, "Sachin Tendulkar")
    db.execute(text("UPDATE players SET full_name='Sachin Tendulkar' WHERE id=:id"), {"id": canonical})
    link(db, alias, canonical)
    first = bat(db, canonical, "2026-10-01", runs=50)
    bat(db, alias, "2026-10-01", match_id=first, runs=50)
    second = bat(db, alias, "2026-11-01", runs=75)
    connection = db.connection()
    rows = analytics.player_by_year(connection, alias, "ODI")
    assert len(rows) == 1 and rows[0]["runs"] == 125 and rows[0]["innings"] == 2
    assert analytics.player_by_competition(connection, canonical, "ODI")[0]["runs"] == 125
    history = analytics.player_match_history(connection, alias, "ODI")
    assert [r["runs"] for r in history] == [75, 50]
    for mid, source_id in ((first, canonical), (second, alias)):
        card = analytics.match_detail(connection, mid)
        assert len(card["batting"]) == 1
        assert card["batting"][0]["player_name"] == "Sachin Tendulkar"
        assert str(card["batting"][0]["player_id"]) == canonical
        assert str(card["batting"][0]["source_player_id"]) == source_id
    assert db.execute(text("SELECT COUNT(*) FROM match_batting_summary")).scalar() == 3


def test_alias_appearances_refresh_only_canonical_queue_and_health_accepts_shared_monitor(db):
    canonical, alias = player(db, "SC Williams"), player(db, "Sean Williams")
    link(db, alias, canonical)
    source(db, canonical); source(db, alias)
    now = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
    for pid in (canonical, alias):
        db.execute(text("""INSERT INTO career_sync_players(player_id,source_player_id,source_name,source_url,
            identity_method,identity_evidence,next_check_at,last_checked_at,last_success_at,last_match_date,attempts)
            VALUES (:id,'1','Sean Williams','https://example.com/1','reviewed','{}',
            '2027-01-01T00:00:00+00:00','2026-12-25T00:00:00+00:00','2026-12-25T00:00:00+00:00','2026-10-01',0)"""), {"id": pid})
    bat(db, alias, "2026-12-26")
    _enqueue_completed_players(db, now)
    assert [str(r['player_id']) for r in _claim(db, 10, now, False)] == [canonical]
    db.execute(text("DELETE FROM career_sync_players WHERE player_id=:id"), {"id": alias})
    assert _snapshot(db, now)["coverage"]["verified_owners_without_refresh_identity"] == 0
