from copy import deepcopy
import json
import sqlite3

import pytest
from sqlalchemy import create_engine

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from data_pipeline.ingestion import completed_scorecards


def _source():
    return {
        "meta": {"revision": 1},
        "info": {
            "gender": "male", "team_type": "international", "match_type": "ODI",
            "balls_per_over": 6, "dates": ["2026-07-01"], "teams": ["India", "Netherlands"],
            "outcome": {"winner": "India", "by": {"runs": 4}},
            "players": {"India": ["Batter", "Partner"], "Netherlands": ["Bowler"]},
            "registry": {"people": {"Batter": "bat", "Partner": "part", "Bowler": "bowl"}},
        },
        "innings": [{
            "team": "India", "overs": [{"over": 0, "deliveries": [{
                "batter": "Batter", "non_striker": "Partner", "bowler": "Bowler",
                "runs": {"batter": 4, "extras": 0, "total": 4},
            }]}],
        }],
    }


def _catalog(tmp_path):
    database = tmp_path / "catalog.sqlite"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    with sqlite3.connect(database) as db:
        db.executemany(
            "INSERT INTO teams (id, canonical_name, short_name) VALUES (?, ?, ?)",
            [("india", "India", "IND"), ("netherlands", "Netherlands", "NED")],
        )
    return database


@pytest.mark.parametrize("match_type,expected", [("ODI", "ODI"), ("Test", "Test"), ("T20", "T20I"), ("T20I", "T20I")])
@pytest.mark.parametrize("teams", [["India", "Netherlands"], ["Netherlands", "India"]])
def test_international_import_scope_includes_either_full_member(match_type, expected, teams):
    info = {**_source()["info"], "match_type": match_type, "teams": teams}
    assert completed_scorecards._scope(info)[0] == expected


@pytest.mark.parametrize("changes", [
    {"teams": ["Netherlands", "Scotland"]},
    {"gender": "female"},
    {"team_type": "club", "event": {"name": "County Championship"}},
    {"match_type": "List A"},
])
def test_expanded_scope_keeps_existing_exclusions(changes):
    assert completed_scorecards._scope({**_source()["info"], **changes})[0] is None


def test_scope_does_not_blanket_exclude_african_games():
    info = {**_source()["info"], "match_type": "T20", "event": {"name": "African Games"}}
    assert completed_scorecards._scope(info)[0] == "T20I"


def test_full_member_associate_import_is_replay_safe_and_preserves_reviewed_identity(tmp_path):
    database = _catalog(tmp_path)
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO players (id, canonical_name, full_name) VALUES ('known', 'Historic Initials', 'Reviewed Name')")
        db.execute(
            "INSERT INTO player_name_mappings (id, player_id, name_variant, source, source_id) "
            "VALUES ('binding', 'known', 'Batter', 'cricsheet', 'bat')"
        )
    source = tmp_path / "900000.json"
    source.write_text(json.dumps(_source()), encoding="utf-8")
    assert completed_scorecards.run(database, [source], apply=True) == {"added": 1}
    assert completed_scorecards.run(database, [source], apply=True) == {"unchanged": 1}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT canonical_name, full_name FROM players WHERE id = 'known'").fetchone() == (
            "Historic Initials", "Reviewed Name",
        )
        assert db.execute("SELECT player_id, runs FROM match_batting_summary WHERE player_id = 'known'").fetchall() == [("known", 4)]
        assert db.execute("SELECT runs FROM player_recent_stats WHERE player_id = 'known'").fetchone() == (4,)


@pytest.mark.parametrize("established_source", [False, True])
def test_reviewed_composite_is_quarantined_before_scorecard_or_career_writes(tmp_path, established_source):
    database = _catalog(tmp_path)
    # First import predates the later identity review; retain that original card.
    source = tmp_path / "900000.json"
    source.write_text(json.dumps(_source()), encoding="utf-8")
    completed_scorecards.run(database, [source], apply=True)
    with sqlite3.connect(database) as db:
        player_id = db.execute("SELECT id FROM players WHERE canonical_name = 'Batter'").fetchone()[0]
        db.execute(
            "INSERT INTO player_identity_reviews (player_id, reason, evidence, created_at) "
            "VALUES (?, 'composite identity', '{}', '2026-12-27')", (player_id,),
        )
        if not established_source:
            db.execute("DELETE FROM scorecard_player_ids WHERE player_id = ?", (player_id,))
        previous = db.execute("SELECT runs FROM player_batting_stats WHERE player_id = ?", (player_id,)).fetchall()
    candidate = deepcopy(_source())
    candidate["info"]["dates"] = ["2026-07-02"]
    new_source = tmp_path / "900001.json"
    new_source.write_text(json.dumps(candidate), encoding="utf-8")
    assert completed_scorecards.run(database, [new_source], apply=True) == {"review": 1}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT COUNT(*) FROM matches").fetchone() == (1,)
        assert db.execute("SELECT runs FROM player_batting_stats WHERE player_id = ?", (player_id,)).fetchall() == previous
        assert db.execute("SELECT COUNT(*) FROM scorecard_imports").fetchone() == (1,)


