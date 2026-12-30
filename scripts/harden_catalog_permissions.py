"""Audit, rehearse or apply server-only catalog permissions without data writes."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from dotenv import load_dotenv
load_dotenv(ROOT/'.env')

from sqlalchemy import text
from backend.utils.database import engine

MIGRATION = ROOT/'database/migrations/20261230_server_only_catalog_permissions.sql'


def snapshot(db):
    relations = [dict(row) for row in db.execute(text('''
        SELECT c.relname AS name,c.relkind AS kind,c.relrowsecurity AS rls,
            c.relforcerowsecurity AS force_rls,c.relacl::text AS acl,
            jsonb_object_agg(r.rolname,jsonb_build_object(
                'select',has_table_privilege(r.rolname,c.oid,'SELECT'),
                'insert',has_table_privilege(r.rolname,c.oid,'INSERT'),
                'update',has_table_privilege(r.rolname,c.oid,'UPDATE'),
                'delete',has_table_privilege(r.rolname,c.oid,'DELETE'),
                'truncate',has_table_privilege(r.rolname,c.oid,'TRUNCATE'))) AS web_privileges
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_roles r ON r.rolname IN ('anon','authenticated')
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m')
          AND c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
        GROUP BY c.oid ORDER BY c.relname''')).mappings()]
    defaults = [dict(row) for row in db.execute(text('''
        SELECT COALESCE(n.nspname,'global') AS schema,d.defaclobjtype AS type,
            d.defaclacl::text AS acl FROM pg_default_acl d
        LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
        WHERE d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname=current_user)
          AND (d.defaclnamespace=0 OR n.nspname='public') ORDER BY schema,type''')).mappings()]
    return {'relations':relations,'defaults':defaults}


def row_counts(db,relations):
    quote = db.dialect.identifier_preparer.quote
    tables = [row['name'] for row in relations if row['kind'] in ('r','p')]
    statement = ' UNION ALL '.join(
        f'SELECT :name_{i} AS name,COUNT(*) AS count FROM public.{quote(name)}'
        for i,name in enumerate(tables))
    return {row['name']:row['count'] for row in db.execute(text(statement),
            {f'name_{i}':name for i,name in enumerate(tables)}).mappings()} if statement else {}


def validate_permissions(db,after):
    if not after['relations']:
        raise ValueError('No owned catalog relations were found')
    for relation in after['relations']:
        if relation['kind'] in ('r','p') and not relation['rls']:
            raise ValueError('A catalog table still lacks row-level security')
        if any(any(privileges.values()) for privileges in relation['web_privileges'].values()):
            raise ValueError('A browser role still has direct catalog privileges')
    remaining = db.execute(text('''
        SELECT COUNT(*) FROM pg_default_acl d
        LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) a
        LEFT JOIN pg_roles r ON r.oid=a.grantee
        WHERE d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname=current_user)
          AND (d.defaclnamespace=0 OR n.nspname='public') AND d.defaclobjtype IN ('r','S')
          AND (r.rolname IN ('anon','authenticated') OR a.grantee=0)''')).scalar_one()
    if remaining:
        raise ValueError('Future tables or sequences still grant browser access')
    # Exercise actual future-table defaults, then remove the probe by rollback.
    db.execute(text('SAVEPOINT permissions_probe'))
    db.execute(text('CREATE TABLE public.crease_security_default_probe_20261230(id integer)'))
    grants = db.execute(text('''SELECT has_table_privilege(rolname,
        'public.crease_security_default_probe_20261230','SELECT') OR has_table_privilege(rolname,
        'public.crease_security_default_probe_20261230','INSERT') FROM pg_roles
        WHERE rolname IN ('anon','authenticated')''')).scalars().all()
    if any(grants):
        raise ValueError('A newly created table has unsafe default privileges')
    db.execute(text('ROLLBACK TO SAVEPOINT permissions_probe'))
    db.execute(text('RELEASE SAVEPOINT permissions_probe'))


def run(*,apply=False,rehearse=False):
    now = datetime.now(timezone.utc)
    report = {'checked_at':now.isoformat(),'applied':False,'rehearsal':rehearse}
    with engine.connect() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
        db.execute(text("SET LOCAL statement_timeout='30s'"))
        db.execute(text("SET LOCAL lock_timeout='5s'"))
        if not (apply or rehearse):
            db.execute(text('SET TRANSACTION READ ONLY'))
        before = snapshot(db)
        report['unprotected_tables'] = [r['name'] for r in before['relations'] if r['kind'] in ('r','p') and not r['rls']]
        report['owned_relations'] = len(before['relations'])
        if apply or rehearse:
            if not db.execute(text('SELECT pg_try_advisory_xact_lock(365339301235)')).scalar_one():
                raise ValueError('A catalog writer is active; retry later')
            counts = row_counts(db,before['relations'])
            backup = ROOT/'data/processed'/f'catalog-permissions-backup-{now:%Y%m%dT%H%M%S}.json'
            backup.parent.mkdir(parents=True,exist_ok=True)
            backup.write_text(json.dumps({'before':before,'row_counts':counts},indent=2,default=str)+'\n',encoding='utf-8')
            report['backup'] = {'path':str(backup),'sha256':sha256(backup.read_bytes()).hexdigest()}
            # PL/pgSQL format strings contain literal %I/%s, not driver binds.
            with db.connection.driver_connection.cursor() as cursor:
                cursor.execute(MIGRATION.read_text(encoding='utf-8'))
            after = snapshot(db)
            validate_permissions(db,after)
            if row_counts(db,after['relations'])!=counts:
                raise ValueError('Catalog row counts changed during the permission migration')
            report.update(protected_relations=len(after['relations']),unchanged_row_counts=counts,
                          anonymous_privileges_removed=True,future_defaults_verified=True)
            if apply:
                db.commit()
                report['applied'] = True
            else:
                db.rollback()
        else:
            db.rollback()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--apply',action='store_true')
    mode.add_argument('--rehearse',action='store_true')
    parser.add_argument('--report',type=Path,default=ROOT/'data/processed/security-database-audit-20261230.json')
    args=parser.parse_args()
    try:
        report=run(apply=args.apply,rehearse=args.rehearse)
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(report,indent=2,default=str)+'\n',encoding='utf-8')
        print(json.dumps(report,default=str))
    except Exception as exc:
        print(json.dumps({'error_type':type(exc).__name__,
                          'message':str(exc) if isinstance(exc,ValueError) else 'Permission operation failed; transaction rolled back'}))
        raise SystemExit(1)
