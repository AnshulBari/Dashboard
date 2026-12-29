"""Real SQLite checks for rolling player totals and impact population scopes."""

from datetime import date
from uuid import uuid4, uuid5, NAMESPACE_DNS

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from setup import _create_sqlite_schema
from backend.models import entities  # noqa: F401 -- registers scorecard tables
from backend.utils.database import Base
from backend.routes.players import list_players
from backend.services import player_statistics as statistics


TODAY = date(2026, 12, 17)


def entity_id(name):
    return str(uuid5(NAMESPACE_DNS, f"crease-test-{name}"))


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
    # The local setup schema predates compact scorecards. Create the missing
    # production serving tables without replacing the original SQLite tables.
    Base.metadata.create_all(engine)
    monkeypatch.setattr(statistics, "date", FrozenDate)
    statistics.clear_population_cache()
    with Session(engine) as session:
        for name, kind in (("India", "national"), ("England", "national"),
                           ("Scotland", "national"), ("Chennai Super Kings", "franchise")):
            session.execute(text("""INSERT INTO teams (id, canonical_name, short_name, team_type)
                VALUES (:id, :name, :short, :kind)"""),
                {"id": entity_id(name), "name": name, "short": name[:3], "kind": kind})
        yield session
    statistics.clear_population_cache()
    engine.dispose()


def player(db, name="Batter", *, team="India", country="India"):
    pid = entity_id(name)
    db.execute(text("""INSERT INTO players (id, canonical_name, full_name, team_id, country, role)
        VALUES (:id, :name, :name, :team, :country, 'batsman')"""),
        {"id": pid, "name": name, "team": entity_id(team), "country": country})
    return pid


def match_innings(db, when, *, fmt="ODI", match_id=None, innings=1,
                  batting_team="India", is_live=False, result="win"):
    mid = match_id or str(uuid4())
    if not db.execute(text("SELECT 1 FROM matches WHERE id = :id"), {"id": mid}).scalar():
        db.execute(text("""INSERT INTO matches
            (id, match_date, format, team_a_id, team_b_id, is_live, result_type)
            VALUES (:id, :date, :format, :india, :england, :live, :result)"""),
            {"id": mid, "date": when, "format": fmt, "india": entity_id("India"),
             "england": entity_id("England"), "live": is_live, "result": result})
    iid = entity_id(f"{mid}-innings-{innings}")
    if not db.execute(text("SELECT 1 FROM innings WHERE id = :id"), {"id": iid}).scalar():
        db.execute(text("""INSERT INTO innings
            (id, match_id, innings_number, batting_team_id, bowling_team_id)
            VALUES (:id, :match, :number, :bat, :bowl)"""),
            {"id": iid, "match": mid, "number": innings, "bat": entity_id(batting_team),
             "bowl": entity_id("England" if batting_team == "India" else "India")})
    return mid, iid


def bat(db, pid, when="2026-12-01", *, runs=40, balls=40, not_out=False, **kwargs):
    mid, iid = match_innings(db, when, **kwargs)
    db.execute(text("""INSERT INTO match_batting_summary
        (id, match_id, innings_id, player_id, batting_team_id, runs, balls, is_not_out)
        VALUES (:id, :match, :innings, :player, :team, :runs, :balls, :not_out)"""),
        {"id": str(uuid4()), "match": mid, "innings": iid, "player": pid,
         "team": entity_id(kwargs.get("batting_team", "India")),
         "runs": runs, "balls": balls, "not_out": not_out})
    return mid


def bowl(db, pid, mid, when="2026-12-01", *, innings=2, wickets=2, balls=60, runs=40, fmt="ODI"):
    mid, iid = match_innings(db, when, fmt=fmt, match_id=mid,
                             innings=innings, batting_team="England")
    db.execute(text("""INSERT INTO match_bowling_summary
        (id, match_id, innings_id, player_id, bowling_team_id, wickets, balls_bowled, runs_conceded)
        VALUES (:id, :match, :innings, :player, :team, :wickets, :balls, :runs)"""),
        {"id": str(uuid4()), "match": mid, "innings": iid, "player": pid,
         "team": entity_id("India"), "wickets": wickets, "balls": balls, "runs": runs})


