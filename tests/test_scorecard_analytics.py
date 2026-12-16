"""Compact-card derived analytics, correction and format-isolation regressions."""

from datetime import date
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from sqlalchemy import create_engine

from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from data_pipeline.ingestion.scorecard_analytics import (
    _percentiles, _refresh_impact, refresh_derived_analytics,
)


@pytest.fixture
def catalog(tmp_path):
    path = tmp_path / 'catalog.db'
    engine = create_engine(f'sqlite:///{path.as_posix()}')
    Base.metadata.create_all(engine)
    engine.dispose()
    db = sqlite3.connect(path)
    db.execute('DROP TABLE IF EXISTS deliveries')
    db.execute('CREATE TABLE scorecard_lineups (match_id TEXT, player_id TEXT, team_id TEXT, PRIMARY KEY (match_id, player_id))')
    db.executemany('INSERT INTO teams (id, canonical_name, short_name) VALUES (?, ?, ?)', [('india', 'India', 'IND'), ('england', 'England', 'ENG')])
    db.executemany('INSERT INTO players (id, canonical_name) VALUES (?, ?)', [('a', 'Batter'), ('b', 'Bowler'), ('dnb', 'Did not bat')])
    db.executemany('INSERT INTO venues (id, name) VALUES (?, ?)', [('v1', 'Ground One'), ('v2', 'Ground Two')])
    db.execute("INSERT INTO competitions (id, name, format) VALUES ('c', 'Competition', 'T20I')")
    db.executemany("INSERT INTO seasons (id, competition_id, name) VALUES (?, 'c', ?)", [('s1', '2026'), ('s2', '2027')])
    yield db
    db.close()


def _match(db, name, *, match_format='T20I', match_date='2026-12-01', venue='v1', season='s1', live=False):
    db.execute(
        "INSERT INTO matches (id, external_id, format, match_date, venue_id, season_id, team_a_id, team_b_id, winner_id, result_type, is_live, total_deliveries) "
        "VALUES (?, ?, ?, ?, ?, ?, 'india', 'england', 'india', 'win', ?, 120)",
        (name, name, match_format, match_date, venue, season, live),
    )
    db.executemany('INSERT INTO scorecard_lineups VALUES (?, ?, ?)', [(name, 'a', 'india'), (name, 'b', 'england'), (name, 'dnb', 'india')])


def _innings(db, match_id, number, runs, *, balls=60, fours=10, sixes=5):
    innings_id = f'{match_id}-{number}'
    batter, bowler = ('a', 'b') if number % 2 else ('b', 'a')
    batting_team, bowling_team = ('india', 'england') if number % 2 else ('england', 'india')
    db.execute(
        'INSERT INTO innings (id, match_id, innings_number, batting_team_id, bowling_team_id, total_runs, total_wickets) VALUES (?, ?, ?, ?, ?, ?, 1)',
        (innings_id, match_id, number, batting_team, bowling_team, runs),
    )
    db.execute(
        'INSERT INTO match_batting_summary (id, match_id, innings_id, player_id, batting_team_id, runs, balls, fours, sixes, is_not_out) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, false)',
        (f'bat-{innings_id}', match_id, innings_id, batter, batting_team, runs, balls, fours, sixes),
    )
    db.execute(
        'INSERT INTO match_bowling_summary (id, match_id, innings_id, player_id, bowling_team_id, balls_bowled, runs_conceded, wickets, maidens) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0)',
        (f'bowl-{innings_id}', match_id, innings_id, bowler, bowling_team, balls, runs),
    )


