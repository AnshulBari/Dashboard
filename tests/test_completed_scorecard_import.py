from copy import deepcopy
import json
import sqlite3
from zipfile import ZipFile

import pytest
from sqlalchemy import create_engine

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from data_pipeline.ingestion import completed_scorecards
from data_pipeline.ingestion.completed_scorecards import run


def _career(db, table, entity, columns):
    if table == "team_performance":
        return db.execute(
            f"SELECT {columns} FROM {table} WHERE team_id = ? AND format = 'T20I' AND period = 'career'",
            (entity,),
        ).fetchone()
    return db.execute(
        f"SELECT {columns} FROM {table} WHERE format = 'T20I' AND period = 'career' "
        "AND player_id = (SELECT id FROM players WHERE canonical_name = ?)",
        (entity,),
    ).fetchone()


@pytest.mark.parametrize("upgrade_from_scorecard_only", [False, True])
def test_completed_scorecards_preview_replay_and_correct(tmp_path, monkeypatch, upgrade_from_scorecard_only):
    database = tmp_path / "catalog.sqlite"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    with sqlite3.connect(database) as db:
        db.executemany(
            "INSERT INTO teams (id, canonical_name, short_name) VALUES (?, ?, ?)",
            [("india", "India", "IND"), ("england", "England", "ENG")],
        )
        db.execute("INSERT INTO players (id, canonical_name) VALUES ('batter', 'Batter')")
        db.execute(
            "INSERT INTO player_batting_stats "
            "(id, player_id, format, period, matches, innings, runs, balls_faced, highest_score, powerplay_runs) "
            "VALUES ('legacy', 'batter', 'T20I', 'career', 1, 1, 5, 5, 5, 3)"
        )

    source = {
        "meta": {"revision": 1},
        "info": {
            "gender": "male", "team_type": "international", "match_type": "T20",
            "balls_per_over": 6, "dates": ["2026-07-01"], "teams": ["India", "England"],
            "outcome": {"winner": "India", "by": {"runs": 4}},
            "players": {"India": ["Batter", "Partner", "Did not bat"], "England": ["Bowler"]},
            "registry": {"people": {"Batter": "bat", "Partner": "part", "Bowler": "bowl", "Did not bat": "dnb"}},
        },
        "innings": [{
            "team": "India",
            "overs": [{"over": 0, "deliveries": [{
                "batter": "Batter", "non_striker": "Partner", "bowler": "Bowler",
                "runs": {"batter": 4, "extras": 0, "total": 4},
            }]}],
        }],
    }
    archive = tmp_path / "matches.zip"
    with ZipFile(archive, "w") as output:
        output.writestr("900000.json", json.dumps(source))
        output.writestr("LICENSE.txt", "Synthetic fixture for testing")
    assert run(database, [archive]) == {"added": 1}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT COUNT(*) FROM matches").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM players").fetchone() == (1,)
        assert _career(db, "player_batting_stats", "Batter", "runs") == (5,)

    if upgrade_from_scorecard_only:
        with monkeypatch.context() as legacy:
            legacy.setattr(completed_scorecards, "initialize_career_totals", lambda db: None)
            legacy.setattr(completed_scorecards, "refresh_career_totals", lambda *args: None)
            assert run(database, [archive], apply=True) == {"added": 1}
        with sqlite3.connect(database) as db:
            assert _career(db, "player_batting_stats", "Batter", "runs") == (5,)
    else:
        assert run(database, [archive], apply=True) == {"added": 1}
    assert run(database, [archive], apply=True) == {"unchanged": 1}
    with sqlite3.connect(database) as db:
        match_id, match_format = db.execute("SELECT id, format FROM matches").fetchone()
        assert match_format == "T20I"
        assert db.execute("SELECT SUM(runs) FROM match_batting_summary").fetchone() == (4,)
        assert db.execute("SELECT COUNT(*) FROM scorecard_lineups").fetchone() == (4,)
        assert _career(db, "player_batting_stats", "Batter", "matches, runs, highest_score, powerplay_runs") == (2, 9, 5, 3)
        assert _career(db, "player_batting_stats", "Did not bat", "matches, innings") == (1, 0)
        assert _career(db, "player_bowling_stats", "Bowler", "balls_bowled, overs, runs_conceded, best_bowling") == (1, 0.1, 4, "0/4")
        assert _career(db, "team_performance", "india", "matches, wins, losses, avg_first_innings_score") == (1, 1, 0, 4)

    match_file = tmp_path / "900000.json"
    corrected = deepcopy(source)
    corrected["meta"]["revision"] = 2
    ball = corrected["innings"][0]["overs"][0]["deliveries"][0]
    ball["runs"]["total"] = 6
    match_file.write_text(json.dumps(corrected), encoding="utf-8")
    assert run(database, [match_file], apply=True) == {"review": 1}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT SUM(runs) FROM match_batting_summary").fetchone() == (4,)
        assert db.execute("SELECT revision FROM scorecard_imports").fetchone() == (1,)
        assert _career(db, "player_batting_stats", "Batter", "runs") == (9,)

    ball["runs"]["batter"] = 6
    corrected["info"]["outcome"]["by"]["runs"] = 6
    match_file.write_text(json.dumps(corrected), encoding="utf-8")
    with sqlite3.connect(database) as db:
        db.execute(
            "CREATE TRIGGER reject_career_update BEFORE UPDATE ON player_batting_stats "
            "BEGIN SELECT RAISE(ABORT, 'career update failed'); END"
        )
    assert run(database, [match_file], apply=True) == {"review": 1}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT SUM(runs) FROM match_batting_summary").fetchone() == (4,)
        assert db.execute("SELECT revision FROM scorecard_imports").fetchone() == (1,)
        assert _career(db, "team_performance", "india", "avg_first_innings_score") == (4,)
        db.execute("DROP TRIGGER reject_career_update")
    assert run(database, [match_file], apply=True) == {"corrected": 1}
    assert run(database, [archive], apply=True) == {"older_revision": 1}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT id, win_margin FROM matches").fetchall() == [(match_id, 6)]
        assert db.execute("SELECT SUM(runs) FROM match_batting_summary").fetchone() == (6,)
        assert db.execute("SELECT runs_conceded FROM match_bowling_summary").fetchall() == [(6,)]
        assert db.execute("SELECT total_runs, total_overs FROM innings").fetchall() == [(6, 0.1)]
        assert db.execute("SELECT revision FROM scorecard_imports").fetchone() == (2,)
        assert _career(db, "player_batting_stats", "Batter", "runs, highest_score") == (11, 6)

    corrected["meta"]["revision"] = 3
    ball["runs"] = {"batter": 1, "extras": 0, "total": 1}
    ball["wickets"] = [{"kind": "bowled", "player_out": "Batter"}]
    corrected["info"]["players"]["India"].remove("Did not bat")
    corrected["info"]["outcome"] = {"winner": "England", "by": {"wickets": 1}}
    match_file.write_text(json.dumps(corrected), encoding="utf-8")
    assert run(database, [match_file], apply=True) == {"corrected": 1}
    with sqlite3.connect(database) as db:
        assert _career(db, "player_batting_stats", "Batter", "runs, highest_score, not_outs") == (6, 5, 0)
        assert _career(db, "player_batting_stats", "Did not bat", "matches") is None
        assert _career(db, "player_bowling_stats", "Bowler", "wickets, best_bowling") == (1, "1/1")
        assert _career(db, "team_performance", "india", "wins, losses, avg_first_innings_score") == (0, 1, 1)
        assert _career(db, "team_performance", "england", "wins, losses") == (1, 0)

    # Upgrade a previously imported card's derived snapshots exactly once;
    # rebuilding recent statistics must never increment career totals again.
    with sqlite3.connect(database) as db:
        db.execute('UPDATE scorecard_imports SET analytics_version = 0')
        db.execute("UPDATE player_recent_stats SET runs = 999999 WHERE player_id = 'batter'")
    assert run(database, [match_file], apply=True) == {'analytics_refreshed': 1}
    assert run(database, [match_file], apply=True) == {'unchanged': 1}
    with sqlite3.connect(database) as db:
        assert _career(db, 'player_batting_stats', 'Batter', 'runs') == (6,)
        assert db.execute("SELECT runs FROM player_recent_stats WHERE player_id = 'batter'").fetchone() == (1,)
        assert db.execute('SELECT analytics_version FROM scorecard_imports').fetchone() == (1,)

    # A derived refresh failure rolls back the entire corrected scorecard,
    # career totals and source revision, despite the per-match savepoint release.
    from data_pipeline.ingestion import scorecard_analytics
    corrected['meta']['revision'] = 4
    ball['runs'] = {'batter': 2, 'extras': 0, 'total': 2}
    match_file.write_text(json.dumps(corrected), encoding='utf-8')
    def reject_derived(*_args, **_kwargs):
        raise RuntimeError('derived refresh failed')
    with monkeypatch.context() as failed:
        failed.setattr(scorecard_analytics, 'refresh_derived_analytics', reject_derived)
        with pytest.raises(RuntimeError, match='derived refresh failed'):
            run(database, [match_file], apply=True)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT revision FROM scorecard_imports').fetchone() == (3,)
        assert db.execute('SELECT SUM(runs) FROM match_batting_summary').fetchone() == (1,)
        assert _career(db, 'player_batting_stats', 'Batter', 'runs') == (6,)
