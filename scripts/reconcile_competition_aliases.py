"""Reconcile historical T20 World Cup names without changing career totals.

Dry run by default. Uses the existing production catalog configured in .env.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import dotenv_values
import psycopg2
from data_pipeline.ingestion.scheduled_scorecards import PostgresStatements
from data_pipeline.ingestion.scorecard_analytics import _refresh_season
from datetime import date
from data_pipeline.ingestion import job_tracking


def reconcile(db):
    target = db.execute("SELECT id FROM competitions WHERE name = ? AND format = 'T20I'", ("ICC Men's T20 World Cup",)).fetchone()
    if not target:
        raise ValueError('Canonical T20 World Cup is absent')
    target = target[0]
    old = db.execute("SELECT id FROM competitions WHERE name IN ('World T20', 'ICC World Twenty20') AND format = 'T20I'").fetchall()
    affected = []
    affected_seasons = set()
    for (cid,) in old:
        affected.extend(row[0] for row in db.execute('SELECT id FROM matches WHERE competition_id = ?', (cid,)).fetchall())
        seasons = db.execute('SELECT id, name FROM seasons WHERE competition_id = ?', (cid,)).fetchall()
        for sid, name in seasons:
            destination = db.execute('SELECT id FROM seasons WHERE competition_id = ? AND name = ?', (target, name)).fetchone()
            if destination:
                affected_seasons.add(destination[0])
                db.execute('UPDATE matches SET season_id = ? WHERE season_id = ?', (destination[0], sid))
                db.execute('DELETE FROM season_player_stats WHERE season_id = ?', (sid,))
                db.execute('DELETE FROM seasons WHERE id = ?', (sid,))
            else:
                affected_seasons.add(sid)
                db.execute('UPDATE seasons SET competition_id = ? WHERE id = ?', (target, sid))
        db.execute('UPDATE matches SET competition_id = ? WHERE competition_id = ?', (target, cid))
        db.execute('DELETE FROM competitions WHERE id = ?', (cid,))
    for sid in affected_seasons:
        _refresh_season(db, sid, date.today())
    return len(affected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    url = dotenv_values('.env')['DATABASE_URL'].replace('postgresql+psycopg2://', 'postgresql://', 1)
    with closing(psycopg2.connect(url, connect_timeout=8)) as conn:
        with conn, conn.cursor() as cursor:
            cursor.execute('SET LOCAL search_path TO crease_ingest, public')
            cursor.execute("SET LOCAL statement_timeout TO '20s'")
            cursor.execute('SELECT pg_try_advisory_xact_lock(365339301235)')
            if not cursor.fetchone()[0]:
                raise RuntimeError('Importer is busy; retry later')
            db = PostgresStatements(cursor)
            run = job_tracking.started(db, 'backfill', job_name='competition-alias-reconciliation')
            changed = reconcile(db)
            job_tracking.finished(db, run, {'analytics_refreshed': changed}, job_name='competition-alias-reconciliation')
            if not args.apply:
                conn.rollback()
            print({'mode': 'apply' if args.apply else 'preview', 'matches_relinked': changed})


if __name__ == '__main__':
    main()
