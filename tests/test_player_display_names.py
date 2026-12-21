"""Display metadata must expand verified identities without changing scorecards."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.routes import matchups, players
from backend.models import entities  # noqa: F401
from backend.utils.database import Base
from backend.services.analytics import match_detail
from backend.utils.player_names import player_display_name
from backend.player_names_snapshot import PUBLISHED_NAMES
from setup import _create_sqlite_schema


HOLDER = '59a35da6-8bd3-4551-b722-eee17d584ca7'


def test_published_name_lookup_uses_uuid_not_shared_initials():
    assert player_display_name(HOLDER, 'JO Holder') == 'Jason Holder'
    assert player_display_name(str(uuid4()), 'JO Holder') == 'JO Holder'
    assert player_display_name(HOLDER, 'JO Holder', 'Jason Omar Holder') == 'Jason Omar Holder'
    assert player_display_name(HOLDER, 'JO Holder', 'JO Holder') == 'Jason Holder'
    assert player_display_name(None, None) is None


def test_packaged_names_equal_the_verified_profile_identity_source():
    source = json.loads((Path(__file__).parents[1] / 'data/reference/player_profiles.json').read_text(encoding='utf-8'))
    assert PUBLISHED_NAMES == {pid: row['source_name'].strip() for pid, row in source['players'].items()}


@pytest.fixture
def catalog():
    engine = create_engine('sqlite://')
    raw = engine.raw_connection()
    _create_sqlite_schema(raw)
    raw.close()
    Base.metadata.create_all(engine)
    bowler = str(uuid4())
    with Session(engine) as db:
        db.execute(text("INSERT INTO teams (id, canonical_name, short_name) VALUES ('gt', 'Gujarat Titans', 'GT'), ('mi', 'Mumbai Indians', 'MI')"))
        db.execute(text("""INSERT INTO players (id, canonical_name, full_name, country, role)
            VALUES (:holder, 'JO Holder', NULL, 'West Indies', 'allrounder'),
                   (:bowler, 'AB Bowler', 'Expanded Bowler', 'India', 'bowler')"""), {'holder': HOLDER, 'bowler': bowler})
        db.execute(text("INSERT INTO competitions (id, name, format) VALUES ('ipl', 'Indian Premier League', 'T20')"))
        for edition, match_date in [('2025', '2025-05-01'), ('2026', '2026-05-01')]:
            db.execute(text("INSERT INTO seasons (id, competition_id, name, start_date, end_date) VALUES (:id, 'ipl', :id, :date, :date)"), {'id': edition, 'date': match_date})
            db.execute(text("""INSERT INTO matches (id, format, match_date, competition_id, season_id, team_a_id, team_b_id, winner_id, result_type)
                VALUES (:id, 'T20', :date, 'ipl', :season, 'gt', 'mi', 'mi', 'win')"""), {'id': f'm{edition}', 'date': match_date, 'season': edition})
            db.execute(text("""INSERT INTO innings (id, match_id, innings_number, batting_team_id, bowling_team_id, total_runs, total_wickets, total_overs)
                VALUES (:id, :match, 1, 'gt', 'mi', 150, 1, 20)"""), {'id': f'i{edition}', 'match': f'm{edition}'})
            db.execute(text("""INSERT INTO match_batting_summary
                (id, match_id, innings_id, player_id, batting_team_id, runs, balls, fours, sixes, strike_rate, is_not_out, dismissal_type, bowler_id)
                VALUES (:id, :match, :innings, :holder, 'gt', 80, 50, 6, 4, 160, false, 'bowled', :bowler)"""),
                {'id': f'bat{edition}', 'match': f'm{edition}', 'innings': f'i{edition}', 'holder': HOLDER, 'bowler': bowler})
            db.execute(text("""INSERT INTO match_bowling_summary
                (id, match_id, innings_id, player_id, bowling_team_id, balls_bowled, overs, wickets, runs_conceded, maidens)
                VALUES (:id, :match, :innings, :bowler, 'mi', 24, 4, 1, 30, 0)"""),
                {'id': f'bowl{edition}', 'match': f'm{edition}', 'innings': f'i{edition}', 'bowler': bowler})
            for pid, runs in [(HOLDER, 80), (bowler, 120)]:
                db.execute(text("""INSERT INTO season_player_stats
                    (season_id, player_id, matches, batting_innings, bowling_innings, runs, balls_faced, not_outs, wickets, balls_bowled, runs_conceded)
                    VALUES (:season, :pid, 10, 10, 10, :runs, 60, 1, 5, 120, 100)"""),
                    {'season': edition, 'pid': pid, 'runs': runs})
        db.execute(text("INSERT INTO player_name_mappings (id, player_id, name_variant, source) VALUES (:id, :holder, 'Holder Alternate', 'test')"), {'id': str(uuid4()), 'holder': HOLDER})
        db.execute(text("""INSERT INTO batter_bowler_matchups
            (id, batter_id, bowler_id, format, total_balls, total_runs, total_wickets, dot_balls, boundaries, sixes)
            VALUES (:id, :holder, :bowler, 'T20', 20, 32, 1, 4, 3, 1)"""), {'id': str(uuid4()), 'holder': HOLDER, 'bowler': bowler})
        yield db, bowler
    engine.dispose()


def test_scorecard_and_matchup_names_preserve_ids_and_statistics(catalog):
    db, bowler = catalog
    scorecard = match_detail(db, 'm2026')
    batter = scorecard['innings'][0]['batting'][0]
    assert (batter['player_id'], batter['player_name'], batter['runs'], batter['balls']) == (HOLDER, 'Jason Holder', 80, 50)
    assert batter['dismissal'] == 'b Expanded Bowler'
    bowling = scorecard['innings'][0]['bowling'][0]
    assert (bowling['player_id'], bowling['player_name'], bowling['wickets']) == (bowler, 'Expanded Bowler', 1)
    row, = matchups.list_matchups(format='T20', limit=10, db=db)['matchups']
    assert (row['batter_name'], row['bowler_name'], row['total_runs']) == ('Jason Holder', 'Expanded Bowler', 32)


def test_ipl_search_uses_latest_edition_then_filters_before_pagination(catalog):
    db, _ = catalog
    whole = players._competition_season_players(db, 'IPL', 'latest', 'career_runs', 'desc', 50, 0)
    expected = next(row for row in whole['players'] if row['id'] == HOLDER)
    for search in ['Jason', 'Holder Alternate']:
        result = players._competition_season_players(db, 'IPL', 'latest', 'career_runs', 'desc', 1, 0, search=search)
        assert result['season']['name'] == '2026'
        assert result['total'] == 1
        actual, = result['players']
        assert actual['full_name'] == 'Jason Holder'
        assert actual['impact_score'] == expected['impact_score']
        assert actual['career_runs'] == 80
        assert actual['team_name'] == 'Gujarat Titans'