def test_backfill_defers_new_cohorts_but_publishes_corrections_atomically(tmp_path, monkeypatch):
    from data_pipeline.ingestion import scorecard_analytics, scheduled_scorecards

    database = _catalog(tmp_path)
    source = tmp_path / "900000.json"
    source.write_text(json.dumps(_source()), encoding="utf-8")
    completed_scorecards.run(database, [source], apply=True)
    added = deepcopy(_source())
    added["info"]["dates"] = ["2026-07-02"]
    new_source = tmp_path / "900001.json"
    new_source.write_text(json.dumps(added), encoding="utf-8")
    calls = []
    refresh = scorecard_analytics.refresh_derived_analytics

    def observed(*args, **kwargs):
        calls.append(1)
        return refresh(*args, **kwargs)

    monkeypatch.setattr(scorecard_analytics, "refresh_derived_analytics", observed)
    options = {"refresh_analytics": True, "defer_new_analytics": True}
    with sqlite3.connect(database) as db:
        assert completed_scorecards.import_sources(db, [new_source], **options) == {"added": 1}
        assert not calls
        assert db.execute("SELECT analytics_version FROM scorecard_imports WHERE external_id = '900001'").fetchone() == (0,)
        counts = {}
        scheduled_scorecards._finish_backfill_analytics(db, counts, "2025-06-27", "2026-12-27")
        assert len(calls) == 1
        assert counts["backfill_analytics_refreshed"] == 1
        assert db.execute("SELECT MAX(runs) FROM player_recent_stats").fetchone() == (8,)

        added["meta"]["revision"] = 2
        added["innings"][0]["overs"][0]["deliveries"][0]["runs"] = {"batter": 6, "extras": 0, "total": 6}
        new_source.write_text(json.dumps(added), encoding="utf-8")
        assert completed_scorecards.import_sources(db, [new_source], **options) == {"corrected": 1}
        assert len(calls) == 2
        assert db.execute("SELECT MAX(runs) FROM player_recent_stats").fetchone() == (10,)


def test_derived_refresh_respects_only_reviewed_fixture_and_identity_holds(tmp_path):
    from data_pipeline.ingestion.scorecard_analytics import refresh_derived_analytics
    from data_pipeline.ingestion.scorecard_totals import refresh_career_totals

    database = _catalog(tmp_path)
    source_data = _source()
    source_data["info"].update(venue="Ground", event={"name": "African Games"})
    for index, match_date in enumerate(("2026-07-01", "2026-07-02")):
        source_data["info"]["dates"] = [match_date]
        source = tmp_path / f"90000{index}.json"
        source.write_text(json.dumps(source_data), encoding="utf-8")
        completed_scorecards.run(database, [source], apply=True)
    with sqlite3.connect(database) as db:
        reviewed = db.execute("SELECT id FROM matches WHERE external_id = '900001'").fetchone()[0]
        db.execute(
            "INSERT INTO match_classification_reviews (match_id, reason, scope, evidence, reviewed_at) "
            "VALUES (?, 'reviewed specific fixture', 'unofficial_t20', '{}', '2026-12-27')", (reviewed,),
        )
        held = db.execute("SELECT id FROM players WHERE canonical_name = 'Bowler'").fetchone()[0]
        db.execute(
            "INSERT INTO player_identity_reviews (player_id, reason, evidence, created_at) "
            "VALUES (?, 'composite identity', '{}', '2026-12-27')", (held,),
        )
        legacy_held = db.execute("SELECT matches, wickets FROM player_bowling_stats WHERE player_id = ?", (held,)).fetchall()
        original_cards = db.execute("SELECT id, runs FROM match_batting_summary ORDER BY id").fetchall()
        refresh_derived_analytics(db, [reviewed])
        players = {row[0] for row in db.execute("SELECT id FROM players")}
        refresh_career_totals(db, "ODI", players, {"india", "netherlands"})
        assert db.execute("SELECT matches, runs FROM player_recent_stats WHERE player_id = (SELECT id FROM players WHERE canonical_name = 'Batter')").fetchone() == (1, 4)
        for table in ("player_recent_stats", "player_form", "season_player_stats"):
            assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE player_id = ?", (held,)).fetchone() == (0,)
        assert db.execute("SELECT total_matches, avg_first_innings_score FROM venue_stats").fetchone() == (1, 4)
        assert db.execute("SELECT matches, runs FROM season_player_stats WHERE player_id = (SELECT id FROM players WHERE canonical_name = 'Batter')").fetchone() == (1, 4)
        assert db.execute("SELECT matches, wins FROM team_performance WHERE team_id = 'india'").fetchone() == (1, 1)
        assert db.execute("SELECT matches, wickets FROM player_bowling_stats WHERE player_id = ?", (held,)).fetchall() == legacy_held
        assert db.execute("SELECT id, runs FROM match_batting_summary ORDER BY id").fetchall() == original_cards


def test_derived_refresh_supports_catalogs_before_optional_review_migrations(tmp_path):
    from data_pipeline.ingestion.scorecard_analytics import refresh_derived_analytics
    from data_pipeline.ingestion.scorecard_totals import refresh_career_totals

    database = _catalog(tmp_path)
    source = tmp_path / "900000.json"
    source.write_text(json.dumps(_source()), encoding="utf-8")
    completed_scorecards.run(database, [source], apply=True)
    with sqlite3.connect(database) as db:
        db.execute("DROP TABLE player_identity_reviews")
        db.execute("DROP TABLE match_classification_reviews")
        match_id = db.execute("SELECT id FROM matches").fetchone()[0]
        refresh_derived_analytics(db, [match_id])
        refresh_career_totals(db, "ODI", {row[0] for row in db.execute("SELECT id FROM players")}, {"india"})
        assert db.execute("SELECT MAX(runs) FROM player_recent_stats").fetchone() == (4,)
