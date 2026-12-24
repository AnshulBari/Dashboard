"""Calibration denominators must not double-count aliases or invent history."""
from copy import deepcopy
from datetime import date

import pytest

from backend.services.impact_audit_data import (
    BENCHMARK_REFERENCES, deduplicate_audit_rows, load_audit_snapshot,
    load_external_benchmark_rows, resolve_benchmarks, role_group,
)


def row(pid="a", fmt="ODI", *, full=True, runs=1000, role="batsman", **kwargs):
    return {"id": pid, "format": fmt, "name": "Example Player", "role": role,
            "matches": 20, "batting_innings": 20, "runs": runs, "balls_faced": 1000, "not_outs": 2,
            "bowling_innings": 10, "wickets": 10, "balls_bowled": 500, "runs_conceded": 500,
            "record_scope": "full_career" if full else "catalog", **kwargs}


def source(pid="a", fmt="ODI", sid="25", provider="Cricbuzz", **kwargs):
    return {"player_id": pid, "format": fmt, "source": provider, "source_player_id": sid,
            "source_name": "Example Player", "source_checked_at": "2026-12-24T00:00:00Z",
            "last_match_date": "2013-11-14", **kwargs}


def test_matching_verified_aliases_are_selected_once_and_never_added():
    result = deduplicate_audit_rows([row("a"), row("b")], [source("a"), source("b")])
    only, = result["rows"]
    assert only["runs"] == 1000
    assert only["audit_catalog_alias_ids"] == ["a", "b"]
    assert only["audit_person_id"] == "cricbuzz:25"
    assert result["metadata"]["aliases_collapsed"] == 1
    assert result["metadata"]["duplicate_format_rows_removed"] == 1


def test_provider_identity_connects_formats_without_mixing_their_rates():
    result = deduplicate_audit_rows([row("a", "ODI"), row("b", "Test", runs=2000)],
                                  [source("a", "ODI"), source("b", "Test")])
    assert len({r["id"] for r in result["rows"]}) == 1
    assert {r["format"]: r["runs"] for r in result["rows"]} == {"ODI": 1000, "Test": 2000}


def test_same_name_with_different_verified_ids_is_not_merged():
    result = deduplicate_audit_rows([row("a"), row("b")], [source("a", sid="1"), source("b", sid="2")])
    assert result["metadata"]["deduplicated_people"] == 2
    assert not result["conflicts"]


def test_conflicting_full_career_counts_are_held_instead_of_selecting_latest():
    result = deduplicate_audit_rows([row("a"), row("b", runs=1100)], [source("a"), source("b")])
    assert result["rows"] == []
    assert result["metadata"]["held_identity_components"] == 1
    assert "conflicting full-career ODI counts" in result["conflicts"][0]["reasons"]


def test_one_catalog_identity_cannot_bridge_two_different_provider_people():
    result = deduplicate_audit_rows([row("a", "ODI"), row("a", "Test")],
                                  [source("a", "ODI", "1"), source("a", "Test", "2")])
    assert not result["rows"]
    assert "multiple identities from the same provider" in result["conflicts"][0]["reasons"]


def test_verified_duplicate_replaces_partial_counts_without_summing():
    # The Test format supplies the provider-ID bridge to this partly sourced alias.
    rows = [row("a"), row("a", "Test"), row("b", full=False, runs=100), row("b", "Test")]
    sources = [source("a"), source("a", "Test"), source("b", "Test")]
    result = deduplicate_audit_rows(rows, sources)
    assert not result["conflicts"]
    assert next(r for r in result["rows"] if r["format"] == "ODI")["runs"] == 1000


@pytest.mark.parametrize("raw,expected", [("wicketkeeper", "batting"), ("bowler", "bowling"),
    ("Batting Allrounder", "allrounder"), ("bowling_allrounder", "allrounder"), (None, "unknown")])
def test_roles_are_independent_catalog_labels(raw, expected):
    assert role_group(raw) == expected