def test_refresh_excludes_superovers_future_live_and_expired_recent(catalog):
    db = catalog
    _match(db, 'new')
    _innings(db, 'new', 1, 100)
    _innings(db, 'new', 2, 90)
    _innings(db, 'new', 3, 30, balls=6)
    _match(db, 'old', match_date='2024-01-01', venue='v2', season='s2')
    _innings(db, 'old', 1, 500)
    _match(db, 'future', match_date='2027-01-01')
    _innings(db, 'future', 1, 600)
    _match(db, 'live', live=True)
    _innings(db, 'live', 1, 700)
    db.execute("INSERT INTO player_recent_stats (player_id, format, window_start, runs) VALUES ('a', 'ODI', '2026-01-01', 123)")
    db.execute("INSERT INTO venue_stats (id, venue_id, format, avg_powerplay_runs, pace_wickets_pct) VALUES ('stale', 'v1', 'T20I', 99, 55)")

    counts = refresh_derived_analytics(db, ['new'], today=date(2026, 12, 16))
    assert counts == {'recent_players': 3, 'impact_players': 3, 'venues': 1, 'seasons': 1}
    assert db.execute("SELECT matches, batting_innings, runs, balls_faced, bowling_innings, wickets FROM player_recent_stats WHERE player_id = 'a' AND format = 'T20I'").fetchone() == (1, 1, 100, 60, 1, 1)
    assert db.execute("SELECT matches, batting_innings FROM player_recent_stats WHERE player_id = 'dnb' AND format = 'T20I'").fetchone() == (1, 0)
    assert db.execute("SELECT runs FROM player_recent_stats WHERE format = 'ODI'").fetchone() == (123,)
    assert db.execute("SELECT total_matches, avg_first_innings_score, avg_second_innings_score, highest_total, defending_wins, chasing_wins, avg_powerplay_runs, pace_wickets_pct FROM venue_stats WHERE venue_id = 'v1'").fetchone() == (1, 100, 90, 100, 1, 0, None, None)
    assert db.execute("SELECT matches, batting_innings, runs, hundreds, wickets, best_wickets, best_runs FROM season_player_stats WHERE season_id = 's1' AND player_id = 'a'").fetchone() == (1, 1, 100, 1, 1, 1, 90)
    assert db.execute("SELECT start_date, end_date FROM seasons WHERE id = 's1'").fetchone() == ('2026-12-01', '2026-12-01')
    first = db.execute("SELECT player_id, form_score FROM player_form ORDER BY player_id").fetchall()
    refresh_derived_analytics(db, ['new'], today=date(2026, 12, 16))
    assert db.execute("SELECT player_id, form_score FROM player_form ORDER BY player_id").fetchall() == first


def test_correction_removes_old_venue_and_season_contributions(catalog):
    db = catalog
    _match(db, 'move', match_date='2026-12-10')
    _innings(db, 'move', 1, 100)
    _innings(db, 'move', 2, 90)
    refresh_derived_analytics(db, ['move'], today=date(2026, 12, 16))
    db.execute("UPDATE matches SET venue_id = 'v2', season_id = 's2', match_date = '2026-12-01' WHERE id = 'move'")
    db.execute("UPDATE match_batting_summary SET runs = 120 WHERE match_id = 'move' AND player_id = 'a'")
    db.execute("UPDATE innings SET total_runs = 120 WHERE id = 'move-1'")
    refresh_derived_analytics(db, ['move'], [('T20I', 'v1', 's1')], today=date(2026, 12, 16))
    assert db.execute("SELECT COUNT(*) FROM venue_stats WHERE venue_id = 'v1'").fetchone() == (0,)
    assert db.execute("SELECT avg_first_innings_score FROM venue_stats WHERE venue_id = 'v2'").fetchone() == (120,)
    assert db.execute("SELECT COUNT(*) FROM season_player_stats WHERE season_id = 's1'").fetchone() == (0,)
    assert db.execute("SELECT runs FROM season_player_stats WHERE season_id = 's2' AND player_id = 'a'").fetchone() == (120,)
    assert db.execute("SELECT start_date, end_date FROM seasons WHERE id = 's1'").fetchone() == (None, None)
    assert db.execute("SELECT last_match_date FROM player_form WHERE player_id = 'a'").fetchone() == ('2026-12-01',)


def test_test_match_keeps_all_four_innings_and_has_no_t20_chase_metric(catalog):
    db = catalog
    _match(db, 'test', match_format='Test')
    for number, runs in enumerate([10, 20, 30, 40], 1):
        _innings(db, 'test', number, runs, fours=1, sixes=0)
    refresh_derived_analytics(db, ['test'], today=date(2026, 12, 16))
    assert db.execute("SELECT batting_innings, runs, bowling_innings FROM player_recent_stats WHERE player_id = 'a'").fetchone() == (2, 40, 2)
    assert db.execute("SELECT batting_innings, runs, wickets FROM season_player_stats WHERE player_id = 'a'").fetchone() == (2, 40, 2)
    assert db.execute('SELECT chasing_win_pct, defending_win_pct FROM venue_stats').fetchone() == (None, None)


def test_derived_failure_can_be_rolled_back_with_scorecard_transaction(catalog):
    db = catalog
    _match(db, 'new')
    _innings(db, 'new', 1, 100)
    refresh_derived_analytics(db, ['new'], today=date(2026, 12, 16))
    prior = db.execute('SELECT runs FROM player_recent_stats ORDER BY player_id').fetchall()
    db.execute("CREATE TRIGGER reject_venue BEFORE UPDATE ON venue_stats BEGIN SELECT RAISE(ABORT, 'venue update failed'); END")
    db.execute('SAVEPOINT batch')
    db.execute("UPDATE match_batting_summary SET runs = 150 WHERE match_id = 'new'")
    with pytest.raises(sqlite3.IntegrityError, match='venue update failed'):
        refresh_derived_analytics(db, ['new'], today=date(2026, 12, 16))
    db.execute('ROLLBACK TO batch')
    assert db.execute('SELECT runs FROM player_recent_stats ORDER BY player_id').fetchall() == prior
    assert db.execute("SELECT runs FROM match_batting_summary WHERE match_id = 'new'").fetchone() == (100,)