def population(db, scope="ODI", recent=True, full_members=True):
    return statistics.player_population(db, scope, recent, full_members,
                                        today=TODAY, use_cache=False)


def api_list(db, **changes):
    params = {"format": "ODI", "role": None, "country": None, "search": None,
              "sort_by": "impact_score", "sort_order": "desc", "limit": 50,
              "offset": 0, "full_members_only": True, "recent_only": True,
              "competition": None, "season": None, "db": db}
    params.update(changes)
    return list_players(**params)


@pytest.mark.parametrize("today,start", [
    (date(2026, 12, 17), "2025-06-17"),
    (date(2026, 8, 31), "2025-02-28"),
    (date(2025, 8, 31), "2024-02-29"),
    (date(2026, 3, 31), "2024-09-30"),
])
def test_exact_calendar_window_handles_month_end_and_leap_year(today, start):
    bounds = statistics.window_bounds(today)
    assert bounds == {"start": start, "end": today.isoformat(), "label": "Last 18 months"}


def test_recent_full_member_eligibility_uses_window_team_not_lifetime_affiliation(db):
    pid = player(db, "Changed National Team", team="India", country="India")
    db.execute(text("""INSERT INTO player_team_affiliations(id,player_id,team_id,format,is_current)
        VALUES(:id,:pid,:team,'ODI',true)"""), {"id": str(uuid4()), "pid": pid, "team": entity_id("India")})
    for when in ("2026-09-01", "2026-10-01", "2026-11-01"):
        bat(db, pid, when, batting_team="Scotland")
    row, = population(db, full_members=False)
    assert row["team_name"] == row["national_team"] == row["country"] == "Scotland"
    assert population(db, full_members=True) == []


def test_recent_totals_use_actual_not_outs_and_include_cutoff_and_today(db):
    pid = player(db)
    bat(db, pid, "2025-06-17", runs=60, balls=60, not_out=True)
    bat(db, pid, "2026-08-01", runs=40, balls=50)
    bat(db, pid, "2026-12-17", runs=20, balls=30)
    row, = population(db)
    assert row["id"] == pid
    assert (row["matches"], row["batting_innings"], row["not_outs"]) == (3, 3, 1)
    assert (row["runs"], row["balls_faced"], row["batting_average"]) == (120, 140, 60)
    assert row["strike_rate"] == 85.71
    assert row["window"]["start"] == "2025-06-17"


def lineup_table(db):
    from backend.services.career_records import clear_schema_cache
    db.execute(text('''CREATE TABLE scorecard_lineups(match_id TEXT,player_id TEXT,team_id TEXT,
        PRIMARY KEY(match_id,player_id))'''))
    clear_schema_cache()


def lineup(db,pid,mid,team='India',deliveries=1):
    db.execute(text('UPDATE matches SET total_deliveries=:balls WHERE id=:id'),{'id':mid,'balls':deliveries})
    db.execute(text('INSERT INTO scorecard_lineups VALUES(:mid,:pid,:team)'),
               {'mid':mid,'pid':pid,'team':entity_id(team)})


def test_verified_dnb_lineups_count_matches_once_without_inventing_batting_innings(db):
    lineup_table(db)
    pid=player(db,'Wicketkeeper');partner=player(db,'Opening Batter');alias=player(db,'Keeper Source Alias')
    db.execute(text("""INSERT INTO player_identity_links(alias_player_id,canonical_player_id,evidence,created_at)
        VALUES(:alias,:pid,'{}','2026-12-17')"""),{'alias':alias,'pid':pid})
    for when in ('2026-09-01','2026-10-01','2026-11-01'):
        mid=bat(db,pid,when,runs=40,balls=40,not_out=when=='2026-09-01')
        lineup(db,pid,mid)
    before,=population(db)
    dnb=bat(db,partner,'2026-12-01',runs=20,balls=10)
    lineup(db,alias,dnb)
    lineup(db,pid,dnb)  # two proven names for the same person are one appearance
    after=next(p for p in population(db) if p['id']==pid)
    assert (before['matches'],after['matches'])==(3,4)
    for field in ('batting_innings','runs','balls_faced','not_outs','batting_average','strike_rate','bowling_innings','wickets'):
        assert after[field]==before[field]
    selected,=statistics.player_population(db,'ODI',True,True,today=TODAY,use_cache=False,player_id=alias)
    assert selected['id']==pid and selected['matches']==4