def test_conflicting_roles_are_unknown_and_no_catalog_date_becomes_debut():
    result = deduplicate_audit_rows([row("a", role="bowler", last_match_date="2026-12-23"),
                                    row("b", role="allrounder")], [source("a"), source("b")])
    only, = result["rows"]
    assert only["audit_role_group"] == "unknown" and only["audit_role_conflict"]
    assert only["audit_career_start_year"] is None
    assert only["audit_career_era"] == "unknown"
    assert only["audit_last_match_cohort"] == "2010-2019"
    partial, = deduplicate_audit_rows([row(full=False, last_match_date="2001-01-01")], [])["rows"]
    assert partial["audit_source_last_match_date"] is None
    assert partial["audit_last_match_cohort"] == "unknown"


def test_missing_balls_are_visible_not_zero_filled():
    only, = deduplicate_audit_rows([row(balls_faced=None)], [source()])["rows"]
    assert only["balls_faced"] is None
    assert only["audit_coverage"] == "verified_core_incomplete"
    assert only["audit_missing_core_fields"] == ["balls_faced"]
    assert not only["audit_batting_data_complete"]
    assert only["audit_bowling_data_complete"]


def test_historical_controls_do_not_resolve_to_similarly_named_modern_players():
    rows = deduplicate_audit_rows([row("modern")], [source("modern", sid="8568")])["rows"]
    rows[0]["name"] = "Imran Khan"
    benchmarks = resolve_benchmarks(rows)
    assert len(benchmarks) == len({name for name, _, _ in BENCHMARK_REFERENCES}) == 21
    assert next(b for b in benchmarks if b["name"] == "Imran Khan")["status"] == "missing"
    assert len([b for b in benchmarks if b["name"] == "Wasim Akram"]) == 1


def test_external_benchmark_is_identity_checked_preserves_missing_stats_and_stays_outside_population():
    class Provider:
        def fetch(self, sid, name):
            assert sid == "3817"
            return {"source": "Cricbuzz", "source_player_id": sid, "source_url": "https://example.com/3817",
                "checked_at": "2026-12-24T00:00:00Z", "identity": {"name": "Sunil Gavaskar", "full_name": "Sunil Manohar Gavaskar",
                    "country": "India", "date_of_birth": "July 10, 1949"}, "formats": [{"format": "Test", "matches": 125,
                        "last_match_date": "1987-03-13", "batting": {"innings": 214, "runs": 10122, "balls_faced": 15327,
                            "not_outs": 16}, "bowling": {"innings": 29, "wickets": 1, "balls_bowled": 380, "runs_conceded": 206}}]}
    benchmark = next(b for b in resolve_benchmarks([]) if b["name"] == "Sunil Gavaskar")
    class Official:
        def fetch(self, sid):
            assert sid == "1199"
            result = Provider().fetch("3817", "Sunil Gavaskar")
            result.update(source="ICC", source_player_id=sid, source_url="https://example.com/icc/1199")
            result["formats"][0]["batting"]["balls_faced"] = None
            return result
    extra = load_external_benchmark_rows([benchmark], provider=Provider(), official_provider=Official())
    only, = extra["rows"]
    assert only["audit_external_benchmark"] and only["audit_catalog_alias_ids"] == []
    assert only["balls_faced"] is None
    assert only["audit_source_disagreements"] == [{"field": "batting.balls_faced", "ICC": None, "Cricbuzz": 15327}]
    assert only["record_source"] == "ICC"
    assert resolve_benchmarks([], extra["rows"])[-2]["status"] == "external_benchmark"


def test_snapshot_reads_each_scope_once_and_never_contacts_a_provider(monkeypatch):
    calls = []
    class Results:
        def scalar(self): return None
    class DB:
        def execute(self, sql): return Results()
    def rows(_db, scope, recent, today):
        calls.append((scope, recent, today))
        return [row("a", "ODI" if scope == "International" else "T20", full=False)]
    monkeypatch.setattr("backend.services.impact_audit_data.records_available", lambda db: False)
    monkeypatch.setattr("backend.services.impact_audit_data._format_rows", rows)
    output = load_audit_snapshot(DB(), today=date(2026, 12, 24))
    assert calls == [("International", False, date(2026, 12, 24)), ("T20", False, date(2026, 12, 24))]
    assert len(output["rows"]) == 2
    assert output["metadata"]["snapshot_revision_stable"]
    assert "not all historical" in output["metadata"]["selection_bias"]
