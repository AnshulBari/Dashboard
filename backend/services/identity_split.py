"""Operator-only, source-proven separation of a held composite player identity.

The caller owns its transaction, advisory lock and durable backup. Public reads
must never call this module's preview/apply functions or open source archives.
Opaque historical aggregates remain on the held anchor; only original match
identities move, and all original compact figures are checked for preservation.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import NAMESPACE_URL, UUID, uuid5
from zipfile import ZipFile

from sqlalchemy import bindparam, inspect, text

from backend.services.player_names import clean_player_name, name_alias_rows, save_name_aliases
from data_pipeline.pipeline.scorecards import compute_scorecard_from_json


class IdentitySplitError(ValueError):
    """A reviewed plan no longer proves a safe, complete ownership change."""


_PRIVATE = {"scorecard_lineups", "scorecard_player_ids", "scorecard_career_baselines", "scorecard_imports",
            "scorecard_import_reviews", "scorecard_job_state", "scorecard_job_runs"}
_MOVABLE = {
    ("matches", "player_of_match_id"),
    ("match_batting_summary", "player_id"),
    ("match_batting_summary", "bowler_id"),
    ("match_batting_summary", "fielder_id"),
    ("match_bowling_summary", "player_id"),
    ("scorecard_lineups", "player_id"),
}
_RETAINED = {
    ("player_batting_stats", "player_id"), ("player_bowling_stats", "player_id"),
    ("player_form", "player_id"), ("player_impact", "player_id"),
    ("player_recent_stats", "player_id"), ("season_player_stats", "player_id"),
    ("batter_bowler_matchups", "batter_id"), ("batter_bowler_matchups", "bowler_id"),
    ("batter_type_matchups", "batter_id"), ("rankings", "player_id"),
    ("player_team_affiliations", "player_id"), ("player_identity_reviews", "player_id"),
    ("player_identity_links", "alias_player_id"), ("player_identity_links", "canonical_player_id"),
    ("scorecard_career_baselines", "player_id"),
}
_BOUND = {("scorecard_player_ids", "player_id"), ("player_name_mappings", "player_id")}
_SOURCE_OWNED = {("player_career_records", "player_id"), ("player_profile_records", "player_id"),
                 ("career_sync_players", "player_id")}
_PROVENANCE = {("player_identity_splits", "anchor_player_id"),
               ("player_identity_splits", "canonical_player_id")}
_KEYS = {"scorecard_lineups": ("match_id", "player_id"),
         "scorecard_player_ids": ("source_id",),
         "player_identity_reviews": ("player_id",),
         "player_identity_links": ("alias_player_id",),
         "player_identity_splits": ("anchor_player_id", "registry_id"),
         "scorecard_career_baselines": ("stat_table", "player_id", "format"),
         "player_career_records": ("player_id", "format"),
         "player_profile_records": ("player_id",), "career_sync_players": ("player_id",),
         "player_recent_stats": ("player_id", "format"),
         "season_player_stats": ("season_id", "player_id")}
_FORMAT = {"ODI": "ODI", "Test": "Test", "T20I": "T20I", "T20": "T20"}


def canonical_player_uuid(registry_id: str) -> str:
    if not isinstance(registry_id, str) or not re.fullmatch(r"[0-9a-f]{8}", registry_id):
        raise IdentitySplitError("Expected an original eight-character registry identifier")
    return str(uuid5(NAMESPACE_URL, "https://crease.app/players/cricsheet/" + registry_id))


def _uuid(value) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise IdentitySplitError("Expected a player or match UUID") from exc


def _digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def _rows(db, statement, params=None):
    return [dict(row) for row in db.execute(text(statement), params or {}).mappings()]


def _bind(db):
    return db.get_bind() if hasattr(db, "get_bind") else db.engine


def _table(db, name):
    if not re.fullmatch(r"[a-z_]+", name):
        raise IdentitySplitError("Unexpected SQL identifier")
    if _bind(db).dialect.name != "postgresql":
        return name
    return ("crease_ingest." if name in _PRIVATE else "public.") + name


def _has_table(db, name):
    inspector = inspect(db.connection())
    schema = ("crease_ingest" if name in _PRIVATE else "public") if _bind(db).dialect.name == "postgresql" else None
    return inspector.has_table(name, schema=schema)


def _normal_plan(plan):
    anchor = _uuid(plan.get("anchor_id"))
    reference = plan.get("reference")
    if not isinstance(reference, str) or not reference.strip():
        raise IdentitySplitError("A reviewed reference is required")
    people = []
    for raw in plan.get("people", []):
        registry = raw.get("registry_id")
        expected_id = canonical_player_uuid(registry)
        player_id = _uuid(raw.get("player_id", raw.get("new_player_id", expected_id)))
        existing_owner = raw.get('existing_owner')
        if existing_owner is not None and (not isinstance(existing_owner,dict)
            or any(not re.fullmatch(r'[0-9a-f]{64}',str(existing_owner.get(key,'')))
                   for key in ('player_sha256','references_sha256'))
            or not str(existing_owner.get('reason','')).strip()):
            raise IdentitySplitError('An existing owner requires an exact independent identity review')
        if (player_id != expected_id and not existing_owner) or player_id == anchor:
            raise IdentitySplitError("A split owner must use the stable registry UUID")
        name = clean_player_name(raw.get("name"))
        country = raw.get("country")
        if not name or not isinstance(country, str) or not country.strip():
            raise IdentitySplitError("Published owner name and country are required")
        people.append({**raw, "registry_id": registry, "player_id": player_id, "name": name,
                       "country": country.strip(), "team_id": _uuid(raw["team_id"]) if raw.get("team_id") else None})
    if (len(people) < 2 or len({p["registry_id"] for p in people}) != len(people)
        or len({p['player_id'] for p in people}) != len(people)):
        raise IdentitySplitError("A composite split requires distinct verified people")
    matches = []
    for raw in plan.get("matches", []):
        mid, external = _uuid(raw.get("match_id")), str(raw.get("external_id", ""))
        if not re.fullmatch(r"[0-9]+", external) or raw.get("registry_id") not in {p["registry_id"] for p in people}:
            raise IdentitySplitError("Every planned fixture needs an external ID and reviewed registry owner")
        if not re.fullmatch(r"[0-9a-f]{64}", str(raw.get("source_sha256", ""))):
            raise IdentitySplitError("Every source member needs a SHA-256 preimage")
        matches.append({**raw, "match_id": mid, "external_id": external})
    if not matches or len({m["match_id"] for m in matches}) != len(matches) or len({m["external_id"] for m in matches}) != len(matches):
        raise IdentitySplitError("Expected distinct original fixtures")
    quarantine = plan.get('quarantined_source_records', [])
    if not isinstance(quarantine,list) or any(not isinstance(row,dict)
        or row.get('table_name') not in {'player_career_records','career_sync_players'}
        or row.get('registry_id') not in {p['registry_id'] for p in people}
        or not re.fullmatch(r'[0-9a-f]{64}',str(row.get('row_sha256','')))
        or not str(row.get('reason','')).strip() for row in quarantine):
        raise IdentitySplitError('Quarantined provider records require an exact reviewed row and owner')
    if len({(row['table_name'],row['row_sha256']) for row in quarantine}) != len(quarantine):
        raise IdentitySplitError('Quarantined provider records must be distinct')
    return {**plan, "anchor_id": anchor, "reference": reference.strip(),
            "people": sorted(people, key=lambda p: p["registry_id"]),
            "matches": sorted(matches, key=lambda m: m["external_id"])}


def _source(match):
    path = Path(match.get("source_path", ""))
    member = match.get("source_member")
    if member:
        if Path(member).stem != match["external_id"] or Path(member).suffix.lower() != ".json":
            raise IdentitySplitError("Source member does not identify the planned fixture")
        with ZipFile(path) as archive:
            if archive.getinfo(member).file_size > 4 * 1024 * 1024:
                raise IdentitySplitError("Oversized source member")
            raw = archive.read(member)
    else:
        if path.stem != match["external_id"] or path.suffix.lower() != ".json" or path.stat().st_size > 4 * 1024 * 1024:
            raise IdentitySplitError("Expected a bounded numbered source JSON")
        raw = path.read_bytes()
    if sha256(raw).hexdigest() != match["source_sha256"]:
        raise IdentitySplitError("Source member changed after review")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("info"), dict):
        raise IdentitySplitError("Invalid source fixture metadata")
    return data


def _inventory(db):
    if _bind(db).dialect.name == "postgresql":
        return _rows(db, """SELECT ns.nspname AS schema_name,t.relname AS table_name,a.attname AS column_name
            FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
            JOIN pg_namespace ns ON ns.oid=t.relnamespace
            JOIN unnest(c.conkey) WITH ORDINALITY key(attnum,pos) ON true
            JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=key.attnum
            WHERE c.contype='f' AND c.confrelid='public.players'::regclass
            ORDER BY ns.nspname,t.relname,a.attname""")
    inspector = inspect(db.connection())
    result = []
    for table in inspector.get_table_names():
        for fk in inspector.get_foreign_keys(table):
            if fk.get("referred_table") == "players":
                result.extend({"schema_name": None, "table_name": table, "column_name": column}
                              for column in fk["constrained_columns"])
    # Older local import tables were deliberately created without FK clauses.
    for table, column in _MOVABLE | _RETAINED | _BOUND | _SOURCE_OWNED | _PROVENANCE:
        if inspector.has_table(table) and column in {c["name"] for c in inspector.get_columns(table)}:
            item = {"schema_name": None, "table_name": table, "column_name": column}
            if item not in result:
                result.append(item)
    return sorted(result, key=lambda row: (row["table_name"], row["column_name"]))


def _qualify(ref):
    table, column, schema = ref["table_name"], ref["column_name"], ref["schema_name"]
    if not all(re.fullmatch(r"[a-z_]+", value) for value in (table, column)) or (schema and schema not in {"public", "crease_ingest"}):
        raise IdentitySplitError("Unreviewed schema or SQL identifier references players")
    return f"{schema}.{table}" if schema else table


def _reference_rows(db, inventory, identifiers):
    result = []
    statement_ids = {"identifiers": sorted(identifiers)}
    for ref in inventory:
        table = _qualify(ref)
        statement = text(f"SELECT * FROM {table} WHERE {ref['column_name']} IN :identifiers").bindparams(bindparam("identifiers", expanding=True))
        rows = [dict(row) for row in db.execute(statement, statement_ids).mappings()]
        result.append({**ref, "rows": sorted(rows, key=lambda row: json.dumps(row, sort_keys=True, default=str))})
    return result


def _compact_rows(db, matches):
    ids = [m["match_id"] for m in matches]
    result = {}
    for table in ("matches", "innings", "match_batting_summary", "match_bowling_summary"):
        column = "id" if table == "matches" else "match_id"
        statement = text(f"SELECT * FROM {_table(db, table)} WHERE {column} IN :ids").bindparams(bindparam("ids", expanding=True))
        result[table] = sorted([dict(row) for row in db.execute(statement, {"ids": ids}).mappings()], key=lambda row: str(row["id"]))
    return result


def _figure_signature(compact):
    # PostgreSQL updates a fixture's audit timestamp when its award owner moves.
    # Its score, result, teams, date and every compact figure must stay identical.
    excluded = {"player_id", "bowler_id", "fielder_id", "player_of_match_id", "updated_at"}
    return _digest({table: [{k: v for k, v in row.items() if k not in excluded} for row in rows]
                    for table, rows in compact.items()})


def _ledger(db, anchor):
    return _rows(db, f"SELECT * FROM {_table(db, 'player_identity_splits')} WHERE anchor_player_id=:anchor", {"anchor": anchor}) if _has_table(db, "player_identity_splits") else []


def _decoded(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def _prepare(db, raw_plan):
    plan = _normal_plan(raw_plan)
    anchor = plan["anchor_id"]
    anchor_rows = _rows(db, "SELECT * FROM players WHERE id=:id", {"id": anchor})
    reviews = _rows(db, "SELECT * FROM player_identity_reviews WHERE player_id=:id", {"id": anchor})
    if len(anchor_rows) != 1 or len(reviews) != 1:
        raise IdentitySplitError("The original composite must exist and remain held for review")
    plan_hash = _digest(plan)
    ledger = _ledger(db, anchor)
    if ledger:
        expected = {(p["registry_id"], p["player_id"]) for p in plan["people"]}
        actual = {(r["registry_id"], str(r["canonical_player_id"])) for r in ledger}
        if actual != expected or any(_decoded(row["evidence"]).get("plan_hash") != plan_hash for row in ledger):
            raise IdentitySplitError("A different split has already been recorded for this anchor")
    people = {p["registry_id"]: p for p in plan["people"]}
    compact = _compact_rows(db, plan["matches"])
    by_match = {str(row["id"]): row for row in compact["matches"]}
    source_context = {}
    for match in plan["matches"]:
        current = by_match.get(match["match_id"])
        if not current or current["external_id"] != match["external_id"]:
            raise IdentitySplitError("Fixture identity differs from the reviewed plan")
        data = _source(match)
        info = data["info"]
        registry = info.get("registry", {}).get("people", {})
        names = {name for name, identifier in registry.items() if identifier == match["registry_id"]}
        if not names:
            raise IdentitySplitError("Original fixture registry does not prove its owner")
        rosters = info.get("players", {})
        roster = [(team, name) for team, members in rosters.items() for name in members if name in names]
        if len(roster) != 1:
            raise IdentitySplitError("Expected one source-proven roster appearance")
        active_names = {name for members in rosters.values() for name in members}
        if any(identifier in people and identifier != match["registry_id"] and name in active_names for name, identifier in registry.items()):
            raise IdentitySplitError("Both split identities occur in one fixture; a match-wide move is unsafe")
        team_names = _rows(db, "SELECT id,canonical_name FROM teams WHERE id=:a OR id=:b",
                           {"a": current["team_a_id"], "b": current["team_b_id"]})
        teams = {row["canonical_name"]: str(row["id"]) for row in team_names}
        dates = info.get("dates", [])
        fmt = "T20I" if info.get("team_type") == "international" and info.get("match_type") == "T20" else info.get("match_type")
        if set(info.get("teams", [])) != set(teams) or not dates or str(current["match_date"])[:10] != dates[0] or current["format"] != fmt:
            raise IdentitySplitError("Source fixture date, format or teams differs from the catalog")
        bat, bowl = compute_scorecard_from_json(data)
        counts = {"match_batting_summary.player_id": sum(name in names for _, name in bat),
                  "match_batting_summary.bowler_id": sum(row["dismissal_bowler"] in names for row in bat.values()),
                  "match_batting_summary.fielder_id": sum(row["fielder"] in names for row in bat.values()),
                  "match_bowling_summary.player_id": sum(name in names for _, name in bowl),
                  "matches.player_of_match_id": int(bool(set(info.get("player_of_match", [])[:1]) & names))}
        source_context[match["match_id"]] = {"match": match, "player": people[match["registry_id"]],
            "team_id": teams[roster[0][0]], "source_counts": counts, "format": current["format"],
            "season_id": str(current["season_id"]) if current.get("season_id") else None,
            "competition_id": str(current["competition_id"]) if current.get("competition_id") else None,
            "match_date": str(current["match_date"])[:10], "names": names,
            "batting": bat, "bowling": bowl,
            "innings_numbers": {str(i["id"]): i["innings_number"]-1 for i in compact["innings"] if str(i["match_id"])==match["match_id"]}}
    existing_people = {}
    for person in people.values():
        if person["team_id"] and not _rows(db, "SELECT id FROM teams WHERE id=:id", {"id": person["team_id"]}):
            raise IdentitySplitError("Published primary team does not exist")
        existing = _rows(db, "SELECT * FROM players WHERE id=:id", {"id": person["player_id"]})
        if existing and not ledger and not person.get('existing_owner'):
            raise IdentitySplitError("Stable owner UUID already exists without this split provenance")
        if person.get('existing_owner'):
            if not existing:
                raise IdentitySplitError('The independently reviewed existing owner is absent')
            existing_people[person['player_id']] = existing[0]
    inventory = _inventory(db)
    references = _reference_rows(db, inventory, {anchor, *(p["player_id"] for p in people.values())})
    for person in people.values():
        if not person.get('existing_owner') or ledger:
            continue
        existing = existing_people[person['player_id']]
        owned = [{**ref,'rows':[row for row in ref['rows'] if str(row[ref['column_name']])==person['player_id']]}
                 for ref in references]
        proof = person['existing_owner']
        if _digest(existing)!=proof['player_sha256'] or _digest(owned)!=proof['references_sha256']:
            raise IdentitySplitError('The existing owner changed after its independent review')
        if (not person.get('date_of_birth') or str(existing.get('date_of_birth'))[:10]!=person['date_of_birth']
            or not person.get('provider_ids',{}).get('ICC')
            or str(existing.get('icc_id'))!=str(person['provider_ids']['ICC'])):
            raise IdentitySplitError('The existing owner birth date or published identity differs')
    moves, retained = [], []
    quarantined = set()
    actual_counts = Counter()
    for ref in references:
        key = (ref["table_name"], ref["column_name"])
        anchored = [r for r in ref["rows"] if str(r[ref["column_name"]]) == anchor]
        owned = [r for r in ref['rows'] if str(r[ref['column_name']]) in existing_people]
        if owned and not ledger:
            if key not in _MOVABLE | _RETAINED | _BOUND | _SOURCE_OWNED | _PROVENANCE:
                raise IdentitySplitError(f'Unhandled existing-owner reference: {key[0]}.{key[1]}')
            if key[0] in {'player_identity_links','player_identity_reviews','player_identity_splits','scorecard_career_baselines'}:
                raise IdentitySplitError('An existing owner has unreviewed identity links, holds or ingestion baselines')
            for row in owned:
                owner = next(p for p in people.values() if p['player_id']==str(row[ref['column_name']]))
                if key in _MOVABLE:
                    mid = str(row['id'] if key[0]=='matches' else row['match_id'])
                    context = source_context.get(mid)
                    if not context or context['player']['player_id']!=owner['player_id']:
                        raise IdentitySplitError('An existing-owner fixture lacks exact registry ownership')
                    _validate_source_reference(db,key,row,context)
                    if key[0]=='scorecard_lineups' and str(row['team_id'])!=context['team_id']:
                        raise IdentitySplitError('Existing-owner lineup team differs from its source roster')
                    actual_counts[(mid,f'{key[0]}.{key[1]}')] += 1
                elif key[0] in {'player_career_records','career_sync_players'}:
                    provider = (row.get('source') if key[0]=='player_career_records' else
                                _decoded(row.get('identity_evidence')).get('source_provider','Cricbuzz'))
                    if not provider or str(row.get('source_player_id'))!=str(owner.get('provider_ids',{}).get(provider,'')):
                        raise IdentitySplitError('Existing-owner provider records refer to an unreviewed person')
                    if key[0]=='player_career_records' and row.get('source_country')!=owner['country']:
                        raise IdentitySplitError('Existing-owner source country differs from its reviewed identity')
                elif key in _BOUND:
                    registry = row.get('source_id') if key[0]=='scorecard_player_ids' or row.get('source')=='cricsheet' else None
                    if registry is not None and registry!=owner['registry_id']:
                        raise IdentitySplitError('Existing-owner registry binding differs from the reviewed person')
        if anchored and key not in _MOVABLE | _RETAINED | _BOUND | _SOURCE_OWNED | _PROVENANCE:
            raise IdentitySplitError(f"Unhandled affected reference: {ref['table_name']}.{ref['column_name']}")
        if anchored and key in _SOURCE_OWNED:
            for row in anchored:
                row_hash = _digest(row)
                entries = [item for item in plan.get('quarantined_source_records',[])
                           if item['table_name']==key[0] and item['row_sha256']==row_hash]
                if len(entries)!=1:
                    raise IdentitySplitError("A held source-owned career/profile/queue needs an independent provider ownership plan")
                entry = entries[0]
                source = (row.get('source') if key[0]=='player_career_records' else
                          _decoded(row.get('identity_evidence')).get('source_provider','Cricbuzz'))
                owner = people[entry['registry_id']]
                provider_id = str(row.get('source_player_id',''))
                if (source != entry.get('source') or provider_id != str(entry.get('source_player_id',''))
                    or provider_id != str(owner.get('provider_ids',{}).get(source,''))):
                    raise IdentitySplitError('Quarantined source identity differs from the independently verified owner')
                quarantined.add((key[0],row_hash))
            retained.append({'table':key[0],'column':key[1],'count':len(anchored),'policy':'held_source_quarantine'})
        if anchored and key[0]=='player_identity_links':
            raise IdentitySplitError('A composite with global aliases needs a separate alias-ownership review')
        if key in _MOVABLE:
            for row in anchored:
                mid = str(row["id"] if ref["table_name"] == "matches" else row["match_id"])
                context = source_context.get(mid)
                if not context:
                    raise IdentitySplitError("An original match-bound reference is absent from the reviewed source plan")
                if ref["table_name"] == "scorecard_lineups" and str(row["team_id"]) != context["team_id"]:
                    raise IdentitySplitError("Catalog lineup team differs from its source roster")
                _validate_source_reference(db, key, row, context)
                moves.append({"table": ref["table_name"], "column": ref["column_name"],
                              "match_id": mid, "target_id": context["player"]["player_id"], "row": row})
                actual_counts[(mid, f"{key[0]}.{key[1]}")] += 1
        elif anchored and key in _RETAINED:
            retained.append({"table": key[0], "column": key[1], "count": len(anchored)})
        elif key in _BOUND:
            for row in anchored:
                registry = row.get("source_id") if ref["table_name"] == "scorecard_player_ids" or row.get("source") == "cricsheet" else None
                if registry in people:
                    moves.append({"table": ref["table_name"], "column": ref["column_name"],
                                  "target_id": people[registry]["player_id"], "row": row})
                elif ref["table_name"] == "scorecard_player_ids" or registry is not None:
                    raise IdentitySplitError("An anchored registry binding is absent from the reviewed people")
        # New owners must not already have mixed data before the first apply.
        if not ledger and any(str(r[ref["column_name"]]) not in {anchor,*existing_people} for r in ref["rows"]):
            raise IdentitySplitError("A target UUID already owns records before this split")
    for (mid, key), count in actual_counts.items():
        if key != "scorecard_lineups.player_id" and count > source_context[mid]["source_counts"][key]:
            raise IdentitySplitError("Catalog ownership references exceed original source participation")
    if len(quarantined) != len(plan.get('quarantined_source_records',[])):
        raise IdentitySplitError('A reviewed provider quarantine row is absent or changed')
    state = {"anchor": anchor_rows, "review": reviews, "references": references, "compact": compact,
             **({'existing_people':existing_people} if existing_people else {})}
    return {"plan": plan, "plan_hash": plan_hash, "state_hash": _digest(state),
            "figure_hash": _figure_signature(compact), "ledger": ledger,
            "contexts": source_context, "moves": moves, "retained": retained}


def _report(prepared):
    counts = Counter(f"{m['table']}.{m['column']}" for m in prepared["moves"])
    return {"status": "already_applied" if prepared["ledger"] else "ready",
            "anchor_id": prepared["plan"]["anchor_id"], "plan_hash": prepared["plan_hash"],
            "state_hash": prepared["state_hash"], "figure_hash": prepared["figure_hash"],
            "owners": [{k: p[k] for k in ("registry_id", "player_id", "name", "country")} for p in prepared["plan"]["people"]],
            "moves": dict(sorted(counts.items())), "retained_anchor_references": prepared["retained"],
            "source_proven_matches": len(prepared["contexts"])}


def preview_identity_split(db, plan):
    """Validate a reviewed source plan without writes, returning its preimage."""
    return _report(_prepare(db, plan))


def identity_split_backup(db, plan):
    """Return the affected preimage for a caller-owned durable operator backup."""
    prepared = _prepare(db, plan)
    ids = [prepared['plan']['anchor_id'],*(person['player_id'] for person in prepared['plan']['people'])]
    statement = text('SELECT * FROM players WHERE id IN :ids').bindparams(bindparam('ids',expanding=True))
    return {'created_at':datetime.now(timezone.utc).isoformat(),'plan':prepared['plan'],
            'state_hash':prepared['state_hash'],'figure_hash':prepared['figure_hash'],
            'players':[dict(row) for row in db.execute(statement,{'ids':ids}).mappings()],
            'references':_reference_rows(db,_inventory(db),set(ids)),
            'original_scorecards':_compact_rows(db,prepared['plan']['matches'])}


def _validate_source_reference(db, key, row, context):
    """A matching roster is not proof that an arbitrary scorecard row is theirs."""
    names = context['names']
    if key == ('matches','player_of_match_id'):
        if not context['source_counts']['matches.player_of_match_id']:
            raise IdentitySplitError('Award owner differs from original source')
        return
    if key == ('scorecard_lineups','player_id'):
        return
    number = context['innings_numbers'].get(str(row.get('innings_id')))
    if number is None:
        raise IdentitySplitError('A player reference has no matching source innings')
    if key == ('match_bowling_summary','player_id'):
        mapping = {'balls_bowled':'balls','runs_conceded':'runs','wickets':'wickets','maidens':'maidens'}
        candidates = [item for (inn,name),item in context['bowling'].items() if inn==number and name in names]
    else:
        mapping = {'runs':'runs','balls':'balls','fours':'fours','sixes':'sixes','is_not_out':'is_not_out'}
        candidates = [(name,item) for (inn,name),item in context['batting'].items() if inn==number]
        if key[1] == 'player_id':
            candidates = [item for name,item in candidates if name in names]
        else:
            # Exact retained source names are useful even when published display
            # names differ. A score-only fallback must agree for every candidate.
            owner = _rows(db,'SELECT canonical_name,full_name FROM players WHERE id=:id',{'id':row['player_id']})
            aliases = {value for item in owner for value in item.values() if value}
            named = [(name,item) for name,item in candidates if name in aliases]
            if named:
                candidates = named
            candidates = [item for _,item in candidates if all(item[source]==row[target] for target,source in mapping.items())]
            field = 'dismissal_bowler' if key[1]=='bowler_id' else 'fielder'
            if not candidates or any(item.get(field) not in names for item in candidates):
                raise IdentitySplitError('Dismissal identity is not proven by the original source')
            return
    if len(candidates)!=1 or any(candidates[0][source]!=row[target] for target,source in mapping.items()):
        raise IdentitySplitError('Player figures differ from the original registry-owned scorecard')


def _affiliations(db, contexts):
    """Record only the team/format appearances explicitly proved by source rosters."""
    from uuid import uuid4
    groups = {}
    latest = {}
    for context in contexts.values():
        pid,fmt = context['player']['player_id'],context['format']
        key = (pid,context['team_id'],fmt,context['competition_id'])
        first,last = groups.get(key,(context['match_date'],context['match_date']))
        groups[key] = (min(first,context['match_date']),max(last,context['match_date']))
        latest[(pid,fmt)] = max(latest.get((pid,fmt),''),context['match_date'])
    for (pid,team,fmt,competition),(first,last) in groups.items():
        params = {'pid':pid,'team':team,'format':fmt,'competition':competition}
        existing = _rows(db,"""SELECT id FROM player_team_affiliations
            WHERE player_id=:pid AND team_id=:team AND format=:format
            AND (competition_id=:competition OR (competition_id IS NULL AND :competition IS NULL))""",params)
        if not existing:
            db.execute(text("""INSERT INTO player_team_affiliations
                (id,player_id,team_id,format,competition_id,start_date,end_date,is_current)
                VALUES (:id,:pid,:team,:format,:competition,:first,:last,:current)"""),
                {**params,'id':str(uuid4()),'first':first,'last':last,'current':last==latest[(pid,fmt)]})


def _where(db, table, row):
    keys = _KEYS.get(table, ("id",))
    if not all(key in row for key in keys):
        raise IdentitySplitError("A reference lacks a stable row key")
    return " AND ".join(f"{key}=:old_{key}" for key in keys), {f"old_{key}": row[key] for key in keys}


def _unmanaged_baselines(db, player_id, fmt):
    private = _table(db, "scorecard_imports")
    classified = (" AND NOT EXISTS (SELECT 1 FROM match_classification_reviews r WHERE r.match_id=m.id)"
                  if _has_table(db, "match_classification_reviews") else "")
    eligible = f"""JOIN matches m ON m.id=s.match_id LEFT JOIN {private} src ON src.external_id=m.external_id
        WHERE s.player_id=:pid AND m.format=:fmt AND src.external_id IS NULL
        AND COALESCE(m.is_live,false)=false AND m.match_date<=CURRENT_DATE
        AND m.result_type IN ('win','tie','draw','no_result','abandoned'){classified}"""
    params = {"pid": player_id, "fmt": fmt}
    bat = _rows(db, f"SELECT s.* FROM match_batting_summary s JOIN innings i ON i.id=s.innings_id {eligible} AND (m.format='Test' OR i.innings_number<=2)", params)
    bowl = _rows(db, f"SELECT s.* FROM match_bowling_summary s JOIN innings i ON i.id=s.innings_id {eligible} AND (m.format='Test' OR i.innings_number<=2)", params)
    appearances = {str(row["match_id"]) for row in bat}
    appearances.update(str(row["match_id"]) for row in _rows(db,
        f"SELECT s.match_id FROM {_table(db,'scorecard_lineups')} s {eligible} AND m.total_deliveries>0", params))
    def total(rows, field):
        values = [r[field] for r in rows]
        if any(value is None or value < 0 for value in values):
            raise IdentitySplitError("Source-proven compact totals have unknown or invalid inputs")
        return sum(values)
    batting = {"matches": len(appearances), "innings": len(bat), "runs": total(bat,"runs"),
        "balls_faced": total(bat,"balls"), "fours": total(bat,"fours"), "sixes": total(bat,"sixes"),
        "not_outs": sum(bool(r["is_not_out"]) for r in bat), "fifties": sum(50<=r["runs"]<100 for r in bat),
        "hundreds": sum(r["runs"]>=100 for r in bat), "highest_score": max((r["runs"] for r in bat),default=None)}
    figures = [(r["wickets"],r["runs_conceded"]) for r in bowl]
    best = min(figures,key=lambda v:(-v[0],v[1]),default=None)
    bowling = {"matches": len({r["match_id"] for r in bowl}), "innings": len(bowl),
        "balls_bowled": total(bowl,"balls_bowled"), "runs_conceded": total(bowl,"runs_conceded"),
        "wickets": total(bowl,"wickets"), "maidens": total(bowl,"maidens"),
        "four_wickets": sum(r["wickets"]==4 for r in bowl), "five_wickets": sum(r["wickets"]>=5 for r in bowl),
        "best_bowling": f"{best[0]}/{best[1]}" if best else None}
    return {"player_batting_stats": batting, "player_bowling_stats": bowling}


class _PostgresRefreshStatements:
    """Existing compact import helpers on the caller's existing transaction."""
    def __init__(self, cursor):
        from data_pipeline.ingestion.scheduled_scorecards import PostgresStatements
        self._adapter = PostgresStatements(cursor)

    def _sql(self, sql):
        for table in _PRIVATE:
            sql = re.sub(r"(?<![.\w])" + table + r"\b", "crease_ingest." + table, sql)
        return sql

    def execute(self, sql, params=None):
        return self._adapter.execute(self._sql(sql), params)

    def executemany(self, sql, params):
        return self._adapter.executemany(self._sql(sql), params)


