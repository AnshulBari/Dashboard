"""Coverage compares a bounded published index with reconciled compact cards."""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.services import recent_coverage as coverage
from backend.services.career_records import clear_schema_cache
from backend.utils.database import Base

TODAY = date(2026, 12, 27)


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(coverage, "date", FrozenDate)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE IF NOT EXISTS scorecard_source_manifest (
            source TEXT NOT NULL,external_id TEXT NOT NULL,match_date DATE NOT NULL,format TEXT NOT NULL,
            team_a TEXT,team_b TEXT,status TEXT NOT NULL,expected_innings INTEGER,fingerprint TEXT,
            source_url TEXT,checked_at TEXT,updated_at TEXT,PRIMARY KEY(source,external_id))"""))
        for name in ("India", "England", "Scotland", "Nepal"):
            conn.execute(text("INSERT INTO teams(id,canonical_name,short_name) VALUES (:id,:id,:id)"), {"id": name})
        for name in ("Batter", "Partner", "Bowler"):
            conn.execute(text("INSERT INTO players(id,canonical_name) VALUES (:id,:id)"), {"id": name})
    coverage.clear_recent_coverage_cache()
    clear_schema_cache()
    with Session(engine) as session:
        yield session
    coverage.clear_recent_coverage_cache()
    clear_schema_cache()
    engine.dispose()


def source(db, external_id="101", *, when="2026-12-01", fmt="ODI", teams=("India", "Scotland"),
           status="available", innings=2, provider="Cricsheet", checked="2026-12-27T07:00:00Z", updated=None):
    db.execute(text("""INSERT INTO scorecard_source_manifest
        (source,external_id,match_date,format,team_a,team_b,status,expected_innings,fingerprint,source_url,checked_at,updated_at)
        VALUES (:source,:id,:day,:format,:a,:b,:status,:innings,'digest','https://cricsheet.org/downloads/',:checked,:updated)"""),
        {"source": provider, "id": external_id, "day": when, "format": fmt, "a": teams[0], "b": teams[1],
         "status": status, "innings": innings, "checked": checked, "updated": updated or checked})


def card(db, external_id="101", *, when="2026-12-01", fmt="ODI", teams=("India", "Scotland"),
         innings=2, result="win", indexed=True):
    if indexed:
        source(db, external_id, when=when, fmt=fmt, teams=teams, innings=innings)
    mid = str(uuid4())
    db.execute(text("""INSERT INTO matches
        (id,external_id,format,match_date,team_a_id,team_b_id,total_innings,result_type,is_live)
        VALUES (:id,:external,:format,:day,:a,:b,:innings,:result,false)"""),
        {"id": mid, "external": external_id, "format": fmt, "day": when, "a": teams[0], "b": teams[1],
         "innings": innings, "result": result})
    for number in range(1, innings + 1):
        iid = f"{mid}-{number}"
        batting, bowling = teams if number % 2 else teams[::-1]
        db.execute(text("""INSERT INTO innings
            (id,match_id,innings_number,batting_team_id,bowling_team_id,total_runs,total_wickets,total_overs,
             total_extras,extras_wides,extras_noballs,extras_byes,extras_legbyes,extras_penalty)
            VALUES (:id,:match,:number,:bat,:bowl,12,1,1,0,0,0,0,0,0)"""),
            {"id": iid, "match": mid, "number": number, "bat": batting, "bowl": bowling})
        for player, not_out in (("Batter", False), ("Partner", True)):
            db.execute(text("""INSERT INTO match_batting_summary
                (id,match_id,innings_id,player_id,batting_team_id,runs,balls,is_not_out)
                VALUES (:id,:match,:innings,:player,:team,6,3,:not_out)"""),
                {"id": str(uuid4()), "match": mid, "innings": iid, "player": player,
                 "team": batting, "not_out": not_out})
        db.execute(text("""INSERT INTO match_bowling_summary
            (id,match_id,innings_id,player_id,bowling_team_id,runs_conceded,balls_bowled,wickets)
            VALUES (:id,:match,:innings,'Bowler',:team,12,6,1)"""),
            {"id": str(uuid4()), "match": mid, "innings": iid, "team": bowling})
    return mid


def snapshot(db, scope="ODI", members=True, **kwargs):
    return coverage.recent_coverage_snapshot(db, scope, members, today=TODAY, use_cache=False, **kwargs)


def test_full_member_denominator_includes_associate_opponents_and_exact_calendar_bounds(db):
    card(db, "cutoff", when="2025-06-27")
    card(db, "today", when="2026-12-27")
    card(db, "before", when="2025-06-26")
    card(db, "future", when="2026-12-28")
    card(db, "associates", teams=("Nepal", "Scotland"))
    source(db, "other-format", fmt="T20I")
    result = snapshot(db)
    assert result["window"] == {"start": "2025-06-27", "end": "2026-12-27", "label": "Last 18 months"}
    assert result["source_indexed_matches"] == result["complete_scorecard_matches"] == 2
    assert result["status"] == "complete_for_source"
    assert result["globally_verified"] is False
    assert "every official match" in result["caveat"]
    assert snapshot(db, members=False)["source_indexed_matches"] == 3


def test_short_complete_cards_need_actual_batters_and_bowlers_not_eleven_dnb_rows(db):
    card(db)
    result = snapshot(db)
    assert result["complete_matches"] == 1
    assert result["complete_scorecard_matches"] == 1
    assert result["incomplete_scorecards"] == 0
    assert result["sources"][0]["checked_at"] == "2026-12-27T07:00:00Z"


@pytest.mark.parametrize("fmt", ["ODI", "Test"])
def test_reconciled_concussion_replacement_cards_can_have_twelve_batters(db, fmt):
    mid = card(db, fmt=fmt)
    iid = f"{mid}-2"
    # Real indexed concussion-replacement innings have twelve participants,
    # including zero-run batters. The extra player does not imply an extra wicket.
    db.execute(text("""UPDATE innings SET total_runs=231,total_wickets=10,total_overs=46.5,
        total_extras=8,extras_wides=8 WHERE id=:id"""), {"id": iid})
    db.execute(text("""UPDATE match_batting_summary SET
        runs=CASE WHEN player_id='Batter' THEN 100 ELSE 123 END,
        balls=CASE WHEN player_id='Batter' THEN 140 ELSE 141 END,is_not_out=false
        WHERE innings_id=:id"""), {"id": iid})
    for number in range(10):
        player = f"Replacement-{number}"
        db.execute(text("INSERT INTO players(id,canonical_name) VALUES (:id,:id)"), {"id": player})
        db.execute(text("""INSERT INTO match_batting_summary
            (id,match_id,innings_id,player_id,batting_team_id,runs,balls,is_not_out)
            VALUES (:id,:match,:innings,:player,'Scotland',0,0,:not_out)"""),
            {"id": str(uuid4()), "match": mid, "innings": iid, "player": player,
             "not_out": number >= 8})
    db.execute(text("""UPDATE match_bowling_summary SET runs_conceded=231,balls_bowled=281,wickets=9
        WHERE innings_id=:id"""), {"id": iid})
    result = snapshot(db, scope=fmt)
    assert result["complete_scorecard_matches"] == 1
    assert result["incomplete_scorecards"] == 0
    # Replacement allowances do not relax the legal-ball reconciliation.
    db.execute(text("UPDATE match_bowling_summary SET balls_bowled=280 WHERE innings_id=:id"), {"id": iid})
    assert snapshot(db, scope=fmt)["incomplete_scorecards"] == 1


@pytest.mark.parametrize("mutation", [
    "DELETE FROM match_batting_summary WHERE player_id='Partner'",
    "DELETE FROM match_bowling_summary WHERE innings_id LIKE '%-2'",
    "DELETE FROM innings WHERE innings_number=2",
    "UPDATE innings SET total_runs=99 WHERE innings_number=2",
    "UPDATE innings SET total_overs=1.6 WHERE innings_number=2",
    "UPDATE match_bowling_summary SET balls_bowled=5 WHERE innings_id LIKE '%-2'",
    "UPDATE match_batting_summary SET batting_team_id='England' WHERE innings_id LIKE '%-2'",
    "UPDATE innings SET bowling_team_id='England' WHERE innings_number=2",
    "UPDATE matches SET match_date='2026-11-30'",
    "UPDATE matches SET team_b_id='England'",
])
def test_partial_or_inconsistent_innings_prevent_a_match_completeness_claim(db, mutation):
    card(db)
    db.execute(text(mutation))
    result = snapshot(db)
    assert result["source_indexed_matches"] == 1
    assert result["complete_scorecard_matches"] == 0
    assert result["incomplete_scorecards"] == 1
    assert result["status"] == "partial"
    assert "incomplete scorecard" in result["message"]


def test_extras_runouts_and_zero_ball_not_outs_reconcile_without_false_deficits(db):
    card(db)
    db.execute(text("UPDATE innings SET total_runs=20,total_extras=8,extras_byes=2,extras_legbyes=1,extras_penalty=5"))
    # The not-out partner can remain at the crease without facing a delivery.
    db.execute(text("UPDATE match_batting_summary SET balls=CASE WHEN player_id='Batter' THEN 6 ELSE 0 END"))
    db.execute(text("UPDATE match_bowling_summary SET wickets=0"))  # run out
    result = snapshot(db)
    assert result["status"] == "complete_for_source"
    assert result["complete_scorecard_matches"] == 1


def test_no_play_abandonment_is_covered_without_inventing_scorecards(db):
    card(db, innings=0, result="abandoned")
    result = snapshot(db)
    assert result["status"] == "complete_for_source"
    assert result["complete_matches"] == result["no_play_matches"] == 1
    assert result["complete_scorecard_matches"] == result["incomplete_scorecards"] == 0


def test_unstarted_abandoned_innings_metadata_does_not_require_player_cards(db):
    card(db, innings=1, result="abandoned")
    db.execute(text("DELETE FROM match_batting_summary"))
    db.execute(text("DELETE FROM match_bowling_summary"))
    db.execute(text("UPDATE innings SET total_runs=0,total_wickets=0,total_overs=0"))
    result = snapshot(db)
    assert result["status"] == "complete_for_source"
    assert result["no_play_matches"] == 1
    assert result["complete_scorecard_matches"] == 0


def test_missing_pending_review_and_unavailable_fixtures_remain_explicit(db):
    source(db, "missing")
    for state in ("pending", "review", "unavailable"):
        source(db, state, status=state)
    result = snapshot(db)
    assert result["source_indexed_matches"] == 4
    assert [result[key] for key in ("missing_matches", "pending_matches", "review_matches", "unavailable_matches")] == [1, 1, 1, 1]
    assert result["status"] == "partial"
    assert "awaiting review" in result["message"]


def test_multiple_missing_and_pending_fixtures_use_plain_plural_labels(db):
    for state in ("available", "pending"):
        for number in range(2):
            source(db, f"{state}-{number}", status=state)
    result = snapshot(db)
    assert "2 missing matches" in result["message"]
    assert "2 pending matches" in result["message"]


def test_held_identities_warn_even_when_physical_scorecards_are_complete(db):
    card(db)
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES ('Partner','Unresolved identity','{}','2026-12-27')"))
    result = snapshot(db)
    assert result["complete_scorecard_matches"] == 1
    assert result["held_identity_matches"] == 1
    assert result["status"] == "partial"
    assert "held player identity" in result["message"]


def test_aggregate_cards_count_linked_and_direct_holds_once_per_match(db):
    card(db, "101", fmt="T20I")
    card(db, "102", fmt="ODI")
    db.execute(text("INSERT INTO players(id,canonical_name) VALUES ('Canonical','Canonical')"))
    db.execute(text("""INSERT INTO player_identity_links
        (alias_player_id,canonical_player_id,evidence,created_at)
        VALUES ('Partner','Canonical','{}','2026-12-27'),
               ('Bowler','Canonical','{}','2026-12-27')"""))
    db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
        VALUES ('Canonical','Unresolved identity','{}','2026-12-27'),
               ('Batter','Unresolved identity','{}','2026-12-27')"""))
    result = snapshot(db, scope="International")
    assert result["source_indexed_matches"] == result["complete_scorecard_matches"] == 2
    assert result["held_identity_matches"] == 2
    assert result["incomplete_scorecards"] == 0
    assert [(row["format"], row["complete_matches"], row["held_identity_matches"])
            for row in result["formats"]] == [("T20I", 1, 1), ("ODI", 1, 1)]
    t20i = snapshot(db, scope="T20I")
    assert t20i["complete_scorecard_matches"] == t20i["held_identity_matches"] == 1