@pytest.mark.parametrize('when,options,deliveries',[
    ('2025-06-16',{},1),('2026-12-18',{},1),('2026-12-01',{'is_live':True},1),
    ('2026-12-01',{'result':'scheduled'},1),('2026-12-01',{'result':'abandoned'},0),
])
def test_lineups_outside_the_window_or_without_completed_play_do_not_add_appearances(db,when,options,deliveries):
    lineup_table(db)
    pid=player(db,'Wicketkeeper')
    for played in ('2026-09-01','2026-10-01','2026-11-01'):
        lineup(db,pid,bat(db,pid,played))
    mid,_=match_innings(db,when,**options)
    lineup(db,pid,mid,deliveries=deliveries)
    row,=population(db)
    assert row['matches']==row['batting_innings']==3


def test_expired_future_live_unfinished_and_superover_cards_do_not_leak(db):
    pid = player(db)
    for when in ("2025-06-17", "2026-10-01", "2026-12-17"):
        bat(db, pid, when, runs=10, balls=20)
    for when, options in (
        ("2025-06-16", {}), ("2026-12-18", {}),
        ("2026-12-01", {"is_live": True}),
        ("2026-12-01", {"result": "scheduled"}),
        ("2026-12-01", {"innings": 3}),
    ):
        bat(db, pid, when, runs=999, balls=100, **options)
    row, = population(db)
    assert row["matches"] == 3
    assert row["runs"] == 30
    assert row["balls_faced"] == 60


def test_test_two_innings_count_separately_without_double_counting_matches(db):
    pid = player(db)
    for when in ("2026-08-01", "2026-09-01", "2026-10-01"):
        mid = bat(db, pid, when, fmt="Test", innings=1, runs=50, balls=100)
        bat(db, pid, when, fmt="Test", match_id=mid, innings=3, runs=20, balls=50)
        bowl(db, pid, mid, when, fmt="Test", innings=2, balls=120, wickets=3)
        bowl(db, pid, mid, when, fmt="Test", innings=4, balls=60, wickets=1)
        bat(db, pid, when, fmt="Test", match_id=mid, innings=5, runs=999, balls=999)
    row, = population(db, "Test")
    assert row["matches"] == 3
    assert (row["batting_innings"], row["bowling_innings"]) == (6, 6)
    assert (row["runs"], row["wickets"], row["balls_bowled"]) == (210, 12, 540)
    assert row["impact_details"]["sample_innings"] == 6


def test_eligibility_requires_three_actual_matches_not_three_test_innings(db):
    pid = player(db)
    for when in ("2026-08-01", "2026-09-01"):
        mid = bat(db, pid, when, fmt="Test", innings=1)
        bat(db, pid, when, fmt="Test", match_id=mid, innings=3)
    assert population(db, "Test") == []


def test_recent_population_does_not_depend_on_stale_form_or_recent_tables(db):
    pid = player(db)
    for _ in range(3):
        bat(db, pid)
    db.execute(text("DROP TABLE player_form"))
    db.execute(text("DROP TABLE player_recent_stats"))
    db.execute(text("DROP TABLE deliveries"))
    row, = population(db)
    assert row["runs"] == 120
    assert row["impact_score"] is not None
    assert row["impact_context"] == "recent"


def test_new_card_and_scorecard_correction_are_reflected_when_cache_bypassed(db):
    pid = player(db)
    for _ in range(3):
        bat(db, pid, runs=10)
    before, = population(db)
    mid = bat(db, pid, runs=60)
    inserted, = population(db)
    assert inserted["runs"] == 90
    assert inserted["matches"] == 4
    db.execute(text("UPDATE match_batting_summary SET runs = 100 WHERE match_id = :mid"), {"mid": mid})
    corrected, = population(db)
    assert corrected["runs"] == 130
    assert corrected["matches"] == 4
    assert corrected["impact_score"] > inserted["impact_score"] > before["impact_score"]


