"""Preview or apply a reviewed registry split with an affected-row backup.

Provider payloads and original source files are retained, hash-bound inputs.
This operator never fetches external data while holding a database transaction.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def load_profile_inputs(plan):
    from data_pipeline.ingestion.career_summaries import birthday,country_key,name_key
    people={person['registry_id']:person for person in plan['people']}
    result=[]
    primaries=[]
    for item in plan.get('profiles',[]):
        raw=Path(item['path']).read_bytes()
        if sha256(raw).hexdigest()!=item['sha256']:
            raise ValueError('Published profile payload changed after review')
        payload=json.loads(raw)
        person=people[item['registry_id']]
        actual=payload['identity']
        if (str(payload['source_player_id'])!=str(person['provider_ids'].get(payload['source']))
            or name_key(actual['name'])!=name_key(person['name'])
            or country_key(actual['country'])!=country_key(person['country'])
            or birthday(actual.get('date_of_birth'))!=birthday(person['date_of_birth'])):
            raise ValueError('Published name, country, birth date or provider identity changed')
        payload=deepcopy(payload)
        payload.setdefault('profile_fields',{}).update(display_name=actual['name'],legal_name=actual.get('full_name'))
        payload['profile_fields_source']={**payload.get('profile_fields_source',{}),
            'name_identity_verified':True,'review_reference':plan['reference']}
        if item.get('primary'):
            primaries.append(item['registry_id'])
        result.append((item,payload))
    if sorted(primaries)!=sorted(people):
        raise ValueError('Each separated person requires exactly one verified primary career source')
    return result


def apply_profiles(db,plan,inputs):
    from backend.services.career_metadata import save_profile_metadata
    from data_pipeline.ingestion.career_summaries import save_snapshots,save_sync_identity,snapshot_rows
    from backend.services.identity_split import canonical_player_uuid
    count=0
    people={p['registry_id']:p for p in plan['people']}
    for item,payload in inputs:
        person=people[item['registry_id']]
        pid=person.get('player_id') or canonical_player_uuid(item['registry_id'])
        if item.get('primary'):
            rows=snapshot_rows(pid,payload)
            count+=save_snapshots(db,rows)
            evidence={'method':'register_id','source_provider':payload['source'],
                'source_candidates':[payload['source_player_id']],'country':person['country'],
                'aliases':[person['name'],*person.get('aliases',[])],
                'review_reference':plan['reference'],'registry_id':item['registry_id'],
                'verified_date_of_birth':person['date_of_birth']}
            save_sync_identity(db,pid,payload,evidence)
        save_profile_metadata(db,pid,payload)
        icc=person['provider_ids'].get('ICC')
        if icc:
            from sqlalchemy import text
            db.execute(text('UPDATE players SET icc_id=:icc WHERE id=:id'),{'id':pid,'icc':str(icc)})
    return count


def import_unblocked(db,plan):
    from sqlalchemy import text
    from backend.services.identity_split import _PostgresRefreshStatements,_source
    from data_pipeline.ingestion.completed_scorecards import import_sources
    from data_pipeline.ingestion.import_tracking import resolve_review
    from data_pipeline.ingestion.scorecard_analytics import refresh_derived_analytics
    native=db.connection().connection.driver_connection
    cursor=native.cursor()
    adapter=_PostgresRefreshStatements(cursor)
    pending=plan.get('pending_matches',[])
    try:
        with TemporaryDirectory(prefix='crease-separated-scorecards-') as directory:
            archive=Path(directory)/'reviewed.zip'
            with ZipFile(archive,'w') as output:
                for match in pending:
                    data=_source(match)
                    review=db.execute(text('SELECT fingerprint,reason FROM crease_ingest.scorecard_import_reviews WHERE external_id=:id AND resolved_at IS NULL'),{'id':match['external_id']}).first()
                    if review:
                        if review.fingerprint!=match['source_sha256'] or 'identity under review' not in review.reason:
                            raise ValueError('An unblocked fixture has a different unresolved import problem')
                        resolve_review(adapter,match['external_id'])
                    # _source verified the exact original bytes. Preserve them
                    # for the importer's revision/fingerprint replay contract.
                    if match.get('source_member'):
                        with ZipFile(match['source_path']) as source:
                            raw=source.read(match['source_member'])
                    else:
                        raw=Path(match['source_path']).read_bytes()
                    output.writestr(match['external_id']+'.json',raw)
            counts=(import_sources(adapter,[archive],eligible_only=True,track_reviews=True,refresh_analytics=False)
                    if pending else {})
        if counts.get('review') or counts.get('review_deferred'):
            raise ValueError('An unblocked scorecard failed validation; the split was rolled back')
        scopes=set()
        for match in plan['matches']:
            row=db.execute(text('SELECT format,season_id FROM matches WHERE id=:id'),{'id':match['match_id']}).one()
            scopes.add((row.format,None,str(row.season_id) if row.season_id else None))
        added_ids=set()
        for match in pending:
            row=db.execute(text('SELECT id FROM matches WHERE external_id=:id'),{'id':match['external_id']}).first()
            if not row:
                raise ValueError('An unblocked scorecard is still absent')
            added_ids.add(str(row.id))
            db.execute(text("""UPDATE scorecard_source_manifest SET status='available',updated_at=:now
                WHERE source='cricsheet' AND external_id=:id AND fingerprint=:fingerprint AND status='review'"""),
                {'now':datetime.now(timezone.utc).isoformat(),'id':match['external_id'],'fingerprint':match['source_sha256']})
        analytics=refresh_derived_analytics(adapter,added_ids,previous_scopes=scopes)
        return {'counts':dict(counts),'analytics':analytics}
    finally:
        cursor.close()


def run(plan, *, apply=False, rehearse=False, expected_state_hash=None, report_path=None):
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    from backend.utils.database import engine
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from backend.services.identity_split import (
        apply_identity_split,identity_split_backup,preview_identity_split,_PostgresRefreshStatements,
    )
    from backend.services.player_statistics import clear_population_cache,player_population
    from backend.services.career_records import clear_schema_cache
    from data_pipeline.ingestion import job_tracking
    inputs=load_profile_inputs(plan)
    now=datetime.now(timezone.utc)
    with Session(engine) as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
        db.execute(text("SET LOCAL statement_timeout TO '60s'"))
        if not (apply or rehearse):
            db.execute(text('SET TRANSACTION READ ONLY'))
        elif not db.execute(text('SELECT pg_try_advisory_xact_lock(365339301235)')).scalar():
            raise ValueError('Another scorecard writer is active; retry this operation later')
        clear_schema_cache()
        preview=preview_identity_split(db,plan)
        report={'checked_at':now.isoformat(),'applied':False,'rehearsal':rehearse,'preview':preview}
        if (apply or rehearse) and preview['status']!='already_applied':
            if expected_state_hash!=preview['state_hash']:
                raise ValueError('The affected preimage changed; repeat the read-only preview')
            backup=identity_split_backup(db,plan)
            pending_ids=[m['external_id'] for m in plan.get('pending_matches',[])]
            if pending_ids:
                from sqlalchemy import bindparam
                backup['pending_manifest']=[dict(r) for r in db.execute(text('SELECT * FROM scorecard_source_manifest WHERE external_id IN :ids').bindparams(bindparam('ids',expanding=True)),{'ids':pending_ids}).mappings()]
                backup['pending_reviews']=[dict(r) for r in db.execute(text('SELECT * FROM crease_ingest.scorecard_import_reviews WHERE external_id IN :ids').bindparams(bindparam('ids',expanding=True)),{'ids':pending_ids}).mappings()]
            # Newly unblocked cards also update opponents and derived cohorts.
            backup['import_and_analytics_preimage']={}
            for table in ('public.players','public.teams','public.venues','public.competitions','public.seasons',
                          'public.player_batting_stats','public.player_bowling_stats','public.team_performance',
                          'public.player_recent_stats','public.player_form','public.venue_stats','public.season_player_stats',
                          'crease_ingest.scorecard_imports','crease_ingest.scorecard_lineups',
                          'crease_ingest.scorecard_player_ids','crease_ingest.scorecard_career_baselines',
                          'crease_ingest.scorecard_import_reviews','crease_ingest.scorecard_job_state','crease_ingest.scorecard_job_runs'):
                backup['import_and_analytics_preimage'][table]=[dict(row) for row in db.execute(text('SELECT * FROM '+table)).mappings()]
            destination=ROOT/'data/processed'/f'identity-split-backup-{now:%Y%m%dT%H%M%S}.json.gz'
            destination.parent.mkdir(parents=True,exist_ok=True)
            with gzip.open(destination,'xt',encoding='utf-8') as output:
                json.dump(backup,output,default=str)
            report['backup']={'path':str(destination),'sha256':sha256(destination.read_bytes()).hexdigest()}
            report['split']=apply_identity_split(db,plan,expected_state_hash=expected_state_hash)
            report['career_formats_written']=apply_profiles(db,plan,inputs)
            report['unblocked']=import_unblocked(db,plan)
            report['profiles']=[{'id':owner['player_id'],'name':owner['name'],'stats':[
                {key:row.get(key) for key in ('career_runs','career_wickets','impact_score','impact_context')}
                for row in player_population(db,'International',player_id=owner['player_id'],use_cache=False)]}
                for owner in report['split']['owners']]
            cursor=db.connection().connection.driver_connection.cursor()
            try:
                adapter=_PostgresRefreshStatements(cursor)
                job='completed-scorecards-identity-split'
                run_id=job_tracking.started(adapter,'backfill',job_name=job)
                job_tracking.finished(adapter,run_id,{**report['unblocked']['counts'],'daily_analytics_refreshed':1},job_name=job)
            finally:
                cursor.close()
            if apply:
                db.commit()
                report['applied']=True
                clear_population_cache()
            else:
                db.rollback()
        else:
            db.rollback()
    if report_path:
        report_path.parent.mkdir(parents=True,exist_ok=True)
        report_path.write_text(json.dumps(report,indent=2,default=str)+'\n',encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan',type=Path,required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--apply',action='store_true')
    mode.add_argument('--rehearse',action='store_true',help='Exercise the full backed-up write transaction and roll it back')
    parser.add_argument('--expected-state-hash')
    parser.add_argument('--report',type=Path,default=ROOT/'data/processed/identity-split-preview.json')
    args=parser.parse_args()
    try:
        report=run(json.loads(args.plan.read_text(encoding='utf-8')),apply=args.apply,rehearse=args.rehearse,
                   expected_state_hash=args.expected_state_hash,report_path=args.report)
    except Exception as exc:
        # Connection errors may include credentials; retain only safe operator
        # validation messages and an error class in terminal output.
        message=str(exc) if isinstance(exc,ValueError) else 'Database operation failed; transaction rolled back'
        print(json.dumps({'error_type':type(exc).__name__,'message':message}))
        raise SystemExit(1)
    print(json.dumps({'applied':report['applied'],'status':report['preview']['status'],
        'owners':report['preview']['owners'],'moves':report['preview']['moves'],
        'state_hash':report['preview']['state_hash'],'unblocked':report.get('unblocked'),
        'profiles':report.get('profiles'),'report':str(args.report)},default=str))


if __name__=='__main__':
    main()