def test_reviewed_unofficial_fixtures_are_excluded_from_official_denominator(db):
    mid = card(db, fmt="T20")
    db.execute(text("""INSERT INTO match_classification_reviews(match_id,reason,scope,evidence,reviewed_at)
        VALUES (:id,'Exhibition','unofficial_t20','{}','2026-12-27')"""), {"id": mid})
    result = snapshot(db, scope="T20")
    assert result["classified_matches"] == 1
    assert result["source_indexed_matches"] == result["complete_matches"] == 0
    assert result["status"] == "unavailable"


def test_missing_index_does_not_substitute_catalog_presence_for_completeness(db):
    card(db, indexed=False)
    assert snapshot(db)["status"] == "unavailable"
    db.execute(text("DROP TABLE scorecard_source_manifest"))
    coverage.clear_recent_coverage_cache()
    result = snapshot(db)
    assert result["status"] == "unavailable"
    assert "has not been recorded" in result["message"]
    assert coverage.recent_source_revision(db) is None


def test_source_revision_reads_manifest_timestamp_without_building_the_snapshot(db, monkeypatch):
    source(db, "first", checked="2026-12-27T07:00:00Z", updated="2026-12-25T07:00:00Z")
    source(db, "second", checked="2026-12-27T07:00:00Z", updated="2026-12-26T07:00:00Z")
    monkeypatch.setattr(coverage, "_build", lambda *_args: pytest.fail("Revision must not build coverage"))
    assert coverage.recent_source_revision(db) == "2026-12-26T07:00:00Z"