def test_percentiles_handle_ties_inverse_and_single_valid_value():
    assert _percentiles({'a': 10, 'b': 10, 'c': 20, 'd': None}) == {'a': 50, 'b': 50, 'c': 100, 'd': None}
    assert _percentiles({'a': 10, 'b': 20}, invert=True) == {'a': 100, 'b': 50}
    assert _percentiles({'a': None, 'b': 10}) == {'a': 50, 'b': 50}


def test_refresh_advances_expired_windows_and_clears_removed_format(catalog):
    db = catalog
    _match(db, 'move', match_date='2025-06-16')
    _innings(db, 'move', 1, 100)
    refresh_derived_analytics(db, ['move'], today=date(2026, 12, 16))
    assert db.execute("SELECT runs FROM player_recent_stats WHERE player_id = 'a'").fetchone() == (100,)
    # A maintenance call can expire the window even when no source changed.
    refresh_derived_analytics(db, [], [('T20I', None, None)], today=date(2026, 12, 17))
    assert db.execute('SELECT COUNT(*) FROM player_recent_stats').fetchone() == (0,)
    db.execute("UPDATE matches SET format = 'ODI' WHERE id = 'move'")
    refresh_derived_analytics(db, ['move'], [('T20I', 'v1', 's1')], today=date(2026, 12, 17))
    assert db.execute("SELECT COUNT(*) FROM venue_stats WHERE format = 'T20I'").fetchone() == (0,)
    assert db.execute("SELECT total_matches FROM venue_stats WHERE format = 'ODI'").fetchone() == (1,)


def test_analytics_imports_without_site_packages():
    # Serverless runtime deliberately excludes pandas/numpy and pipeline extras.
    result = subprocess.run(
        [sys.executable, '-S', '-c', 'import data_pipeline.ingestion.scorecard_analytics'],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def test_stdlib_impact_matches_existing_model_and_retains_context(catalog):
    pd = pytest.importorskip('pandas')
    from data_pipeline.pipeline.impact import compute_impact_scores_from_aggregates

    db = catalog
    batting = []
    bowling = []
    recent = []
    prior = []
    for index, player in enumerate(['a', 'b', 'dnb']):
        batting.append({'player_id': player, 'format': 'T20I', 'period': 'career', 'innings': 3 + index, 'runs': 100 + index * 40, 'batting_average': 30 + index * 10, 'strike_rate': 140 - index * 10})
        bowling.append({'player_id': player, 'format': 'T20I', 'period': 'career', 'innings': 5 + index, 'balls_bowled': 120, 'wickets': 4 + index, 'economy': 6 + index})
        recent.append({'player_id': player, 'format': 'T20I', 'matches': 3 + index, 'batting_innings': 2 + index, 'runs': 70 + index * 15, 'balls_faced': 40 + index * 5, 'bowling_innings': 2 + index, 'wickets': 2 + index, 'balls_bowled': 30 + index * 10, 'runs_conceded': 45 + index * 10})
        prior.append({'player_id': player, 'format': 'T20I', 'consistency_component': 60, 'opposition_strength_component': 65, 'match_situation_component': 70, 'efficiency_component': 55})
    for table, inputs in [('player_batting_stats', batting), ('player_bowling_stats', bowling), ('player_recent_stats', recent), ('player_form', prior)]:
        for index, entry in enumerate(inputs):
            entry = dict(entry)
            if table != 'player_recent_stats':
                entry['id'] = f'{table}-{index}'
            if table == 'player_recent_stats':
                entry['window_start'] = '2025-06-16'
            if table == 'player_form':
                entry['form_score'] = 1
            fields = ', '.join(entry)
            db.execute(f"INSERT INTO {table} ({fields}) VALUES ({', '.join('?' for _ in entry)})", tuple(entry.values()))
    expected = compute_impact_scores_from_aggregates(pd.DataFrame(prior), pd.DataFrame(batting), pd.DataFrame(bowling), pd.DataFrame(recent)).set_index('player_id')
    _refresh_impact(db, 'T20I', date(2026, 12, 16))
    for player, impact, opposition, pressure, consistency, efficiency in db.execute('SELECT player_id, form_score, opposition_strength_component, match_situation_component, consistency_component, efficiency_component FROM player_form'):
        assert impact == pytest.approx(expected.loc[player, 'impact_score'])
        assert (opposition, pressure, consistency, efficiency) == (65, 70, 60, 55)
