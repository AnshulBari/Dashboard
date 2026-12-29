"""Source-proven separation preserves figures and counts managed additions once."""
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.services.identity_split import (
    IdentitySplitError, _digest, _inventory, _reference_rows, apply_identity_split, canonical_player_uuid, preview_identity_split,
)
from backend.utils.database import Base
from data_pipeline.pipeline.scorecards import compute_innings_totals, compute_scorecard_from_json


@pytest.fixture
def catalog(tmp_path):
    engine=create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db=Session(engine)
    for sql in (
        'CREATE TABLE scorecard_player_ids(source_id TEXT PRIMARY KEY,player_id TEXT UNIQUE REFERENCES players(id))',
        'CREATE TABLE scorecard_imports(external_id TEXT PRIMARY KEY,revision INTEGER,fingerprint TEXT,analytics_version INTEGER DEFAULT 0)',
        'CREATE TABLE scorecard_lineups(match_id TEXT REFERENCES matches(id),player_id TEXT REFERENCES players(id),team_id TEXT REFERENCES teams(id),PRIMARY KEY(match_id,player_id))',
        'CREATE TABLE scorecard_career_baselines(stat_table TEXT,player_id TEXT REFERENCES players(id),format TEXT,totals TEXT,PRIMARY KEY(stat_table,player_id,format))',
    ):
        db.execute(text(sql))
    anchor,partner,opponent=(str(uuid4()) for _ in range(3))
    teams={name:str(uuid4()) for name in ('South Africa','Isle of Man','Namibia')}
    for name,tid in teams.items():
        db.execute(text('INSERT INTO teams(id,canonical_name,short_name) VALUES(:id,:name,:name)'),{'id':tid,'name':name})
    for pid,name in ((anchor,'D Jansen'),(partner,'Partner'),(opponent,'Opponent')):
        db.execute(text('INSERT INTO players(id,canonical_name,is_active) VALUES(:id,:name,true)'),{'id':pid,'name':name})
    db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES(:id,'Composite','{}','2026-12-27')"),{'id':anchor})
    db.execute(text("INSERT INTO scorecard_player_ids VALUES('8dc152d1',:id)"),{'id':anchor})
    db.execute(text("INSERT INTO player_batting_stats(id,player_id,format,period,matches,innings,runs) VALUES(:id,:pid,'T20I','career',4,2,10)"),{'id':str(uuid4()),'pid':anchor})
    db.execute(text("INSERT INTO scorecard_career_baselines VALUES('player_batting_stats',:pid,'T20I',:totals)"),{'pid':anchor,'totals':json.dumps({'runs':10})})
    plan={'anchor_id':anchor,'reference':'synthetic-registry-reviewed','deactivate_anchor':True,'people':[
        {'registry_id':'8dc152d1','name':'Duan Jansen','country':'South Africa','team_id':teams['South Africa'],'aliases':['D Jansen']},
        {'registry_id':'c90346a0','name':'Dollin Jansen','country':'Isle of Man','team_id':teams['Isle of Man'],'aliases':['D Jansen']}], 'matches':[]}
    for number,registry,kind in ((1,'8dc152d1','bat'),(2,'c90346a0','bat'),(3,'c90346a0','dnb'),(4,'8dc152d1','bowl')):
        mid=str(uuid4()); external=str(9900000+number)
        own='South Africa' if registry=='8dc152d1' else 'Isle of Man'
        names={'D Jansen':anchor,'Partner':partner,'Opponent':opponent}
        info={'gender':'male','team_type':'international','match_type':'T20','balls_per_over':6,
              'dates':['2026-07-01'],'teams':[own,'Namibia'],'players':{own:['D Jansen','Partner'],'Namibia':['Opponent']},
              'registry':{'people':{'D Jansen':registry,'Partner':'11111111','Opponent':'22222222'}},
              'outcome':{'winner':own,'by':{'runs':4}}}
        batter,bowler,non_striker=('Opponent','D Jansen','Opponent') if kind=='bowl' else ('Partner','Opponent','Partner') if kind=='dnb' else ('D Jansen','Opponent','Partner')
        delivery={'batter':batter,'non_striker':non_striker,'bowler':bowler,'runs':{'batter':0 if kind=='bowl' else 6 if number==2 else 4,'extras':0,'total':0 if kind=='bowl' else 6 if number==2 else 4}}
        if kind=='bowl':delivery['wickets']=[{'player_out':'Opponent','kind':'bowled'}]
        if number==1:info['player_of_match']=['D Jansen']
        data={'meta':{'revision':1},'info':info,'innings':[{'team':'Namibia' if kind=='bowl' else own,'overs':[{'over':0,'deliveries':[delivery]}]}]}
        path=tmp_path/f'{external}.json'; raw=json.dumps(data).encode();path.write_bytes(raw)
        plan['matches'].append({'match_id':mid,'external_id':external,'registry_id':registry,'source_path':str(path),'source_sha256':sha256(raw).hexdigest()})
        totals=compute_innings_totals(data)[0]
        db.execute(text("""INSERT INTO matches(id,external_id,format,match_date,team_a_id,team_b_id,result_type,is_live,total_deliveries,total_innings,player_of_match_id)
            VALUES(:id,:external,'T20I','2026-07-01',:a,:b,'win',false,1,1,:pom)"""),{'id':mid,'external':external,'a':teams[own],'b':teams['Namibia'],'pom':anchor if number==1 else None})
        iid=str(uuid4());bat_team=teams[data['innings'][0]['team']];bowl_team=teams[own] if kind=='bowl' else teams['Namibia']
        db.execute(text("""INSERT INTO innings(id,match_id,innings_number,batting_team_id,bowling_team_id,total_runs,total_wickets,total_overs)
            VALUES(:id,:match,1,:bat,:bowl,:runs,:wickets,0.1)"""),{'id':iid,'match':mid,'bat':bat_team,'bowl':bowl_team,'runs':totals['total_runs'],'wickets':totals['total_wickets']})
        bat,bowl=compute_scorecard_from_json(data)
        for (_,name),row in bat.items():
            db.execute(text("""INSERT INTO match_batting_summary(id,match_id,innings_id,player_id,batting_team_id,runs,balls,fours,sixes,is_not_out,bowler_id)
                VALUES(:id,:match,:innings,:player,:team,:runs,:balls,:fours,:sixes,:notout,:bowler)"""),
                {'id':str(uuid4()),'match':mid,'innings':iid,'player':names[name],'team':bat_team,'runs':row['runs'],'balls':row['balls'],'fours':row['fours'],'sixes':row['sixes'],'notout':row['is_not_out'],'bowler':names.get(row['dismissal_bowler'])})
        for (_,name),row in bowl.items():
            db.execute(text("""INSERT INTO match_bowling_summary(id,match_id,innings_id,player_id,bowling_team_id,balls_bowled,runs_conceded,wickets,maidens)
                VALUES(:id,:match,:innings,:player,:team,:balls,:runs,:wickets,:maidens)"""),
                {'id':str(uuid4()),'match':mid,'innings':iid,'player':names[name],'team':bowl_team,'balls':row['balls'],'runs':row['runs'],'wickets':row['wickets'],'maidens':row['maidens']})
        if number==4:
            db.execute(text("INSERT INTO scorecard_imports VALUES(:id,1,'original',0)"),{'id':external})
            db.execute(text('INSERT INTO scorecard_lineups VALUES(:mid,:pid,:tid)'),{'mid':mid,'pid':anchor,'tid':teams[own]})
    yield db,plan
    db.close();engine.dispose()


