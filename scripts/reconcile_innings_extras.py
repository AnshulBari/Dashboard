"""Repair legacy extras metadata only when catalog totals match official JSON.

Dry-run by default. Does not change batting/bowling cards or career baselines.
The temp staging table is transaction-local and contains innings totals only.
"""
import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
import json
import sys
from zipfile import ZipFile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import dotenv_values
import psycopg2
from psycopg2.extras import execute_values
from data_pipeline.ingestion import job_tracking
from data_pipeline.ingestion.scheduled_scorecards import PostgresStatements
from data_pipeline.ingestion.scorecard_analytics import refresh_derived_analytics
from data_pipeline.ingestion.scorecard_totals import _refresh_team

PATHS = ['data/raw/odi/odis_json.zip', 'data/raw/t20i/t20s_json.zip',
         'data/raw/test/tests_male_json.zip', 'data/raw/ipl_json.zip']


def source_rows(paths):
    for path in paths:
        with ZipFile(path) as archive:
            for filename in archive.namelist():
                if not filename.endswith('.json') or not Path(filename).stem.isdigit():
                    continue
                data = json.loads(archive.read(filename))
                if data['info'].get('gender') != 'male':
                    continue
                for number, innings in enumerate(data.get('innings', []), 1):
                    extras = Counter()
                    total = 0
                    for over in innings.get('overs', []):
                        for ball in over['deliveries']:
                            runs = ball['runs']
                            values = ball.get('extras', {})
                            if runs['total'] != runs['batter'] + runs['extras'] or runs['extras'] != sum(values.values()) or any(v < 0 for v in values.values()):
                                raise ValueError(f'Invalid source totals in {filename}')
                            total += runs['total']
                            extras.update(values)
                    penalty = sum(innings.get('penalty_runs', {}).values())
                    extras['penalty'] += penalty
                    yield (Path(filename).stem, number, total + penalty, sum(extras.values()),
                           *(extras[k] for k in ('wides', 'noballs', 'byes', 'legbyes', 'penalty')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--include-penalties', action='store_true', help='Also repair totals missing exactly the independently reconciled source penalty runs')
    args = parser.parse_args()
    rows = list(source_rows(PATHS))
    url = dotenv_values('.env')['DATABASE_URL'].replace('postgresql+psycopg2://', 'postgresql://', 1)
    with closing(psycopg2.connect(url, connect_timeout=8)) as conn:
        with conn, conn.cursor() as c:
            c.execute("SET LOCAL search_path TO crease_ingest, public")
            c.execute("SET LOCAL statement_timeout TO '30s'")
            c.execute('SELECT pg_try_advisory_xact_lock(365339301235)')
            if not c.fetchone()[0]:
                raise RuntimeError('Importer is busy; retry later')
            c.execute('CREATE TEMP TABLE extras_audit (source_id text, number int, total int, extras int, wides int, noballs int, byes int, legbyes int, penalty int, PRIMARY KEY(source_id,number)) ON COMMIT DROP')
            execute_values(c, 'INSERT INTO extras_audit VALUES %s', rows, page_size=1000)
            c.execute('''CREATE TEMP TABLE safe_extras ON COMMIT DROP AS
                SELECT i.id,m.id AS match_id,e.* FROM extras_audit e
                JOIN matches m ON m.external_id=e.source_id
                JOIN innings i ON i.match_id=m.id AND i.innings_number=e.number
                JOIN (SELECT innings_id,sum(runs) AS runs FROM match_batting_summary GROUP BY innings_id) b ON b.innings_id=i.id
                JOIN (SELECT innings_id,sum(runs_conceded) AS runs FROM match_bowling_summary GROUP BY innings_id) w ON w.innings_id=i.id
                WHERE (i.total_runs=e.total OR (%s AND e.penalty>0 AND i.total_runs=e.total-e.penalty))
                AND b.runs+e.extras=e.total
                AND w.runs+e.byes+e.legbyes+e.penalty=e.total
                AND (i.total_extras IS DISTINCT FROM e.extras OR i.extras_wides IS DISTINCT FROM e.wides
                  OR i.extras_noballs IS DISTINCT FROM e.noballs OR i.extras_byes IS DISTINCT FROM e.byes
                  OR i.extras_legbyes IS DISTINCT FROM e.legbyes OR i.extras_penalty IS DISTINCT FROM e.penalty)''', (args.include_penalties,))
            c.execute('SELECT count(*),count(DISTINCT match_id) FROM safe_extras')
            count, matches = c.fetchone()
            if count:
                db = PostgresStatements(c)
                run = job_tracking.started(db, 'backfill', job_name='innings-extras-reconciliation')
                c.execute('''UPDATE innings i SET total_runs=e.total,total_extras=e.extras,extras_wides=e.wides,
                    extras_noballs=e.noballs,extras_byes=e.byes,extras_legbyes=e.legbyes,extras_penalty=e.penalty
                    FROM safe_extras e WHERE i.id=e.id''')
                if args.include_penalties:
                    c.execute('SELECT DISTINCT match_id FROM safe_extras')
                    changed_ids = [row[0] for row in c.fetchall()]
                    refresh_derived_analytics(db, changed_ids)
                    c.execute('SELECT DISTINCT m.format,m.team_a_id,m.team_b_id FROM matches m JOIN safe_extras e ON e.match_id=m.id')
                    teams = {(fmt, team) for fmt,a,b in c.fetchall() for team in (a,b)}
                    for fmt,team in teams:
                        _refresh_team(db,team,fmt)
                job_tracking.finished(db, run, {'corrected': matches, 'innings_extras_reconciled': count}, job_name='innings-extras-reconciliation')
            if not args.apply:
                conn.rollback()
            print({'mode': 'apply' if args.apply else 'preview', 'source_innings': len(rows), 'safe_innings_repairs': count, 'matches': matches})


if __name__ == '__main__':
    main()
