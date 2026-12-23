"""Scheduled career refreshes must preserve trusted data on provider failures."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.routes import career_job
from backend.utils.database import Base
from data_pipeline.ingestion.career_summaries import save_snapshots, save_sync_identity, snapshot_rows
from data_pipeline.ingestion.scheduled_careers import _claim, _enqueue_completed_players, run_career_sync


def payload(source_id="25", *, checked=None, runs=300):
    result = {
        "source": "Cricbuzz", "source_player_id": source_id,
        "source_url": f"https://www.cricbuzz.com/profiles/{source_id}/sachin-tendulkar",
        "checked_at": (checked or datetime.now(timezone.utc)).isoformat(),
        "identity": {"name": "Sachin Tendulkar", "full_name": "Sachin Ramesh Tendulkar",
                     "country": "India", "date_of_birth": "April 24, 1973"},
        "formats": [{
            "format": "ODI", "scope": "international", "matches": 10,
            "last_match_date": datetime.now(timezone.utc).date().isoformat(),
            "batting": {"innings": 10, "not_outs": 1, "runs": runs, "balls_faced": 300,
                        "highest_score": 90, "fours": 30, "sixes": 2, "fifties": 2, "hundreds": 0},
            "bowling": {"innings": 4, "balls_bowled": 120, "runs_conceded": 100, "wickets": 5,
                        "maidens": 0, "best_bowling": "2/20", "four_wickets": 0, "five_wickets": 0},
            "missing_fields": [], "impact_ready": True,
        }],
    }
    stable = {key: value for key, value in result.items() if key != "checked_at"}
    result["fingerprint"] = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
    return result


class Provider:
    def __init__(self, result=None, error=None):
        self.result = result or payload()
        self.error = error
        self.calls = []

    def fetch(self, source_id, name):
        self.calls.append((source_id, name))
        if self.error:
            raise self.error
        return deepcopy(self.result)


class ICCProvider:
    def __init__(self, result, *, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def fetch(self, source_id):
        self.calls.append(source_id)
        if self.error:
            raise self.error
        return deepcopy(self.result)


@pytest.fixture
def database(tmp_path):
    url = f"sqlite:///{tmp_path / 'careers.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    yield url, engine
    engine.dispose()


def seed(engine, *, source_id="25", due=True, with_record=True):
    pid = str(uuid4())
    original = payload(source_id, checked=datetime.now(timezone.utc) - timedelta(days=2))
    evidence = {"method": "exact_name_country", "source_candidates": [source_id],
                "aliases": ["Sachin Tendulkar"], "country": "India"}
    with Session(engine) as db:
        db.execute(text("INSERT INTO players(id,canonical_name,country) VALUES (:id,'Sachin Tendulkar','India')"), {"id": pid})
        if with_record:
            save_snapshots(db, snapshot_rows(pid, original))
        save_sync_identity(db, pid, original, evidence, now=datetime.now(timezone.utc) - timedelta(days=2))
        if not due:
            db.execute(text("UPDATE career_sync_players SET next_check_at=:next WHERE player_id=:id"),
                       {"next": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), "id": pid})
        db.commit()
    return pid


def state(engine):
    with engine.connect() as db:
        return {
            "careers": [tuple(row) for row in db.execute(text("SELECT * FROM player_career_records ORDER BY player_id, format"))],
            "queue": [tuple(row) for row in db.execute(text("SELECT * FROM career_sync_players ORDER BY player_id"))],
        }


def test_endpoint_auth_limits_preview_and_database_error_are_safe(monkeypatch):
    app = FastAPI()
    app.include_router(career_job.router)
    client = TestClient(app)
    monkeypatch.setenv("SCORECARD_JOB_SECRET", "expected")
    monkeypatch.setenv("DATABASE_URL", "private-database-connection")
    calls = []

    def refresh(url, **kwargs):
        calls.append((url, kwargs))
        return {"checked": 2}

    monkeypatch.setattr(career_job, "run_career_sync", refresh)
    headers = {"Authorization": "Bearer expected"}
    path = "/career-summaries"
    assert client.post(path).status_code == 401
    assert client.post(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post(path + "?limit=51", headers=headers).status_code == 422
    assert calls == []
    assert client.post(path + "?dry_run=true&limit=3", headers=headers).json() == {
        "mode": "preview", "counts": {"checked": 2},
    }
    assert client.post(path, headers=headers).json()["mode"] == "apply"
    assert [item[1] for item in calls] == [{"apply": False, "limit": 3}, {"apply": True, "limit": 20}]

    def unavailable(*_args, **_kwargs):
        raise OperationalError("SELECT private", {}, RuntimeError("private-database-connection"))

    monkeypatch.setattr(career_job, "run_career_sync", unavailable)
    response = client.post(path, headers=headers)
    assert response.status_code == 503
    assert "private" not in response.text
    monkeypatch.delenv("DATABASE_URL")
    assert client.post(path, headers=headers).status_code == 503
    monkeypatch.delenv("SCORECARD_JOB_SECRET")
    assert client.post(path, headers=headers).status_code == 401


def test_preview_checks_source_without_claiming_or_writing(database):
    url, engine = database
    seed(engine)
    before = state(engine)
    source = Provider(payload(runs=301))
    result = run_career_sync(url, apply=False, provider=source)
    assert result["checked"] == 1 and result["records_written"] == 0
    assert len(source.calls) == 1
    assert state(engine) == before


def test_preview_applies_the_same_record_validation_as_a_write(database):
    url, engine = database
    seed(engine)
    before = state(engine)
    source = Provider()
    source.result["formats"][0]["batting"]["innings"] = 999
    result = run_career_sync(url, apply=False, provider=source)
    assert result["failed"] == 1 and result["checked"] == 0
    assert state(engine) == before


@pytest.mark.parametrize("override", [False, True])
def test_verified_icc_identity_uses_its_own_provider_and_supports_test_override(database, monkeypatch, override):
    url, engine = database
    seed(engine, source_id="2962")
    with Session(engine) as db:
        evidence = json.loads(db.execute(text("SELECT identity_evidence FROM career_sync_players")).scalar())
        evidence["source_provider"] = "ICC"
        db.execute(text("UPDATE career_sync_players SET identity_evidence=:evidence"), {"evidence": json.dumps(evidence)})
        db.commit()
    checked = []
    result = payload("2962", runs=301)
    result["source"] = "ICC"
    result["source_url"] = "https://www.icc-cricket.com/players/2962"

    class ICC:
        def fetch(self, source_id):
            checked.append(source_id)
            return deepcopy(result)

    class WrongProvider:
        def fetch(self, *_args):
            pytest.fail("ICC identity must not be sent to the Cricbuzz provider")

    monkeypatch.setattr("data_pipeline.ingestion.scheduled_careers.ICCCareerStatsProvider", lambda _client: ICC())
    monkeypatch.setattr("data_pipeline.ingestion.scheduled_careers.CareerStatsProvider", lambda _client: WrongProvider())
    injected = Provider(result) if override else None
    counts = run_career_sync(url, provider=injected)
    assert counts["checked"] == 1 and counts["failed"] == 0
    assert checked == ([] if override else ["2962"])
    if injected:
        assert injected.calls == [("2962", "Sachin Tendulkar")]
    with engine.connect() as db:
        assert db.execute(text("SELECT source FROM player_career_records")).scalar() == "ICC"


def mixed_sources(engine):
    from backend.providers.career_merge import merge_icc_fallback
    pid = seed(engine)
    primary = payload()
    ipl = deepcopy(primary["formats"][0])
    ipl.update(format="T20", scope="ipl")
    primary["formats"].append(ipl)
    official = payload("2962")
    official.update(source="ICC", source_url="https://www.icc-cricket.com/players/2962")
    official["identity"]["date_of_birth"] = "24/04/1973"
    official["formats"][0]["format"] = "Test"
    initial = merge_icc_fallback(primary, official, expected_icc_id="2962", expected_icc_identity=official["identity"])
    with Session(engine) as db:
        evidence = json.loads(db.execute(text("SELECT identity_evidence FROM career_sync_players WHERE player_id=:id"), {"id": pid}).scalar())
        evidence.update(fallback_icc_id="2962", fallback_icc_identity=deepcopy(official["identity"]))
        db.execute(text("UPDATE career_sync_players SET identity_evidence=:evidence WHERE player_id=:id"),
                   {"evidence": json.dumps(evidence), "id": pid})
        save_snapshots(db, snapshot_rows(pid, initial))
        db.commit()
    return pid, primary, official


def test_mixed_source_refresh_updates_icc_gap_and_keeps_cb_ipl_and_overlapping_formats(database):
    url, engine = database
    pid, primary, official = mixed_sources(engine)
    primary["formats"][0]["batting"]["runs"] = 301
    official["formats"][0]["batting"]["runs"] = 302
    overlap = deepcopy(official["formats"][0])
    overlap.update(format="ODI")
    overlap["batting"]["runs"] = 999
    official["formats"].append(overlap)
    source, icc = Provider(primary), ICCProvider(official)
    result = run_career_sync(url, provider=source, icc_provider=icc)
    assert result["checked"] == 1 and result["updated_players"] == 1
    assert len(source.calls) == 1 and icc.calls == ["2962"]
    with engine.connect() as db:
        rows = {row["format"]: dict(row) for row in db.execute(text("SELECT * FROM player_career_records")).mappings()}
        queue_row = db.execute(text("SELECT * FROM career_sync_players")).mappings().one()
    assert (rows["ODI"]["source"], rows["ODI"]["runs"]) == ("Cricbuzz", 301)
    assert (rows["Test"]["source"], rows["Test"]["runs"], rows["Test"]["source_player_id"]) == ("ICC", 302, "2962")
    assert rows["Test"]["source_url"] == "https://www.icc-cricket.com/players/2962"
    assert (rows["T20"]["source"], rows["T20"]["runs"]) == ("Cricbuzz", 300)
    assert queue_row["source_player_id"] == "25"
    assert json.loads(queue_row["identity_evidence"])["fallback_icc_id"] == "2962"
    with Session(engine) as db:
        db.execute(text("UPDATE career_sync_players SET next_check_at=:due WHERE player_id=:id"),
                   {"due": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), "id": pid})
        db.commit()
    assert run_career_sync(url, provider=source, icc_provider=icc)["updated_players"] == 0


def test_unavailable_cb_uses_only_reviewed_icc_records_and_retains_queue_identity(database):
    url, engine = database
    _, _, official = mixed_sources(engine)
    official["formats"][0]["batting"]["runs"] = 302
    result = run_career_sync(url, provider=Provider(error=ValueError("published tables unavailable")),
                             icc_provider=ICCProvider(official))
    assert result["checked"] == 1 and result["failed"] == 0
    with engine.connect() as db:
        rows = {row["format"]: dict(row) for row in db.execute(text("SELECT * FROM player_career_records")).mappings()}
        assert db.execute(text("SELECT source_player_id FROM career_sync_players")).scalar() == "25"
    assert (rows["Test"]["source"], rows["Test"]["source_player_id"], rows["Test"]["runs"]) == ("ICC", "2962", 302)
    # Unavailable primary data cannot erase its previously verified IPL career.
    assert (rows["T20"]["source"], rows["T20"]["runs"]) == ("Cricbuzz", 300)


@pytest.mark.parametrize("failure", ["birth_date", "name", "rate_limit"])
def test_bad_icc_fallback_preserves_entire_previously_verified_career(database, failure):
    url, engine = database
    _, primary, official = mixed_sources(engine)
    before = state(engine)["careers"]
    primary["formats"][0]["batting"]["runs"] += 1
    error = None
    if failure == "birth_date":
        official["identity"]["date_of_birth"] = "24/04/1974"
    elif failure == "name":
        official["identity"].update(name="Different Player", full_name="Another Different Player")
    else:
        response = httpx.Response(429, request=httpx.Request("GET", "https://public-source.example/profile"))
        error = httpx.HTTPStatusError("source paused", request=response.request, response=response)
    result = run_career_sync(url, provider=Provider(primary), icc_provider=ICCProvider(official, error=error))
    assert result["failed"] == 1 and result["records_written"] == 0
    assert result["source_paused"] is (failure == "rate_limit")
    assert state(engine)["careers"] == before


def test_success_updates_career_then_reschedules_and_does_not_refetch(database, monkeypatch):
    url, engine = database
    seed(engine)
    source = Provider(payload(runs=301))
    invalidations = []
    monkeypatch.setattr("data_pipeline.ingestion.scheduled_careers.clear_population_cache", lambda: invalidations.append(True))
    result = run_career_sync(url, provider=source)
    assert result["updated_players"] == 1 and result["records_written"] == 1
    with engine.connect() as db:
        assert db.execute(text("SELECT runs FROM player_career_records")).scalar() == 301
        next_check, attempts, error = db.execute(text("SELECT next_check_at, attempts, last_error FROM career_sync_players")).one()
    assert datetime.fromisoformat(next_check) > datetime.now(timezone.utc) + timedelta(hours=23)
    assert attempts == 0 and error is None
    assert invalidations == [True]
    assert run_career_sync(url, provider=source)["checked"] == 0
    assert len(source.calls) == 1


def test_unchanged_check_preserves_data_revision_and_does_not_flush_cache(database, monkeypatch):
    url, engine = database
    seed(engine)
    before = state(engine)["careers"][0]
    invalidations = []
    monkeypatch.setattr("data_pipeline.ingestion.scheduled_careers.clear_population_cache", lambda: invalidations.append(True))
    result = run_career_sync(url, provider=Provider())
    assert result["checked"] == 1 and result["updated_players"] == 0
    with engine.connect() as db:
        row = db.execute(text("SELECT * FROM player_career_records")).mappings().one()
    # Source check freshness advances, but an unchanged career does not evict
    # all historical edge/client caches through a new catalog revision.
    assert row["source_checked_at"] != before[8]
    assert row["data_updated_at"] == before[9]
    assert invalidations == []


@pytest.mark.parametrize("failure", ["identity", "network", "invalid_counts"])
def test_failures_keep_verified_career_and_back_off(database, failure):
    url, engine = database
    seed(engine)
    before = state(engine)["careers"]
    source = Provider(payload(runs=301))
    if failure == "identity":
        source.result["identity"]["country"] = "England"
    elif failure == "invalid_counts":
        source.result["formats"][0]["batting"]["innings"] = 999
    else:
        source.error = httpx.ReadTimeout("public source timed out")
    result = run_career_sync(url, provider=source)
    assert result["failed"] == 1 and result["records_written"] == 0
    assert state(engine)["careers"] == before
    with engine.connect() as db:
        attempts, next_check, error = db.execute(text("SELECT attempts, next_check_at, last_error FROM career_sync_players")).one()
    assert attempts == 1 and error
    assert datetime.fromisoformat(next_check) > datetime.now(timezone.utc) + timedelta(hours=1, minutes=59)


@pytest.mark.parametrize("status", [403, 429])
def test_access_denial_stops_the_batch_and_preserves_other_careers(database, status):
    url, engine = database
    for number in range(6):
        seed(engine, source_id=str(25 + number))
    before = state(engine)["careers"]
    response = httpx.Response(status, request=httpx.Request("GET", "https://public-source.example/profile"))
    source = Provider(error=httpx.HTTPStatusError("source paused", request=response.request, response=response))
    result = run_career_sync(url, provider=source)
    assert result["source_paused"] is True
    assert result["failed"] == 1 and result["deferred"] == 5
    assert len(source.calls) == 1
    assert state(engine)["careers"] == before


def test_time_budget_defers_without_fetching_or_replacing_data(database):
    url, engine = database
    seed(engine)
    before = state(engine)["careers"]
    source = Provider()
    result = run_career_sync(url, provider=source, max_seconds=0)
    assert result["deferred"] == 1 and result["failed"] == 0
    assert source.calls == []
    assert state(engine)["careers"] == before


def test_claims_are_bounded_and_prevent_overlapping_batches(database):
    _, engine = database
    for number in range(3):
        seed(engine, source_id=str(number + 25))
    now = datetime.now(timezone.utc)
    with Session(engine) as first, Session(engine) as second:
        first_batch = _claim(first, 2, now, True)
        second_batch = _claim(second, 2, now, True)
        assert len(first_batch) == 2 and len(second_batch) == 1
        assert not ({row["player_id"] for row in first_batch} & {row["player_id"] for row in second_batch})


def test_recent_scorecards_enqueue_batters_and_bowling_only_players_with_backoff(database):
    _, engine = database
    now = datetime.now(timezone.utc)
    selected = []
    rejected = []
    with Session(engine) as db:
        for scope, days_ago, result_type, is_live, backoff, checked_hours in [
            ("batting", 1, "win", False, 0, 2),
            ("bowling", 0, "draw", False, 0, 2),
            ("bowling", 4, "win", False, 0, 2),
            ("batting", -1, "win", False, 0, 2),
            ("batting", 0, "win", True, 0, 2),
            ("batting", 0, "scheduled", False, 0, 2),
            ("batting", 0, "win", False, 1, 2),
            ("batting", 0, "win", False, 0, .5),
        ]:
            pid = seed(engine, due=False)
            match_id = str(uuid4())
            db.execute(text("UPDATE career_sync_players SET last_checked_at=:checked, last_match_date=:last, attempts=:attempts WHERE player_id=:id"),
                       {"checked": (now - timedelta(hours=checked_hours)).isoformat(), "last": (now.date() - timedelta(days=30)).isoformat(),
                        "attempts": backoff, "id": pid})
            db.execute(text("INSERT INTO matches(id,match_date,format,is_live,result_type) VALUES (:id,:date,'ODI',:live,:result)"),
                       {"id": match_id, "date": (now.date() - timedelta(days=days_ago)).isoformat(), "live": is_live, "result": result_type})
            table = f"match_{scope}_summary"
            team_field = "batting_team_id" if scope == "batting" else "bowling_team_id"
            db.execute(text(f"INSERT INTO {table}(id,match_id,innings_id,player_id,{team_field}) VALUES (:id,:match,:innings,:pid,:team)"),
                       {"id": str(uuid4()), "match": match_id, "innings": str(uuid4()), "pid": pid, "team": str(uuid4())})
            (selected if len(selected) < 2 else rejected).append(pid)
            db.commit()
        _enqueue_completed_players(db, now)
        due = set(db.execute(text("SELECT player_id FROM career_sync_players WHERE next_check_at <= :now"), {"now": now.isoformat()}).scalars())
    assert due == set(selected)
    assert not due & set(rejected)