def test_split_rekeys_source_proven_figures_and_counts_unmanaged_and_managed_once(catalog):
    db,plan=catalog
    preview=preview_identity_split(db,plan)
    assert preview['status']=='ready'
    before=[tuple(row) for row in db.execute(text('SELECT id,runs,balls FROM match_batting_summary ORDER BY id'))]
    result=apply_identity_split(db,plan,expected_state_hash=preview['state_hash'])
    assert result['status']=='applied'
    assert before==[tuple(row) for row in db.execute(text('SELECT id,runs,balls FROM match_batting_summary ORDER BY id'))]
    duan,dollin=(canonical_player_uuid(r) for r in ('8dc152d1','c90346a0'))
    totals={str(r[0]):tuple(r[1:]) for r in db.execute(text("SELECT player_id,matches,innings,runs FROM player_batting_stats WHERE player_id<>:anchor"),{'anchor':plan['anchor_id']})}
    assert totals[duan]==(2,1,4)
    assert totals[dollin]==(2,1,6)
    assert db.execute(text("SELECT wickets FROM player_bowling_stats WHERE player_id=:id"),{'id':duan}).scalar()==1
    assert db.execute(text('SELECT COUNT(*) FROM scorecard_imports')).scalar()==1
    assert db.execute(text('SELECT COUNT(*) FROM scorecard_lineups WHERE player_id=:id'),{'id':dollin}).scalar()==2
    assert db.execute(text('SELECT COUNT(*) FROM player_identity_splits')).scalar()==2
    assert db.execute(text('SELECT COUNT(*) FROM player_team_affiliations WHERE player_id IN (:a,:b)'),{'a':duan,'b':dollin}).scalar()==2
    assert db.execute(text('SELECT COUNT(*) FROM player_identity_reviews WHERE player_id=:id'),{'id':plan['anchor_id']}).scalar()==1
    assert db.execute(text('SELECT is_active FROM players WHERE id=:id'),{'id':plan['anchor_id']}).scalar()==0
    again=apply_identity_split(db,plan,expected_state_hash='replay')
    assert again['status']=='already_applied'
    assert db.execute(text('SELECT COUNT(*) FROM scorecard_lineups')).scalar()==4


