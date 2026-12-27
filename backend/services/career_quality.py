"""Offline, read-only career quality checks over compact catalog evidence.

This is an operator audit, not a request-path cohort or an acquisition job. It
uses the same reviewed identity/serving selection, career model and freshness
policy as the application. Provider URLs, raw identity evidence and retry error
messages are deliberately absent from its result.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math

from sqlalchemy import inspect, text

from backend.services.career_health import career_health_snapshot
from backend.services.career_records import career_ctes
from backend.services.player_identity import identity_ctes, resolve_player_data_ids
from backend.services.player_impact import impact_model_version, score_population
from backend.services.player_statistics import _combine
from backend.utils.validation import FULL_MEMBER_TEAMS

FORMATS = ("Test", "ODI", "T20I", "T20")
CORE_FIELDS = ("matches", "batting_innings", "not_outs", "runs", "balls_faced",
               "bowling_innings", "wickets", "balls_bowled", "runs_conceded")
COUNT_FIELDS = CORE_FIELDS + ("highest_score", "fours", "sixes", "fifties", "hundreds",
                              "maidens", "four_wickets", "five_wickets")
TABLES = ("players", "teams", "innings", "matches", "match_batting_summary",
          "match_bowling_summary", "player_batting_stats", "player_bowling_stats",
          "player_career_records", "career_sync_players", "player_profile_records",
          "player_identity_reviews", "player_identity_links", "player_team_affiliations", "match_classification_reviews")


def _schema(db):
    """Fixed metadata footprint; never discover arbitrary schemas or tables."""
    connection = db.connection()
    if db.get_bind().dialect.name == "postgresql":
        rows = db.execute(text("""SELECT table_name, column_name FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name IN
            ('players','teams','innings','matches','match_batting_summary','match_bowling_summary',
             'player_batting_stats','player_bowling_stats','player_career_records','career_sync_players',
             'player_profile_records','player_identity_reviews','player_identity_links','player_team_affiliations',
             'match_classification_reviews')""")).all()
        result = defaultdict(set)
        for table, column in rows:
            result[table].add(column)
        return dict(result)
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    return {table: {column["name"] for column in inspector.get_columns(table)}
            for table in TABLES if table in existing}


def _rows(db, schema, table, columns):
    if table not in schema:
        return []
    selected = ", ".join(column if column in schema[table] else f"NULL AS {column}" for column in columns)
    return [dict(row) for row in db.execute(text(f"SELECT {selected} FROM {table}")).mappings()]


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def accounting_issues(row: dict) -> list[dict]:
    """Only necessary accounting identities; NULL is always unknown.

    Test innings may be twice matches. No batting-average assertion is made for
    zero dismissals. Wickets need not be bounded by legal balls (wide-ball
    stumpings exist), and historical overs need not contain six balls.
    """
    problems = []
    values = {field: _number(row.get(field)) for field in COUNT_FIELDS}

    def issue(code, *fields):
        problems.append({"code": code, "fields": list(fields)})

    for field in COUNT_FIELDS:
        raw, value = row.get(field), values[field]
        if raw is not None and (value is None or value < 0 or not value.is_integer()):
            issue("invalid_count", field)

    def known(*fields):
        return all(values[field] is not None and values[field] >= 0 for field in fields)

    if known("batting_innings", "not_outs") and values["not_outs"] > values["batting_innings"]:
        issue("not_outs_exceed_innings", "not_outs", "batting_innings")
    if row.get("format") in FORMATS and known("matches"):
        cap = (2 if row["format"] == "Test" else 1) * values["matches"]
        for field in ("batting_innings", "bowling_innings"):
            if known(field) and values[field] > cap:
                issue("innings_exceed_match_capacity", field, "matches")
    for innings, outputs in (("batting_innings", ("runs", "balls_faced", "not_outs")),
                             ("bowling_innings", ("wickets", "balls_bowled", "runs_conceded"))):
        for output in outputs:
            if known(innings, output) and values[innings] == 0 and values[output] > 0:
                issue("output_without_innings", innings, output)
    if known("bowling_innings", "wickets") and values["wickets"] > 10 * values["bowling_innings"]:
        issue("wickets_exceed_innings_capacity", "wickets", "bowling_innings")
    if known("runs", "highest_score") and values["highest_score"] > values["runs"]:
        issue("highest_score_exceeds_runs", "highest_score", "runs")
    for fields, factors, target, code in (
        (("fours", "sixes"), (4, 6), "runs", "boundary_runs_exceed_runs"),
        (("fifties", "hundreds"), (1, 1), "batting_innings", "milestones_exceed_innings"),
        (("fifties", "hundreds"), (50, 100), "runs", "milestone_runs_exceed_runs"),
        (("four_wickets", "five_wickets"), (1, 1), "bowling_innings", "hauls_exceed_innings"),
        (("four_wickets", "five_wickets"), (4, 5), "wickets", "haul_wickets_exceed_wickets"),
    ):
        observed = [field for field in fields if known(field)]
        lower_bound = sum(values[field] * factor for field, factor in zip(fields, factors) if field in observed)
        if observed and known(target) and lower_bound > values[target]:
            issue(code, *observed, target)
    return problems


def _historical_formats(db, schema, now, excluded_match_ids=()):
    """One aggregate query over actual completed regulation scorecards, all years."""
    required = {"players": {"id"}, "matches": {"id", "format", "match_date", "is_live", "result_type"},
                "innings": {"id", "innings_number"}}
    if any(not columns.issubset(schema.get(table, set())) for table, columns in required.items()):
        return [], "historical_scorecard_schema_missing"
    selects = []
    params = {"today": now.date().isoformat()}
    excluded = ""
    if excluded_match_ids:
        placeholders = ", ".join(f":reviewed_match_{i}" for i in range(len(excluded_match_ids)))
        params.update({f"reviewed_match_{i}": match_id for i, match_id in enumerate(sorted(excluded_match_ids))})
        excluded = f" AND m.id NOT IN ({placeholders})"
    members = ", ".join(f":member_{i}" for i in range(len(FULL_MEMBER_TEAMS)))
    params.update({f"member_{i}": name for i, name in enumerate(FULL_MEMBER_TEAMS)})
    for skill, team in (("batting", "batting_team_id"), ("bowling", "bowling_team_id")):
        table = f"match_{skill}_summary"
        if not {"player_id", "match_id", "innings_id"}.issubset(schema.get(table, set())):
            continue
        national = team in schema[table] and {"id", "canonical_name"}.issubset(schema.get("teams", set()))
        member = f"CASE WHEN t.canonical_name IN ({members}) THEN 1 ELSE 0 END" if national else "0"
        team_join = f"LEFT JOIN teams t ON t.id=s.{team}" if national else ""
        bowling = " AND s.balls_bowled>0" if skill == "bowling" and "balls_bowled" in schema[table] else ""
        selects.append(f"""SELECT im.canonical_player_id AS player_id,m.format,m.id AS match_id,
            s.innings_id,{member} AS full_member FROM {table} s
            JOIN matches m ON m.id=s.match_id JOIN innings i ON i.id=s.innings_id
            JOIN player_identity_map im ON im.player_id=s.player_id {team_join}
            WHERE m.format IN ('Test','ODI','T20I','T20') AND m.match_date<=:today
              AND COALESCE(m.is_live,false)=false
              AND m.result_type IN ('win','tie','draw','no_result','abandoned')
              AND i.innings_number>=1 AND i.innings_number<=CASE WHEN m.format='Test' THEN 4 ELSE 2 END
              {bowling}{excluded}""")
    if not selects:
        return [], "historical_scorecard_schema_missing"
    sql = f"""WITH {identity_ctes(db)}, appearances AS ({' UNION ALL '.join(selects)})
        SELECT player_id,format,COUNT(DISTINCT match_id) AS matches,MAX(full_member) AS full_member
        FROM appearances GROUP BY player_id,format ORDER BY player_id,format"""
    return [dict(row) for row in db.execute(text(sql), params).mappings()], None


def _serving_rows(db, schema):
    if not all({"player_id", "format", "period"}.issubset(schema.get(f"player_{skill}_stats", set()))
               for skill in ("batting", "bowling")):
        return [], "serving_aggregate_schema_missing"
    # An installation without the additive source table retains its historical
    # aggregate columns. Do not assume newer optional exposure columns exist.
    sourced = "player_career_records" in schema
    selections = []
    for skill in ("batting", "bowling"):
        direct = ({"not_outs", "runs", "highest_score", "balls_faced", "fours", "sixes", "fifties", "hundreds"}
                  if skill == "batting" else
                  {"wickets", "balls_bowled", "runs_conceded", "maidens", "four_wickets", "five_wickets"})
        fields = []
        for field in COUNT_FIELDS:
            value = "innings" if field == f"{skill}_innings" else field if field in direct or field == "matches" else "NULL"
            if not sourced and value not in schema[f"player_{skill}_stats"]:
                value = "NULL"
            fields.append(f"{value} AS {field}")
        selections.append(f"""SELECT player_id,format,record_scope,source_country,'{skill}' AS skill,
            {','.join(fields)} FROM career_{skill} WHERE period='career'""")
    rows = [dict(row) for row in db.execute(text(f"WITH {career_ctes(db)} " + " UNION ALL ".join(selections))).mappings()]
    return rows, None


def _percentile(values, fraction):
    if not values:
        return None
    position = (len(values) - 1) * fraction
    lower = int(position)
    return round(values[lower] + (values[min(lower + 1, len(values) - 1)] - values[lower]) * (position - lower), 2)


def _distribution(rows):
    values = sorted(float(row["impact_score"]) for row in rows if row.get("impact_score") is not None)
    provisional = sum(row.get("impact_score") is not None and row.get("impact_details", {}).get("provisional", True)
                      for row in rows)
    return {"total": len(rows), "rated": len(values) - provisional, "provisional": provisional,
            "unrated": len(rows) - len(values), "scored": len(values),
            "full_career": sum(row.get("career_coverage", {}).get("complete", False) for row in rows),
            "partial_catalog": sum(not row.get("career_coverage", {}).get("complete", False) for row in rows),
            "percentiles": {name: _percentile(values, fraction) for name, fraction in
                            (("min", 0), ("p25", .25), ("median", .5), ("p75", .75), ("p90", .9), ("max", 1))},
            "score_bands": {f"{low}-{low + 20 if low < 80 else 100}":
                            sum(low <= value < low + 20 or low == 80 and value == 100 for value in values)
                            for low in range(0, 100, 20)}}


def _impact_summary(serving, players, full_members):
    by_key = {}
    for source in serving:
        key = (str(source["player_id"]), source["format"])
        if key not in by_key:
            player = players.get(key[0], {})
            by_key[key] = {**{field: None for field in COUNT_FIELDS}, **player, "id": key[0], "format": key[1],
                           "record_scope": source["record_scope"], "record_source": None, "source_url": None,
                           "source_checked_at": None, "last_match_date": None, "source_country": source.get("source_country")}
        row = by_key[key]
        own = ("batting_innings", "not_outs", "runs", "balls_faced") if source["skill"] == "batting" else (
            "bowling_innings", "wickets", "balls_bowled", "runs_conceded")
        row.update({field: source.get(field) for field in own})
        matches = [value for value in (row.get("matches"), source.get("matches")) if value is not None]
        row["matches"] = max(matches) if matches else None
    rows = list(by_key.values())
    # The career engines use fixed references, so a single offline batch is
    # equivalent to serving's separate membership batches, without any cohort DB work.
    score_population(rows, context="career")
    result = {}
    for scope in ("International", *FORMATS):
        scoped = [row for row in rows if row["format"] in FORMATS[:3]] if scope == "International" else [
            row for row in rows if row["format"] == scope]
        combined = _combine(scoped, "career", {})
        result[scope] = {"all": _distribution(combined),
                         "full_members": _distribution([row for row in combined if row["id"] in full_members])}
    return {"model_version": impact_model_version("career"), "context": "career", "scopes": result,
            "basis": "Observed selected serving careers; rated/provisional/unrated are disjoint. No target distribution or rank requirement."}


def career_quality_snapshot(db, *, now=None, detail_limit=200, match_classification_reviews=()):
    """Build deterministic offline findings; this function never commits or fetches.

    An explicit clock makes reports reproducible. Findings are capped *after*
    complete aggregate counts; query count does not grow with player count.
    SQL failures propagate for the CLI to replace with a safe generic failure.
    """
    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    if not isinstance(detail_limit, int) or isinstance(detail_limit, bool) or detail_limit < 0:
        raise ValueError("detail_limit must be a nonnegative integer")
    classifications = {}
    for review in match_classification_reviews:
        match_id, status = str(review.get("match_id", "")).strip(), review.get("status")
        if not match_id or status not in {"uncertain", "disputed", "non_international"}:
            raise ValueError("Classification reviews require a match_id and reviewed status")
        classifications[match_id] = status
    schema = _schema(db)
    report = {"version": "career-quality-v1", "checked_at": now.isoformat(), "status": "not_configured",
              "summary": {}, "findings": [], "checks_skipped": [], "freshness": None, "impact": None}
    if "id" not in schema.get("players", set()):
        report["checks_skipped"] = ["player_catalog_missing"]
        return report
    if "match_id" in schema.get("match_classification_reviews", set()):
        for review in _rows(db, schema, "match_classification_reviews", ("match_id", "scope")):
            match_id = str(review["match_id"])
            classifications.setdefault(match_id, "non_international" if review.get("scope") == "unofficial_t20" else "disputed")
    players = {str(row["id"]): row for row in _rows(db, schema, "players", ("id", "country", "role"))}
    identities = {str(row[0]): str(row[1]) for row in db.execute(text(
        f"WITH {identity_ctes(db)} SELECT player_id,canonical_player_id FROM player_identity_map"))}
    held = {str(row["player_id"]) for row in _rows(db, schema, "player_identity_reviews", ("player_id",))}
    sources = _rows(db, schema, "player_career_records", ("player_id", "format", "source", "source_player_id",
        "source_country", "source_checked_at", "last_match_date", *COUNT_FIELDS))
    serving, skipped = _serving_rows(db, schema)
    if skipped:
        report["checks_skipped"].append(skipped)
    historical, skipped = _historical_formats(db, schema, now, classifications)
    if skipped:
        report["checks_skipped"].append(skipped)
    findings = []
    for match_id, classification in sorted(classifications.items()):
        findings.append({"code": "match_classification_disputed", "severity": "warning", "match_id": match_id,
                         "classification": classification})

    def flag(code, pid, fmt=None, *, severity="warning", scope=None, fields=None, evidence_matches=None):
        item = {"code": code, "severity": severity, "player_id": str(pid)}
        for key, value in (("format", fmt), ("record_scope", scope), ("fields", fields), ("evidence_matches", evidence_matches)):
            if value is not None:
                item[key] = value
        findings.append(item)

    full_members = {identities.get(pid, pid) for pid, row in players.items() if row.get("country") in FULL_MEMBER_TEAMS}
    full_members.update(str(row["player_id"]) for row in historical if row["full_member"])
    full_members.update(identities.get(str(row["player_id"]), str(row["player_id"])) for row in sources
                        if row.get("source_country") in FULL_MEMBER_TEAMS)
    if {"player_id", "team_id"}.issubset(schema.get("player_team_affiliations", set())) and {
            "id", "canonical_name"}.issubset(schema.get("teams", set())):
        full_members.update(identities.get(str(row[0]), str(row[0])) for row in db.execute(text("""SELECT DISTINCT a.player_id
            FROM player_team_affiliations a JOIN teams t ON t.id=a.team_id
            WHERE t.canonical_name IN ('Afghanistan','Australia','Bangladesh','England','India','Ireland',
            'New Zealand','Pakistan','South Africa','Sri Lanka','West Indies','Zimbabwe')""")))
    verified_formats = {(identities.get(str(row["player_id"]), str(row["player_id"])), row["format"])
                        for row in sources if str(row["player_id"]) not in held}
    verified_owners = {pid for pid, _ in verified_formats}
    for pid in sorted(held):
        flag("identity_held_for_review", pid)
    for row in historical:
        pid, fmt = str(row["player_id"]), row["format"]
        if pid not in held and pid in full_members and (pid, fmt) not in verified_formats:
            flag("missing_full_career_format", pid, fmt, evidence_matches=int(row["matches"]))
    observed = {str(row["player_id"]) for row in historical}
    for pid in sorted((observed & full_members) - held - verified_owners):
        flag("unverified_career_identity", pid)
    for row in sources + [row for row in serving if row["record_scope"] == "catalog"]:
        for problem in accounting_issues(row):
            flag(problem["code"], row["player_id"], row["format"], severity="error",
                 scope=row.get("record_scope", "source"), fields=problem["fields"])
    tokens = defaultdict(set)
    per_person = defaultdict(set)
    for row in sources:
        pid = str(row["player_id"])
        if pid in held or not row.get("source") or not row.get("source_player_id"):
            continue
        canonical = identities.get(pid, pid)
        provider = str(row["source"]).strip().casefold()
        tokens[(provider, str(row["source_player_id"]))].add(canonical)
        per_person[(canonical, provider)].add(str(row["source_player_id"]))
    for owners in tokens.values():
        if len(owners) > 1:
            for pid in sorted(owners):
                flag("unresolved_source_alias", pid)
    for (pid, _), provider_ids in per_person.items():
        if len(provider_ids) > 1:
            flag("multiple_provider_identities", pid)
    implicit_aliases = None
    fallback_tables = ("player_batting_stats", "player_bowling_stats", "match_batting_summary", "match_bowling_summary")
    if {"id", "canonical_name", "icc_id"}.issubset(schema.get("players", set())) and all(
            "player_id" in schema.get(table, set()) for table in fallback_tables):
        # The resolver performs a fixed number of set-based indexed queries.
        # Empty metadata aliases are an informational count, never a missing
        # career simply because they physically own no source snapshot.
        fallback = resolve_player_data_ids(db, players)
        implicit_aliases = sum(target != identities.get(pid, pid) for pid, target in fallback.items())
    else:
        report["checks_skipped"].append("empty_metadata_alias_resolution_unavailable")
    # Do not compare source_name with legal/professional catalog names: the
    # reviewed identity contract, not spelling, establishes a person's data.
    if {"fields", "player_id"}.issubset(schema.get("player_profile_records", set())):
        for profile in _rows(db, schema, "player_profile_records", ("player_id", "fields")):
            fields = profile["fields"]
            if isinstance(fields, str):
                try:
                    fields = json.loads(fields)
                except (ValueError, TypeError):
                    fields = {}
            if isinstance(fields, dict) and str(profile["player_id"]) in players:
                players[str(profile["player_id"])].update(verified_role=fields.get("role"), role_detail=fields.get("role_detail"))
    if not report["checks_skipped"] or "serving_aggregate_schema_missing" not in report["checks_skipped"]:
        report["impact"] = _impact_summary(serving, players, full_members)
    health_required = {"player_id", "last_success_at", "last_checked_at", "last_match_date", "next_check_at", "attempts", "last_error"}
    if health_required.issubset(schema.get("career_sync_players", set())) and "player_career_records" in schema:
        report["freshness"] = career_health_snapshot(db, now=now, use_cache=False)
    else:
        report["checks_skipped"].append("career_freshness_schema_missing")
    unique = {json.dumps(item, sort_keys=True): item for item in findings}
    ordered = sorted(unique.values(), key=lambda item: (item["severity"] != "error", item["code"], item.get("player_id", ""), item.get("match_id", ""), item.get("format", ""), item.get("record_scope", ""), str(item.get("fields", []))))
    counts = Counter(item["code"] for item in ordered)
    stale = (report["freshness"] or {}).get("freshness") or {}
    report["summary"] = {"catalog_players": len(players), "canonical_players": len(set(identities.values())),
        "full_member_players": len(full_members), "source_format_records": len(sources),
        "selected_serving_format_records": len({(str(row["player_id"]), row["format"]) for row in serving}),
        "historical_player_formats": len(historical), "reviewed_aliases": sum(pid != target for pid, target in identities.items()),
        "empty_metadata_aliases_resolved": implicit_aliases,
        "held_identities": len(held), "findings": len(ordered), "errors": sum(item["severity"] == "error" for item in ordered),
        "reviewed_match_classifications": len(classifications),
        "warnings": sum(item["severity"] == "warning" for item in ordered), "counts": dict(sorted(counts.items())),
        "stale_source_owners": stale.get("stale_owners"), "details_returned": min(detail_limit, len(ordered)),
        "details_truncated": len(ordered) > detail_limit}
    report["findings"] = ordered[:detail_limit]
    attention = bool(ordered or (report["freshness"] or {}).get("status") == "attention")
    report["status"] = "attention" if attention else "incomplete" if report["checks_skipped"] else "healthy" if players else "empty"
    report["limits"] = ["Historical regulation scorecards prove participation, not complete career totals.",
        "Catalog membership and catalog-only aggregates may cover only post-2000 restricted matches.",
        "Unknown metrics remain unknown; name spelling alone never establishes an identity conflict.",
        "Impact distributions describe the current serving data and model; they are not calibration targets."]
    return report
