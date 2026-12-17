"""Recent team rankings must contain completed, window-scoped evidence only."""

import asyncio
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from setup import _create_sqlite_schema
from backend.routes import teams
from backend.utils.validation import FULL_MEMBER_TEAMS


TODAY = date(2026, 12, 17)


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    raw = engine.raw_connection()
    _create_sqlite_schema(raw)
    raw.close()
    monkeypatch.setattr(teams, "date", FrozenDate)
    with Session(engine) as session:
        for name in (*FULL_MEMBER_TEAMS, "Scotland", "Chennai Super Kings"):
            session.execute(text("""INSERT INTO teams
                (id, canonical_name, short_name, country, is_active)
                VALUES (:name, :name, :short, :name, true)"""),
                {"name": name, "short": name[:3]})
        yield session
    engine.dispose()


def match(db, a="India", b="England", *, winner="India", when="2026-12-01",
          fmt="ODI", live=False, result="win"):
    db.execute(text("""INSERT INTO matches
        (id, external_id, match_date, format, team_a_id, team_b_id,
         winner_id, result_type, is_live)
        VALUES (:id, :external, :date, :format, :a, :b, :winner, :result, :live)"""),
        {"id": str(uuid4()), "external": str(uuid4()), "date": when,
         "format": fmt, "a": a, "b": b, "winner": winner,
         "result": result, "live": live})


def rankings(db, **changes):
    params = {"format": "International", "sort_by": "win_rate", "sort_order": "desc",
              "limit": 50, "offset": 0, "full_members_only": True,
              "recent_only": True, "db": db}
    params.update(changes)
    return asyncio.run(teams.list_teams(**params))


def seed_results(db):
    match(db)
    match(db, when="2026-12-02")
    match(db, "New Zealand", "Pakistan", winner="New Zealand")
    match(db, "New Zealand", "England", winner="England")


def test_no_data_teams_are_not_ranked_and_zero_percent_is_real(db):
    seed_results(db)
    data = rankings(db)
    assert data["total"] == 4
    assert [row["name"] for row in data["teams"]] == [
        "India", "New Zealand", "England", "Pakistan"]
    assert all(row["matches"] > 0 and row["win_rate"] is not None for row in data["teams"])
    assert data["teams"][-1]["win_rate"] == 0
    assert {row["name"] for row in data["teams"]}.isdisjoint({"Afghanistan", "Ireland"})


def test_only_completed_non_live_non_future_matches_count(db):
    match(db)
    match(db, when="2026-12-03", winner=None, result="draw")
    match(db, when="2026-12-18")
    match(db, when="2026-12-02", live=True)
    match(db, when="2026-12-04", winner=None, result="scheduled")
    match(db, when="2026-12-05", winner=None, result="win")
    match(db, when="2026-12-06", winner=None, result="unknown")
    data = rankings(db)
    rows = {row["name"]: row for row in data["teams"]}
    assert rows["India"]["matches"] == rows["England"]["matches"] == 2
    assert rows["India"]["wins"] == 1
    assert rows["India"]["win_rate"] == 50
    assert rows["England"]["win_rate"] == 0


def test_calendar_window_includes_start_and_today_but_not_neighbors(db):
    match(db, when="2025-06-16", winner="England")
    match(db, when="2025-06-17")
    match(db, when="2026-12-17")
    match(db, when="2026-12-18", winner="England")
    data = rankings(db)
    assert data["teams"][0]["name"] == "India"
    assert data["teams"][0]["matches"] == 2
    assert data["teams"][0]["win_rate"] == 100


def test_requested_ascending_order_and_match_sort_are_honored(db):
    seed_results(db)
    ascending = rankings(db, sort_order="asc")
    assert [row["name"] for row in ascending["teams"]] == [
        "Pakistan", "England", "New Zealand", "India"]
    by_matches = rankings(db, sort_by="matches")
    assert [row["matches"] for row in by_matches["teams"]] == [3, 2, 2, 1]
    assert by_matches["teams"][0]["name"] == "England"


def test_pagination_total_counts_recent_evidence_not_all_registered_teams(db):
    seed_results(db)
    all_rows = rankings(db)["teams"]
    page = rankings(db, limit=2, offset=1)
    assert page["total"] == 4
    assert [row["id"] for row in page["teams"]] == [row["id"] for row in all_rows[1:3]]


def test_full_member_match_filter_and_single_format_scope(db):
    match(db)
    match(db, "India", "Scotland", winner="Scotland")
    match(db, "Pakistan", "New Zealand", winner="Pakistan", fmt="Test")
    odi = rankings(db, format="ODI")
    assert {row["name"] for row in odi["teams"]} == {"India", "England"}
    assert odi["teams"][0]["matches"] == 1
    all_international = rankings(db, full_members_only=False)
    assert "Scotland" in {row["name"] for row in all_international["teams"]}
    test = rankings(db, format="Test")
    assert {row["name"] for row in test["teams"]} == {"Pakistan", "New Zealand"}


def test_teams_with_only_expired_matches_have_an_empty_recent_rank(db):
    match(db, when="2024-01-01")
    data = rankings(db)
    assert data["teams"] == []
    assert data["total"] == 0