@pytest.mark.parametrize('failure',['hash','missing_match','changed_preimage','unknown_fk','live_fk','target_collision'])
def test_split_fails_before_writes_when_ownership_or_preimage_is_not_proven(catalog,failure):
    db,plan=catalog
    expected=preview_identity_split(db,plan)['state_hash']
    if failure=='hash':plan['matches'][0]['source_sha256']='0'*64
    elif failure=='missing_match':plan['matches']=plan['matches'][:-1]
    elif failure=='changed_preimage':db.execute(text('UPDATE players SET role=\'bowler\' WHERE id=:id'),{'id':plan['anchor_id']})
    elif failure in {'unknown_fk','live_fk'}:
        name='unreviewed_refs' if failure=='unknown_fk' else 'live_matches'
        column='player_id' if failure=='unknown_fk' else 'current_bowler_id'
        db.execute(text(f'CREATE TABLE {name}(id TEXT PRIMARY KEY,{column} TEXT REFERENCES players(id))'))
        db.execute(text(f'INSERT INTO {name} VALUES(\'row\',:id)'),{'id':plan['anchor_id']})
    else:
        db.execute(text("INSERT INTO players(id,canonical_name) VALUES(:id,'Existing')"),{'id':canonical_player_uuid('8dc152d1')})
    before=db.execute(text('SELECT COUNT(*) FROM players')).scalar()
    with pytest.raises(IdentitySplitError):apply_identity_split(db,plan,expected_state_hash=expected)
    assert db.execute(text('SELECT COUNT(*) FROM player_identity_splits')).scalar()==0
    assert db.execute(text('SELECT COUNT(*) FROM players')).scalar()==before


def test_wrong_source_registry_cannot_assign_an_old_fixture_to_another_person(catalog):
    db,plan=catalog
    altered=deepcopy(plan)
    altered['matches'][0]['registry_id']='c90346a0'
    with pytest.raises(IdentitySplitError,match='registry'):
        preview_identity_split(db,altered)


def test_matching_roster_cannot_validate_corrupted_participant_figures(catalog):
    db,plan=catalog
    db.execute(text('UPDATE match_batting_summary SET runs=runs+1 WHERE player_id=:id'),{'id':plan['anchor_id']})
    with pytest.raises(IdentitySplitError,match='figures differ'):
        preview_identity_split(db,plan)


def test_dismissal_owner_requires_source_proof_even_when_registry_roster_matches(catalog):
    db,plan=catalog
    # The source's first innings has no dismissal. An accidental anchor-valued
    # bowler FK there must not inherit credibility from another match's roster.
    db.execute(text('UPDATE match_batting_summary SET bowler_id=:anchor WHERE match_id=:id'),
               {'anchor':plan['anchor_id'],'id':plan['matches'][0]['match_id']})
    with pytest.raises(IdentitySplitError,match='Dismissal identity'):
        preview_identity_split(db,plan)