def test_national_summary_team_overrides_legacy_franchise_and_excludes_associates(db):
    national = player(db, "National", team="Chennai Super Kings", country=None)
    associate = player(db, "Associate", team="Scotland", country="Scotland")
    for _ in range(3):
        bat(db, national, batting_team="India")
        bat(db, associate, batting_team="Scotland")
    filtered = population(db)
    assert [row["id"] for row in filtered] == [national]
    assert filtered[0]["team_name"] == "India"
    assert {row["id"] for row in population(db, full_members=False)} == {national, associate}


def test_country_search_and_pagination_do_not_recalculate_a_players_cohort(db):
    for index in range(7):
        team = "India" if index < 4 else "England"
        pid = player(db, f"Roster {index}", team=team, country=team)
        for match_no in range(6):
            bat(db, pid, f"2026-11-{match_no + 1:02}", runs=20 + index * 8,
                balls=40, batting_team=team)
    baseline = {row["id"]: row["impact_score"] for row in api_list(db)["players"]}
    searched = api_list(db, search="Roster 0", country="India", limit=1)
    assert searched["total"] == 1
    assert searched["players"][0]["impact_score"] == baseline[entity_id("Roster 0")]
    country_page = api_list(db, country="England", offset=1, limit=1)
    assert country_page["total"] == 3
    assert len(country_page["players"]) == 1
    assert country_page["players"][0]["impact_score"] == baseline[country_page["players"][0]["id"]]


def test_career_and_recent_scores_have_distinct_scopes(db):
    pid = player(db)
    for _ in range(6):
        bat(db, pid, runs=15, balls=30)
    db.execute(text("""INSERT INTO player_batting_stats
        (id, player_id, format, period, matches, innings, not_outs, runs, balls_faced)
        VALUES (:id, :pid, 'ODI', 'career', 200, 190, 20, 10000, 10500)"""),
        {"id": str(uuid4()), "pid": pid})
    recent, = population(db)
    career, = population(db, recent=False)
    assert (recent["runs"], career["runs"]) == (90, 10000)
    assert recent["impact_score"] != career["impact_score"]
    assert recent["impact_context"] == "recent"
    assert career["impact_context"] == "career"
    assert career["impact_details"]["formats"][0]["recent_form_scope"] is None
    assert career["impact_details"]["model_version"] == "career-impact-v4"


def test_compact_list_preserves_statistics_order_and_metadata(db):
    for index in range(5):
        pid = player(db, f"Compact {index}")
        for _ in range(4):
            bat(db, pid, runs=20 + index * 10)
    full = api_list(db, limit=3, offset=1)
    compact = api_list(db, limit=3, offset=1, compact=True)
    assert {k: v for k, v in compact.items() if k != "players"} == {
        k: v for k, v in full.items() if k != "players"
    }
    for original, card in zip(full["players"], compact["players"], strict=True):
        assert {k: v for k, v in card.items() if k != "impact_details"} == {
            k: v for k, v in original.items() if k != "impact_details"
        }
        assert card["impact_details"]["description"] == original["impact_details"]["description"]
        assert "formats" not in card["impact_details"]
        assert "formats" in original["impact_details"]
    # A compact card request must not remove the explanation from future full reads.
    assert api_list(db, limit=3, offset=1) == full


def test_profile_selection_keeps_cohort_scores_and_isolates_cached_explanations(db):
    for index in range(4):
        pid = player(db, f"Selection {index}")
        for _ in range(3):
            bat(db, pid, runs=20 + index * 10)
    rows = statistics.player_population(db, "ODI", recent_only=True, today=TODAY)
    target = next(row for row in rows if row["name"] == "Selection 1")
    selected, = statistics.player_population(db, "ODI", recent_only=True,
        player_id=target["id"], today=TODAY)
    assert selected == target
    selected["impact_details"]["formats"].clear()
    selected_again, = statistics.player_population(db, "ODI", recent_only=True,
        player_id=target["id"], today=TODAY)
    assert selected_again == target
    compact = statistics.player_population(db, "ODI", recent_only=True,
        compact=True, today=TODAY)
    assert compact == [statistics.compact_player_record(row) for row in rows]
    compact[0]["window"]["label"] = "mutated client value"
    assert statistics.player_population(db, "ODI", recent_only=True, today=TODAY) == rows
    assert statistics.player_population(db, "ODI", recent_only=True,
        player_id="not-in-catalog", today=TODAY) == []
