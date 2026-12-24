"""Read-only, identity-deduplicated inputs for Career Impact experiments.

This module does not change a score, player identity, or database row. Provider
IDs group overlapping catalog aliases; their career totals are selected, never
added. Conflicting identities are held outside the calibration population.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re

from sqlalchemy import text

from backend.providers.career_merge import same_career_identity
from backend.providers.career_stats import CareerStatsProvider
from backend.providers.icc_careers import ICCCareerStatsProvider
from backend.services.career_records import records_available
from backend.services.player_statistics import _format_rows


FORMATS = ("Test", "ODI", "T20I", "T20")
CORE_FIELDS = ("matches", "batting_innings", "runs", "balls_faced", "not_outs",
               "bowling_innings", "wickets", "balls_bowled", "runs_conceded")
BATTING_FIELDS = ("batting_innings", "runs", "balls_faced", "not_outs")
BOWLING_FIELDS = ("bowling_innings", "wickets", "balls_bowled", "runs_conceded")

# Twenty-two mentions in the requested list describe twenty-one people: Wasim
# appears twice. Pins identify people, not target scores or desired rank order.
BENCHMARK_REFERENCES = (
    ("Sachin Tendulkar", "batting", "25"), ("Virat Kohli", "batting", "1413"),
    ("Kumar Sangakkara", "batting", "104"), ("Brian Lara", "batting", "240"),
    ("Ricky Ponting", "batting", "38"), ("Wasim Akram", "bowling", "3688"),
    ("Muttiah Muralitharan", "bowling", "110"), ("Shane Warne", "bowling", "135"),
    ("Glenn McGrath", "bowling", "41"), ("Jasprit Bumrah", "bowling", "9311"),
    ("Jacques Kallis", "allrounder", "213"), ("Garfield Sobers", "allrounder", "4160"),
    ("Imran Khan", "allrounder", "3647"), ("Shakib Al Hasan", "allrounder", "544"),
    ("Ravindra Jadeja", "allrounder", "587"), ("Ben Stokes", "allrounder", "6557"),
    ("MS Dhoni", "special", "265"), ("AB de Villiers", "special", "370"),
    ("Chris Gayle", "special", "247"), ("Sunil Gavaskar", "special", "3817"),
    ("Lasith Malinga", "special", "111"),
)
EXTERNAL_REFERENCES = {
    "4160": {"name": "Sir Garry Sobers", "full_name": "Garfield St Aubrun Sobers",
             "country": "West Indies", "date_of_birth": "1936-07-28", "icc_id": "2830", "role": "allrounder"},
    "3817": {"name": "Sunil Gavaskar", "full_name": "Sunil Manohar Gavaskar",
             "country": "India", "date_of_birth": "1949-07-10", "icc_id": "1199", "role": "batsman"},
    "3647": {"name": "Imran Khan", "full_name": "Imran Khan Niazi",
             "country": "Pakistan", "date_of_birth": "1952-10-05", "icc_id": "1555", "role": "allrounder"},
}


def role_group(value) -> str:
    """Use catalog role metadata, never the score being evaluated, for cohorts."""
    key = re.sub(r"[^a-z]+", " ", str(value or "").casefold()).strip()
    if key in {"allrounder", "all rounder", "batting allrounder", "bowling allrounder",
               "batting all rounder", "bowling all rounder"}:
        return "allrounder"
    if key in {"bowler", "bowling specialist"}:
        return "bowling"
    if key in {"batsman", "batter", "batting specialist", "wicketkeeper", "wicket keeper",
               "wicketkeeper batter", "wicket keeper batter", "wicket keeper batsman"}:
        return "batting"
    return "unknown"


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value) if value is not None else None


def _last_match_cohort(value):
    try:
        year = int(str(value)[:4])
    except (ValueError, TypeError):
        return "unknown"
    return "before_2000" if year < 2000 else f"{year // 10 * 10}-{year // 10 * 10 + 9}"


def deduplicate_audit_rows(rows: list[dict], source_records: list[dict]) -> dict:
    """Coalesce consistent provider-ID aliases without double-counting careers.

    Both a changed complete count and multiple IDs for the same provider hold
    that connected component for identity/data review. Catalog-only records have
    no asserted provider identity and remain separate, explicitly unverified.
    """
    sources = {(str(r["player_id"]), r["format"]): r for r in source_records}
    ids = {str(row["id"]) for row in rows}
    parent = {pid: pid for pid in ids}

    def find(pid):
        while parent[pid] != pid:
            parent[pid] = parent[parent[pid]]
            pid = parent[pid]
        return pid

    tokens = defaultdict(set)
    for row in rows:
        pid = str(row["id"])
        source = sources.get((pid, row["format"]))
        if row.get("record_scope") == "full_career" and source:
            tokens[(str(source["source"]).casefold(), str(source["source_player_id"]))].add(pid)
    for owners in tokens.values():
        owners = sorted(owners)
        for other in owners[1:]:
            parent[find(other)] = find(owners[0])
    components = defaultdict(list)
    for row in rows:
        components[find(str(row["id"]))].append(row)

    result, conflicts = [], []
    aliases_collapsed = duplicate_formats_removed = 0
    for component in components.values():
        owners = sorted({str(row["id"]) for row in component})
        provider_ids = defaultdict(set)
        for row in component:
            source = sources.get((str(row["id"]), row["format"]))
            if row.get("record_scope") == "full_career" and source:
                provider_ids[str(source["source"]).casefold()].add(str(source["source_player_id"]))
        errors = []
        if any(len(values) > 1 for values in provider_ids.values()):
            errors.append("multiple identities from the same provider")
        by_format = defaultdict(list)
        for row in component:
            by_format[row["format"]].append(row)
        selections = []
        for fmt, variants in by_format.items():
            full = [r for r in variants if r.get("record_scope") == "full_career"]
            candidates = full or variants
            signatures = {tuple(r.get(key) for key in CORE_FIELDS) for r in candidates}
            if len(signatures) > 1:
                errors.append(f"conflicting {'full-career' if full else 'catalog-only'} {fmt} counts")
            # A deterministic representative is sufficient only when counts
            # agree; source freshness is not permission to silently repair it.
            selections.append(min(candidates, key=lambda r: str(r["id"])))
        if errors:
            conflicts.append({"catalog_player_ids": owners, "names": sorted({r.get("name") or "" for r in component}),
                              "provider_ids": {key: sorted(values) for key, values in provider_ids.items()},
                              "reasons": errors, "held_format_rows": len(component)})
            continue
        source_counts = {pid: sum(str(row["id"]) == pid and row.get("record_scope") == "full_career"
                                 for row in component) for pid in owners}
        canonical = min(owners, key=lambda pid: (-source_counts[pid], pid))
        strongest_token = next((f"{provider}:{sorted(provider_ids[provider])[0]}"
                                for provider in ("cricbuzz", "icc") if provider_ids.get(provider)), f"catalog:{canonical}")
        group_roles = {role_group(row.get("role")) for row in component} - {"unknown"}
        group_role = next(iter(group_roles)) if len(group_roles) == 1 else "unknown"
        person_full = all(r.get("record_scope") == "full_career" for r in selections)
        aliases_collapsed += len(owners) - 1
        duplicate_formats_removed += len(component) - len(selections)
        for selected in selections:
            row = deepcopy(selected)
            row = {key: _iso(value) if isinstance(value, (date, datetime)) else value for key, value in row.items()}
            source = sources.get((str(selected["id"]), selected["format"]))
            full = selected.get("record_scope") == "full_career" and source is not None
            missing = [key for key in CORE_FIELDS if row.get(key) is None]
            source_last = _iso(source.get("last_match_date")) if full else None
            row.update(id=canonical, audit_person_id=strongest_token,
                       audit_catalog_player_id=str(selected["id"]), audit_catalog_alias_ids=owners,
                       audit_provider_ids={key: sorted(values) for key, values in provider_ids.items()},
                       audit_role_group=group_role, audit_role_source="catalog_metadata_unvalidated",
                       audit_role_conflict=len(group_roles) > 1, audit_full_career=full,
                       audit_person_full_career=person_full, audit_missing_core_fields=missing,
                       audit_batting_data_complete=all(row.get(k) is not None for k in BATTING_FIELDS),
                       audit_bowling_data_complete=all(row.get(k) is not None for k in BOWLING_FIELDS),
                       audit_source_player_id=str(source["source_player_id"]) if full else None,
                       audit_source_name=source.get("source_name") if full else None,
                       audit_source_checked_at=_iso(source.get("source_checked_at")) if full else None,
                       audit_source_last_match_date=source_last,
                       audit_career_start_year=None, audit_career_era="unknown",
                       audit_last_match_cohort=_last_match_cohort(source_last), audit_external_benchmark=False)
            row["audit_coverage"] = ("verified_core_complete" if full and not missing else
                                     "verified_core_incomplete" if full else "partial_catalog")
            result.append(row)
    return {"rows": sorted(result, key=lambda r: (r["audit_person_id"], FORMATS.index(r["format"]))),
            "conflicts": conflicts, "metadata": {
                "input_catalog_owners": len(ids), "input_format_rows": len(rows),
                "deduplicated_people": len({r["audit_person_id"] for r in result}),
                "deduplicated_format_rows": len(result), "aliases_collapsed": aliases_collapsed,
                "duplicate_format_rows_removed": duplicate_formats_removed,
                "held_identity_components": len(conflicts),
                "held_identity_format_rows": sum(c["held_format_rows"] for c in conflicts)}}


def resolve_benchmarks(rows: list[dict], external_rows: list[dict] | None = None) -> list[dict]:
    result = []
    for name, group, source_id in BENCHMARK_REFERENCES:
        matched = [r for r in rows if source_id in r.get("audit_provider_ids", {}).get("cricbuzz", [])]
        external = False
        if not matched:
            matched = [r for r in external_rows or [] if source_id in r.get("audit_provider_ids", {}).get("cricbuzz", [])]
            external = bool(matched)
        people = {r["audit_person_id"] for r in matched}
        status = "missing" if not people else "ambiguous" if len(people) != 1 else "external_benchmark" if external else "catalog"
        result.append({"name": name, "group": group, "expected_provider": "Cricbuzz", "expected_source_id": source_id,
                       "status": status, "audit_person_id": next(iter(people)) if len(people) == 1 else None,
                       "catalog_alias_ids": sorted({pid for r in matched for pid in r.get("audit_catalog_alias_ids", [])}),
                       "formats": sorted({r["format"] for r in matched}, key=FORMATS.index),
                       "missing_core_fields": {r["format"]: r["audit_missing_core_fields"] for r in matched if r["audit_missing_core_fields"]}})
    return result


def load_audit_snapshot(db, *, today: date | None = None) -> dict:
    """Read the current selected career inputs once, without writing or scoring."""
    today = today or date.today()
    has_sources = records_available(db)
    revision = db.execute(text("SELECT MAX(data_updated_at) FROM player_career_records")).scalar() if has_sources else None
    rows = _format_rows(db, "International", False, today) + _format_rows(db, "T20", False, today)
    sources = [dict(r) for r in db.execute(text("""SELECT player_id,format,source,source_player_id,source_name,
        source_checked_at,last_match_date FROM player_career_records""")).mappings()] if has_sources else []
    output = deduplicate_audit_rows(rows, sources)
    final_revision = db.execute(text("SELECT MAX(data_updated_at) FROM player_career_records")).scalar() if has_sources else None
    output["metadata"].update(as_of=today.isoformat(), generated_at=datetime.now(timezone.utc).isoformat(),
        source_revision=_iso(final_revision), snapshot_revision_stable=revision == final_revision,
        scope="All catalog career formats; international aggregates exclude IPL",
        role_cohort_basis="Unvalidated catalog metadata; wicketkeepers included in batting, not evaluated for keeping",
        career_era_status="Unavailable: verified career start dates are not stored. Last-match cohorts are not debut eras or retirement claims.",
        selection_bias="Catalog membership arose from a post-2000 restricted match catalog; the population is not all historical cricketers.",
        deduplication="One person/format per consistent verified provider-ID component; overlapping careers are never summed.")
    output["benchmarks"] = resolve_benchmarks(output["rows"])
    output["external_benchmark_rows"] = []
    return output


def load_external_benchmark_rows(benchmarks: list[dict], *, cache_dir: Path | None = None,
                                 provider=None, official_provider=None) -> dict:
    """Explicitly fetch only absent historical controls, outside the population.

    These three source IDs/names/birth dates are crosschecked against the public
    ICC player catalog. Network acquisition is opt-in; load_audit_snapshot never
    makes a provider request. No catalog player is created or modified.
    """
    provider = provider or CareerStatsProvider()
    official_provider = official_provider or ICCCareerStatsProvider()
    output, held = [], []
    for benchmark in benchmarks:
        sid = benchmark["expected_source_id"]
        if benchmark["status"] != "missing" or sid not in EXTERNAL_REFERENCES:
            continue
        ref = EXTERNAL_REFERENCES[sid]
        path = cache_dir / f"{sid}.json" if cache_dir else None
        if path and path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
        else:
            try:
                payload = provider.fetch(sid, ref["name"])
            except Exception as exc:
                held.append({"name": benchmark["name"], "reason": type(exc).__name__})
                continue
        if (payload.get("source") != "Cricbuzz" or str(payload.get("source_player_id")) != sid
                or payload.get("identity", {}).get("country") != ref["country"]
                or not same_career_identity(payload.get("identity") or {}, ref)):
            held.append({"name": benchmark["name"], "reason": "Source identity fails ICC name/country/birth-date crosscheck"})
            continue
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding="utf-8")
        # Older summary tables may expose partially recorded Test BF beside
        # complete runs (e.g. Sobers 8,032 runs / 3,867 known BF). Those counts
        # cannot be divided to claim a career scoring rate. Use the official
        # historical summary, preserving its explicitly unavailable BF, rather
        # than using the more complete-looking numeric value from another site.
        official_path = cache_dir / f"icc-{ref['icc_id']}.json" if cache_dir else None
        try:
            official = (json.loads(official_path.read_text(encoding="utf-8")) if official_path and official_path.exists()
                        else official_provider.fetch(ref["icc_id"]))
        except Exception as exc:
            held.append({"name": benchmark["name"], "reason": f"Official historical summary unavailable: {type(exc).__name__}"})
            continue
        if (official.get("source") != "ICC" or str(official.get("source_player_id")) != ref["icc_id"]
                or official.get("identity", {}).get("country") != ref["country"]
                or not same_career_identity(official.get("identity") or {}, ref)):
            held.append({"name": benchmark["name"], "reason": "Official historical summary identity changed"})
            continue
        if official_path:
            official_path.write_text(json.dumps(official), encoding="utf-8")
        comparison = {part["format"]: part for part in payload["formats"]}
        payload = official
        raw, sources = [], []
        pid = f"external-cricbuzz-{sid}"
        for part in payload["formats"]:
            bat, bowl = part["batting"], part["bowling"]
            raw.append({"id": pid, "name": benchmark["name"], "role": ref["role"], "country": ref["country"],
                "team_name": ref["country"], "national_team": ref["country"], "source_country": ref["country"],
                "format": part["format"], "matches": part["matches"], "batting_innings": bat["innings"],
                "runs": bat["runs"], "balls_faced": bat["balls_faced"], "not_outs": bat["not_outs"],
                "bowling_innings": bowl["innings"], "wickets": bowl["wickets"], "balls_bowled": bowl["balls_bowled"],
                "runs_conceded": bowl["runs_conceded"], "record_scope": "full_career", "record_source": "ICC",
                "source_url": payload["source_url"], "source_checked_at": payload["checked_at"],
                "last_match_date": part.get("last_match_date")})
            sources.append({"player_id": pid, "format": part["format"], "source": "ICC", "source_player_id": ref["icc_id"],
                            "source_name": payload["identity"].get("full_name"), "source_checked_at": payload["checked_at"],
                            "last_match_date": part.get("last_match_date")})
        extra = deduplicate_audit_rows(raw, sources)
        for row in extra["rows"]:
            row["audit_external_benchmark"] = True
            row["audit_catalog_alias_ids"] = []
            row["audit_role_source"] = "requested_historical_control"
            # This additional ID is an independently crosschecked name/DOB
            # reference, not permission to add the control to the population.
            row["audit_provider_ids"]["cricbuzz"] = [sid]
            alternative = comparison.get(row["format"])
            row["audit_source_disagreements"] = []
            if alternative:
                for part, keys in (("batting", ("runs", "balls_faced")), ("bowling", ("wickets", "balls_bowled", "runs_conceded"))):
                    for key in keys:
                        official_value = next(p for p in payload["formats"] if p["format"] == row["format"])[part][key]
                        other_value = alternative[part][key]
                        if other_value != official_value:
                            row["audit_source_disagreements"].append({"field": f"{part}.{key}", "ICC": official_value, "Cricbuzz": other_value})
        output.extend(extra["rows"])
    return {"rows": output, "held": held}