def test_legacy_manifest_without_content_revision_is_readable(db):
    db.execute(text("DROP INDEX IF EXISTS idx_scorecard_source_revision"))
    db.execute(text("ALTER TABLE scorecard_source_manifest DROP COLUMN updated_at"))
    coverage.clear_recent_coverage_cache()
    assert coverage.recent_source_revision(db) is None


def test_player_route_returns_window_coverage_for_recent_lists_and_keeps_career_ipl_scopes_separate(db, monkeypatch):
    from backend.routes import players
    card(db)
    monkeypatch.setattr(players, "player_population", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(players, "window_bounds", lambda: coverage.window_bounds(TODAY))
    params = {"format": "ODI", "role": None, "country": None, "search": None,
              "sort_by": "impact_score", "sort_order": None, "limit": 10, "offset": 0,
              "full_members_only": True, "recent_only": True, "competition": None,
              "season": None, "compact": True, "db": db}
    result = players.list_players(**params)
    assert result["impact_context"] == "recent"
    assert result["coverage"]["source_indexed_matches"] == 1
    assert result["coverage"]["status"] == "complete_for_source"
    assert result["coverage"]["window"] == result["window"]

    monkeypatch.setattr(players, "recent_coverage_snapshot", lambda *_args: pytest.fail("Other scopes must not audit the recent window"))
    assert players.list_players(**{**params, "recent_only": False})["coverage"] is None
    season = {"players": [], "total": 0, "impact_context": "season", "season": {"name": "2026"}}
    monkeypatch.setattr(players, "_competition_season_players", lambda *_args: season)
    result = players.list_players(**{**params, "format": "T20", "competition": "IPL", "season": "latest", "recent_only": False})
    assert result["impact_context"] == "season"
    assert result.get("coverage") is None


def test_dashboard_summary_uses_the_same_recent_coverage_snapshot(db, monkeypatch):
    from backend.routes import dashboard
    card(db)
    monkeypatch.setattr(dashboard, "player_population", lambda *_args, **_kwargs: [])
    result = dashboard.dashboard_summary(format="ODI", db=db)
    assert result["coverage"]["source_indexed_matches"] == 1
    assert result["coverage"]["complete_scorecard_matches"] == 1
    monkeypatch.setattr(dashboard, "recent_coverage_snapshot", lambda *_args: pytest.fail("IPL must not audit the rolling international window"))
    assert dashboard.dashboard_summary(format="T20", db=db)["coverage"] is None


def test_repeated_provider_indexes_deduplicate_fixtures_and_use_oldest_selected_check(db):
    card(db, "101")
    source(db, "101", provider="Retained mirror", checked="2026-12-20T07:00:00Z")
    card(db, "102")
    db.execute(text("UPDATE scorecard_source_manifest SET checked_at='2026-12-23T07:00:00Z' WHERE external_id='102'"))
    result = snapshot(db)
    assert result["source_indexed_matches"] == 2
    assert result["checked_at"] == "2026-12-23T07:00:00Z"


def test_international_counts_are_format_specific_and_do_not_include_ipl(db):
    card(db, "101", fmt="ODI")
    card(db, "102", fmt="Test")
    card(db, "103", fmt="T20I")
    card(db, "104", fmt="T20")
    result = snapshot(db, scope="International")
    assert result["source_indexed_matches"] == 3
    assert [row["format"] for row in result["formats"]] == ["T20I", "ODI", "Test"]
    assert all(row["complete_matches"] == 1 for row in result["formats"])


def test_cache_is_shared_copied_and_changes_with_catalog_revision_or_invalidation(db):
    card(db)
    statements = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        if "WITH indexed AS" in statement:
            statements.append(statement)
    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        params = {"scope": "ODI", "full_members_only": True, "today": TODAY}
        first = coverage.recent_coverage_snapshot(db, catalog_revision="one", **params)
        first["formats"][0]["complete_matches"] = -1
        again = coverage.recent_coverage_snapshot(db, catalog_revision="one", **params)
        assert again["formats"][0]["complete_matches"] == 1
        assert len(statements) == 1
        source(db, "102")
        assert coverage.recent_coverage_snapshot(db, catalog_revision="two", **params)["missing_matches"] == 1
        assert len(statements) == 2
        coverage.clear_recent_coverage_cache()
        assert coverage.recent_coverage_snapshot(db, catalog_revision="two", **params)["missing_matches"] == 1
        assert len(statements) == 3
        assert all("deliveries" not in statement.lower() for statement in statements)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