def apply_identity_split(db, plan, *, expected_state_hash):
    """Apply after preview/backup under the caller's transaction; never commit."""
    prepared = _prepare(db, plan)
    if prepared["ledger"]:
        if prepared["moves"]:
            raise IdentitySplitError("Recorded split still has original registry/match references")
        return _report(prepared)
    if not expected_state_hash or expected_state_hash != prepared["state_hash"]:
        raise IdentitySplitError("Split preimage changed; rerun the read-only preview")
    if not _has_table(db, "player_identity_splits"):
        raise IdentitySplitError("Apply the additive split-provenance migration first")
    anchor = prepared["plan"]["anchor_id"]
    now = datetime.now(timezone.utc).isoformat()
    for person in prepared["plan"]["people"]:
        if person.get('existing_owner'):
            db.execute(text('''UPDATE players SET country=:country,team_id=:team,cricsheet_id=:registry,
                is_active=true,updated_at=:now WHERE id=:id'''),
                {'id':person['player_id'],'country':person['country'],'team':person['team_id'],
                 'registry':person['registry_id'],'now':now})
            continue
        db.execute(text("""INSERT INTO players
            (id,canonical_name,full_name,country,team_id,cricsheet_id,is_active,created_at,updated_at)
            VALUES (:id,:name,:name,:country,:team,:registry,true,:now,:now)"""),
            {"id":person["player_id"],"name":person["name"],"country":person["country"],
             "team":person["team_id"],"registry":person["registry_id"],"now":now})
    for move in prepared["moves"]:
        where, params = _where(db, move["table"], move["row"])
        result = db.execute(text(f"UPDATE {_table(db,move['table'])} SET {move['column']}=:target WHERE {where} AND {move['column']}=:anchor"),
            {**params,"target":move["target_id"],"anchor":anchor})
        if result.rowcount != 1:
            raise IdentitySplitError("An original reference changed during the split")
    for person in prepared["plan"]["people"]:
        binding = _rows(db,f"SELECT player_id FROM {_table(db,'scorecard_player_ids')} WHERE source_id=:source",{"source":person["registry_id"]})
        if binding and str(binding[0]["player_id"]) != person["player_id"]:
            raise IdentitySplitError("A registry ID belongs to an unreviewed person")
        if not binding:
            db.execute(text(f"INSERT INTO {_table(db,'scorecard_player_ids')}(source_id,player_id) VALUES (:source,:pid)"),
                {"source":person["registry_id"],"pid":person["player_id"]})
        save_name_aliases(db,name_alias_rows(person["player_id"],[person["name"],*person.get("aliases",[])],source_id=person["registry_id"]))
    inserted_lineups = 0
    for context in prepared["contexts"].values():
        pid, mid = context["player"]["player_id"],context["match"]["match_id"]
        rows = _rows(db,f"SELECT team_id FROM {_table(db,'scorecard_lineups')} WHERE match_id=:mid AND player_id=:pid",{"mid":mid,"pid":pid})
        if rows and str(rows[0]["team_id"]) != context["team_id"]:
            raise IdentitySplitError("A canonical lineup has conflicting teams")
        if not rows:
            db.execute(text(f"INSERT INTO {_table(db,'scorecard_lineups')}(match_id,player_id,team_id) VALUES (:mid,:pid,:team)"),
                {"mid":mid,"pid":pid,"team":context["team_id"]})
            inserted_lineups += 1
    _affiliations(db,prepared['contexts'])
    formats = defaultdict(set)
    for context in prepared["contexts"].values():
        formats[context["format"]].add(context["player"]["player_id"])
    baselines = []
    for fmt, owners in formats.items():
        for pid in sorted(owners):
            for table, totals in _unmanaged_baselines(db,pid,fmt).items():
                existing = _rows(db,f"SELECT totals FROM {_table(db,'scorecard_career_baselines')} WHERE stat_table=:table AND player_id=:pid AND format=:fmt",{"table":table,"pid":pid,"fmt":fmt})
                if existing:
                    raise IdentitySplitError("A new canonical owner already has an ingestion baseline")
                db.execute(text(f"INSERT INTO {_table(db,'scorecard_career_baselines')}(stat_table,player_id,format,totals) VALUES (:table,:pid,:fmt,:totals)"),
                    {"table":table,"pid":pid,"fmt":fmt,"totals":json.dumps(totals,sort_keys=True)})
                baselines.append({"player_id":pid,"format":fmt,"table":table,"totals":totals})
    from data_pipeline.ingestion.scorecard_totals import refresh_career_totals
    native = db.connection().connection.driver_connection
    cursor = None
    if _bind(db).dialect.name == "sqlite":
        adapter = native
    else:
        cursor = native.cursor()
        adapter = _PostgresRefreshStatements(cursor)
    try:
        for fmt, owners in formats.items():
            refresh_career_totals(adapter,fmt,owners,set())
    finally:
        if cursor:
            cursor.close()
    if _figure_signature(_compact_rows(db,prepared["plan"]["matches"])) != prepared["figure_hash"]:
        raise IdentitySplitError("Original match/card figures changed during identity separation")
    for person in prepared["plan"]["people"]:
        evidence = {"plan_hash":prepared["plan_hash"],"preimage_hash":prepared["state_hash"],
            "figure_hash":prepared["figure_hash"],"source_matches":[
                {"match_id":m["match_id"],"external_id":m["external_id"],"source_sha256":m["source_sha256"]}
                for m in prepared["plan"]["matches"] if m["registry_id"]==person["registry_id"]],
            "provider_ids":person.get("provider_ids",{}),"legacy_aggregates_retained_on_anchor":True}
        db.execute(text(f"""INSERT INTO {_table(db,'player_identity_splits')}
            (anchor_player_id,registry_id,canonical_player_id,reference,evidence,created_at)
            VALUES (:anchor,:registry,:canonical,:reference,:evidence,:now)"""),
            {"anchor":anchor,"registry":person["registry_id"],"canonical":person["player_id"],
             "reference":prepared["plan"]["reference"],"evidence":json.dumps(evidence,sort_keys=True),"now":now})
    if prepared["plan"].get("deactivate_anchor"):
        db.execute(text("UPDATE players SET is_active=false WHERE id=:id"),{"id":anchor})
    report = _report(prepared)
    report.update(status="applied",inserted_source_lineups=inserted_lineups,unmanaged_baselines=baselines)
    return report
