"""Coverage must distinguish source completeness, catalog presence and references."""
import runpy
import sqlite3
import json
from zipfile import ZipFile
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from backend.models import entities  # noqa
from backend.utils.database import Base
from backend.services import coverage
from data_pipeline.pipeline.competition_names import canonical_competition_name
from data_pipeline.pipeline.scorecards import compute_innings_totals


def test_coverage_distinguishes_missing_cards_and_dated_source_inventory(monkeypatch):
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        raw = conn.connection.driver_connection
        raw.executemany('INSERT INTO teams(id,canonical_name,short_name) VALUES (?,?,?)', [('a','India','IND'),('b','England','ENG')])
        raw.execute("INSERT INTO matches(id,external_id,format,match_date,team_a_id,team_b_id,total_deliveries) VALUES ('m','123','ODI','2023-01-01','a','b',100)")
    monkeypatch.setattr(coverage, 'source_inventory', lambda: {'checked_at':'2026-12-16', 'scope':'Retained source', 'source_url':'https://cricsheet.org/downloads/', 'matches':{'123':['ODI','2023-01-01','Cup','2023'],'456':['ODI','2023-01-02','Cup','2023']}})
    with Session(engine) as db:
        result = coverage.coverage_report(db)
    assert result['total_matches'] == 1
    assert result['formats'][0]['source_missing'] == 2
    assert {row['action'] for row in result['importable_missing']} == {'import','review_scorecard'}
    cwc = next(row for row in result['tournaments'] if row['name']=='ICC Cricket World Cup' and row['season']=='2023')
    assert cwc['status'] == 'partial'
    assert cwc['scorecards_available'] == 0
    assert cwc['expected_statistical_matches'] == 48
    assert result['checks']['batting_totals_mismatch'] == 0
    engine.dispose()


def test_alias_reconciliation_keeps_matches_and_player_totals_while_combining_season():
    reconcile = runpy.run_path('scripts/reconcile_competition_aliases.py')['reconcile']
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        db = conn.connection.driver_connection
        db.execute('CREATE TABLE scorecard_lineups(match_id TEXT,player_id TEXT,team_id TEXT)')
        db.executemany('INSERT INTO teams(id,canonical_name,short_name) VALUES (?,?,?)', [('a','India','IND'),('b','England','ENG')])
        db.execute("INSERT INTO players(id,canonical_name) VALUES ('p','Player')")
        db.executemany('INSERT INTO competitions(id,name,format) VALUES (?,?,?)', [('new',"ICC Men's T20 World Cup",'T20I'),('old','World T20','T20I')])
        db.executemany('INSERT INTO seasons(id,name,competition_id) VALUES (?,?,?)', [('s1','2014','new'),('s2','2014','old')])
        db.execute("INSERT INTO matches(id,external_id,format,match_date,team_a_id,team_b_id,competition_id,season_id,result_type) VALUES ('m','123','T20I','2014-01-01','a','b','old','s2','win')")
        db.execute("INSERT INTO player_batting_stats(id,player_id,format,period,runs) VALUES ('b','p','T20I','career',999)")
        assert reconcile(db) == 1
        assert db.execute('SELECT count(*) FROM matches').fetchone()[0] == 1
        assert db.execute('SELECT competition_id,season_id FROM matches').fetchone() == ('new','s1')
        assert db.execute('SELECT runs FROM player_batting_stats').fetchone()[0] == 999
        assert reconcile(db) == 0
    engine.dispose()


def test_historical_world_cup_aliases_do_not_merge_womens_or_qualifiers():
    assert canonical_competition_name('World T20') == "ICC Men's T20 World Cup"
    assert canonical_competition_name('ICC World Twenty20') == "ICC Men's T20 World Cup"
    assert canonical_competition_name("ICC Women's World Twenty20") == "ICC Women's World Twenty20"
    assert canonical_competition_name('World T20 Qualifier') == 'World T20 Qualifier'


def test_extras_reconciliation_derives_components_and_rejects_inconsistent_source(tmp_path):
    source_rows = runpy.run_path('scripts/reconcile_innings_extras.py')['source_rows']
    source = {'info': {'gender':'male'}, 'innings': [{'penalty_runs':{'pre':5}, 'overs':[{'deliveries':[
        {'runs':{'batter':4,'extras':0,'total':4}},
        {'runs':{'batter':0,'extras':1,'total':1},'extras':{'wides':1}},
        {'runs':{'batter':0,'extras':2,'total':2},'extras':{'legbyes':2}},
    ]}]}]}
    path=tmp_path/'source.zip'
    with ZipFile(path,'w') as archive:
        archive.writestr('123.json',json.dumps(source))
    assert list(source_rows([path])) == [('123',1,12,8,1,0,0,2,5)]
    assert compute_innings_totals(source)[0]['total_runs'] == 12
    source['innings'][0]['overs'][0]['deliveries'][0]['runs']['total']=100
    with ZipFile(path,'w') as archive:
        archive.writestr('123.json',json.dumps(source))
    with pytest.raises(ValueError,match='Invalid source totals'):
        list(source_rows([path]))