def test_global_alias_cannot_silently_keep_a_mixed_career_after_a_split(catalog):
    db,plan=catalog
    alias=str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name) VALUES(:id,'Alternate shared name')"),{'id':alias})
    db.execute(text("""INSERT INTO player_identity_links(alias_player_id,canonical_player_id,evidence,created_at)
        VALUES(:alias,:anchor,'{}','2026-12-27')"""),{'alias':alias,'anchor':plan['anchor_id']})
    with pytest.raises(IdentitySplitError,match='alias-ownership review'):
        preview_identity_split(db,plan)


def provider_quarantine(db,plan):
    from test_career_reads import source
    source(db,plan['anchor_id'],'T20I')
    plan['people'][1]['provider_ids']={'Published source':'1'}
    db.execute(text("""INSERT INTO career_sync_players
        (player_id,source_player_id,source_name,source_url,identity_method,identity_evidence,next_check_at,attempts)
        VALUES (:id,'1','Verified Player','https://example.com/player/1','reviewed',:evidence,'2026-12-29',0)"""),
        {'id':plan['anchor_id'],'evidence':json.dumps({'source_provider':'Published source'})})
    originals={table:dict(db.execute(text(f'SELECT * FROM {table} WHERE player_id=:id'),
                  {'id':plan['anchor_id']}).mappings().one())
               for table in ('player_career_records','career_sync_players')}
    plan['quarantined_source_records']=[{'table_name':table,'row_sha256':_digest(row),
        'registry_id':'c90346a0','source':'Published source','source_player_id':'1',
        'reason':'Retain exact old source record on the held anchor; independently refresh the new owner.'}
        for table,row in originals.items()]
    return originals


def test_explicit_provider_quarantine_preserves_old_rows_without_copying_them_to_either_person(catalog):
    db,plan=catalog
    originals=provider_quarantine(db,plan)
    preview=preview_identity_split(db,plan)
    apply_identity_split(db,plan,expected_state_hash=preview['state_hash'])
    for table,before in originals.items():
        assert dict(db.execute(text(f'SELECT * FROM {table}')).mappings().one())==before
    assert db.execute(text('SELECT COUNT(*) FROM player_identity_reviews WHERE player_id=:id'),
                      {'id':plan['anchor_id']}).scalar()==1
    assert preview_identity_split(db,plan)['status']=='already_applied'


@pytest.mark.parametrize('failure',['missing','changed_row','wrong_owner','wrong_provider','extra_row','profile_record'])
def test_provider_quarantine_never_weakens_the_default_source_ownership_guard(catalog,failure):
    db,plan=catalog
    provider_quarantine(db,plan)
    if failure=='missing': plan.pop('quarantined_source_records')
    elif failure=='changed_row': db.execute(text("UPDATE career_sync_players SET attempts=1 WHERE player_id=:id"),{'id':plan['anchor_id']})
    elif failure=='wrong_owner': plan['quarantined_source_records'][0]['registry_id']='8dc152d1'
    elif failure=='wrong_provider': plan['quarantined_source_records'][0]['source_player_id']='different'
    elif failure=='extra_row': plan['quarantined_source_records'].append({**plan['quarantined_source_records'][0],'row_sha256':'0'*64})
    else: plan['quarantined_source_records'][0]['table_name']='player_profile_records'
    with pytest.raises(IdentitySplitError):
        preview_identity_split(db,plan)
    assert db.execute(text('SELECT COUNT(*) FROM player_identity_splits')).scalar()==0


def existing_owner(db,plan):
    from test_career_reads import source
    pid=str(uuid4())
    db.execute(text("""INSERT INTO players(id,canonical_name,full_name,country,date_of_birth,icc_id,is_active)
        VALUES(:id,'D Jansen (2)','Duan Jansen','South Africa','2000-05-01','70815',true)"""),{'id':pid})
    source(db,pid,'T20I',country='South Africa')
    db.execute(text('UPDATE match_batting_summary SET player_id=:pid WHERE player_id=:anchor AND match_id=:mid'),
        {'pid':pid,'anchor':plan['anchor_id'],'mid':plan['matches'][0]['match_id']})
    person=plan['people'][0]
    person.update(player_id=pid,date_of_birth='2000-05-01',provider_ids={'ICC':'70815','Published source':'1'})
    def bind_review():
        person['existing_owner']={'player_sha256':_digest(dict(db.execute(text('SELECT * FROM players WHERE id=:id'),{'id':pid}).mappings().one())),
            'references_sha256':_digest(_reference_rows(db,_inventory(db),{pid})),
            'reason':'Exact birth date and ICC identity independently prove the existing source-backed person.'}
    bind_review()
    return pid,bind_review


def test_a_verified_existing_person_keeps_their_uuid_source_records_and_original_scorecard(catalog):
    db,plan=catalog
    pid,_=existing_owner(db,plan)
    card=tuple(db.execute(text('SELECT id,player_id,runs,balls FROM match_batting_summary WHERE player_id=:id'),{'id':pid}).one())
    career=dict(db.execute(text('SELECT * FROM player_career_records WHERE player_id=:id'),{'id':pid}).mappings().one())
    preview=preview_identity_split(db,plan)
    apply_identity_split(db,plan,expected_state_hash=preview['state_hash'])
    assert tuple(db.execute(text('SELECT id,player_id,runs,balls FROM match_batting_summary WHERE id=:id'),{'id':card[0]}).one())==card
    assert dict(db.execute(text('SELECT * FROM player_career_records WHERE player_id=:id'),{'id':pid}).mappings().one())==career
    assert db.execute(text('SELECT COUNT(*) FROM players WHERE id=:id'),{'id':canonical_player_uuid('8dc152d1')}).scalar()==0
    assert db.execute(text('SELECT runs FROM player_batting_stats WHERE player_id=:id'),{'id':pid}).scalar()==4
    assert preview_identity_split(db,plan)['status']=='already_applied'


def test_reviewed_existing_owner_accepts_the_scheduler_legacy_cricbuzz_queue_contract(catalog):
    db,plan=catalog
    pid,bind_review=existing_owner(db,plan)
    plan['people'][0]['provider_ids']['Cricbuzz']='19013'
    db.execute(text("""INSERT INTO career_sync_players
        (player_id,source_player_id,source_name,source_url,identity_method,identity_evidence,next_check_at,attempts)
        VALUES(:id,'19013','Duan Jansen','https://www.cricbuzz.com/profiles/19013/player','reviewed','{}','2026-12-29',0)"""),{'id':pid})
    bind_review()
    assert preview_identity_split(db,plan)['status']=='ready'


@pytest.mark.parametrize('failure',['missing_review','changed_reference','wrong_dob','wrong_icc','provider','unknown_fk','held','baseline','missing_fixture','duplicate_owner'])
def test_existing_person_reuse_requires_complete_identity_and_reference_proof(catalog,failure):
    db,plan=catalog
    pid,bind_review=existing_owner(db,plan)
    if failure=='missing_review': plan['people'][0].pop('existing_owner')
    elif failure=='changed_reference': db.execute(text('UPDATE player_career_records SET runs=runs+1 WHERE player_id=:id'),{'id':pid})
    elif failure=='wrong_dob': plan['people'][0]['date_of_birth']='2000-05-02'
    elif failure=='wrong_icc': plan['people'][0]['provider_ids']['ICC']='different'
    elif failure=='provider':
        db.execute(text("UPDATE player_career_records SET source_player_id='different' WHERE player_id=:id"),{'id':pid});bind_review()
    elif failure=='unknown_fk':
        db.execute(text('CREATE TABLE unknown_owner_refs(id TEXT PRIMARY KEY,player_id TEXT REFERENCES players(id))'))
        db.execute(text("INSERT INTO unknown_owner_refs VALUES('row',:id)"),{'id':pid});bind_review()
    elif failure=='held':
        db.execute(text("INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at) VALUES(:id,'Not verified','{}','2026-12-29')"),{'id':pid});bind_review()
    elif failure=='baseline':
        db.execute(text("INSERT INTO scorecard_career_baselines VALUES('player_batting_stats',:id,'T20I','{}')"),{'id':pid});bind_review()
    elif failure=='missing_fixture': plan['matches']=plan['matches'][1:]
    else: plan['people'][1].update(player_id=pid,existing_owner=plan['people'][0]['existing_owner'])
    with pytest.raises(IdentitySplitError): preview_identity_split(db,plan)
    assert db.execute(text('SELECT COUNT(*) FROM player_identity_splits')).scalar()==0
