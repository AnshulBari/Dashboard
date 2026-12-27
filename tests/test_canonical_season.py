"""Reviewed aliases share one edition entry without double-counted innings."""

from uuid import uuid4

from sqlalchemy import text

from backend.routes.players import _competition_season_players
from backend.services.canonical_season import season_player_source
from backend.services.career_records import clear_schema_cache
from backend.services import tournaments
from test_tournament_player_teams import db, card, edition, player  # noqa: F401


def _summary(db, sid, pid, matches=2, runs=200):
    db.execute(text("""INSERT INTO season_player_stats
        (season_id,player_id,matches,batting_innings,not_outs,runs,balls_faced,
         fours,sixes,highest_score,fifties,hundreds,bowling_innings,balls_bowled,
         runs_conceded,wickets,maidens,best_wickets,best_runs)
        VALUES(:sid,:pid,:matches,:matches,1,:runs,160,20,6,120,1,1,
          :matches,120,70,8,3,5,30)"""),
        {"sid": sid, "pid": pid, "matches": matches, "runs": runs})


def _link(db, alias, canonical):
    db.execute(text("""INSERT INTO player_identity_links
        (alias_player_id,canonical_player_id,evidence,created_at)
        VALUES(:alias,:canonical,'{}','2026-12-26')"""), {"alias": alias, "canonical": canonical})
    clear_schema_cache()


def _linked_cards(db, *, ipl=False):
    cid, sid = edition(db, "Indian Premier League" if ipl else "Alias Championship",
                       "2025", "T20" if ipl else "ODI")
    owner = player(db, "Gautam Gambhir")
    alias = player(db, "G Gambhir")
    team, fmt = ("Mumbai Indians", "T20") if ipl else ("India", "ODI")
    first = card(db, owner, cid, sid, team, fmt=fmt, when="2025-04-01")
    second = card(db, alias, cid, sid, team, fmt=fmt, when="2025-04-02")
    db.execute(text("""UPDATE match_batting_summary SET fours=8,sixes=2
        WHERE player_id=:pid"""), {"pid": owner})
    db.execute(text("""UPDATE match_batting_summary SET runs=120,balls=90,
        fours=12,sixes=4,is_not_out=true WHERE player_id=:pid"""), {"pid": alias})
    card(db, owner, cid, sid, team, fmt=fmt, kind="bowling", number=2,
         match_id=first, when="2025-04-01")
    card(db, alias, cid, sid, team, fmt=fmt, kind="bowling", number=2,
         match_id=second, when="2025-04-02")
    db.execute(text("UPDATE match_bowling_summary SET maidens=1 WHERE player_id=:pid"), {"pid": owner})
    db.execute(text("""UPDATE match_bowling_summary SET wickets=5,runs_conceded=30,
        maidens=2 WHERE player_id=:pid"""), {"pid": alias})
    # A reimported first innings exists under both IDs. It must count once.
    db.execute(text("""INSERT INTO match_batting_summary
        (id,match_id,innings_id,player_id,batting_team_id,runs,balls,fours,sixes,is_not_out)
        SELECT :id,match_id,innings_id,:alias,batting_team_id,runs,balls,fours,sixes,is_not_out
        FROM match_batting_summary WHERE player_id=:owner"""),
        {"id": str(uuid4()), "alias": alias, "owner": owner})
    db.execute(text("""INSERT INTO match_bowling_summary
        (id,match_id,innings_id,player_id,bowling_team_id,wickets,balls_bowled,runs_conceded,maidens)
        SELECT :id,match_id,innings_id,:alias,bowling_team_id,wickets,balls_bowled,runs_conceded,maidens
        FROM match_bowling_summary WHERE player_id=:owner"""),
        {"id": str(uuid4()), "alias": alias, "owner": owner})
    _summary(db, sid, owner, 1, 80)
    _summary(db, sid, alias)
    _link(db, alias, owner)
    return cid, sid, owner, alias


def test_tournament_combines_split_innings_and_deduplicates_overlapping_aliases(db):
    cid, sid, owner, alias = _linked_cards(db)
    result = tournaments.tournament_dashboard(db, cid, sid)
    assert len(result["top_batters"]) == len(result["top_bowlers"]) == 1
    bat, bowl = result["top_batters"][0], result["top_bowlers"][0]
    assert (bat["id"], bat["matches"], bat["innings"], bat["runs"]) == (owner, 2, 2, 200)
    assert (bat["not_outs"], bat["balls_faced"], bat["average"], bat["strike_rate"]) == (1, 160, 200, 125)
    assert (bat["fours"], bat["sixes"], bat["highest_score"], bat["fifties"], bat["hundreds"]) == (20, 6, 120, 1, 1)
    assert (bowl["id"], bowl["wickets"], bowl["balls_bowled"], bowl["runs_conceded"]) == (owner, 8, 120, 70)
    assert (bowl["maidens"], bowl["best_wickets"], bowl["best_runs"]) == (3, 5, 30)
    assert (bowl["average"], bowl["economy"]) == (8.75, 3.5)
    assert bat["team_name"] == bowl["team_name"] == "India"
    assert bat["country"] == "India"
    # Read-only resolution preserves the two source aggregates and all six cards.
    assert db.execute(text("SELECT COUNT(*) FROM season_player_stats WHERE season_id=:sid"), {"sid": sid}).scalar() == 2
    assert db.execute(text("SELECT COUNT(*) FROM match_batting_summary")).scalar() == 3
    assert db.execute(text("SELECT COUNT(*) FROM match_bowling_summary")).scalar() == 3


def test_reviewed_fixtures_never_return_through_stored_edition_fallback(db):
    cid, sid, owner, alias = _linked_cards(db)
    for mid in db.execute(text("SELECT id FROM matches WHERE season_id=:sid"), {"sid": sid}).scalars().all():
        db.execute(text("""INSERT INTO match_classification_reviews(match_id,reason,scope,evidence,reviewed_at)
            VALUES (:id,'Non-international fixture','unofficial_t20','{}','2026-12-27')"""), {"id": mid})
    clear_schema_cache()
    result = tournaments.tournament_dashboard(db, cid, sid)
    assert result["overview"]["matches"] == 0
    assert result["top_batters"] == result["top_bowlers"] == result["teams"] == result["matches"] == []
    assert db.execute(text("SELECT COUNT(*) FROM season_player_stats")).scalar() == 2
    assert db.execute(text("SELECT COUNT(*) FROM match_batting_summary")).scalar() == 3


def test_ipl_list_uses_canonical_season_totals_and_that_editions_franchise(db):
    _, sid, owner, alias = _linked_cards(db, ipl=True)
    result = _competition_season_players(db, "IPL", "2025", "wickets", "desc", 20, 0)
    assert result["total"] == 1
    row = result["players"][0]
    assert (row["id"], row["name"], row["career_runs"], row["career_wickets"]) == (owner, "Gautam Gambhir", 200, 8)
    assert (row["matches"], row["batting_innings"], row["bowling_innings"]) == (2, 2, 2)
    assert (row["batting_average"], row["strike_rate"], row["bowling_average"], row["economy"]) == (200, 125, 8.75, 3.5)
    assert row["team_name"] == "Mumbai Indians"
    assert row["impact_context"] == "season"
    assert db.execute(text("SELECT canonical_name FROM players WHERE id=:pid"), {"pid": alias}).scalar() == "G Gambhir"


def test_unrelated_reference_aggregate_survives_linked_edition_and_empty_editions_stay_fast(db):
    cid, sid, owner, _ = _linked_cards(db)
    unlinked = player(db, "Unlinked reference batter")
    _summary(db, sid, unlinked, 9, 600)
    result = tournaments.tournament_dashboard(db, cid, sid)
    assert [(row["id"], row["runs"]) for row in result["top_batters"]] == [(unlinked, 600), (owner, 200)]
    _, other = edition(db, "Unlinked Championship", "2025", "ODI")
    _summary(db, other, unlinked, 9, 600)
    assert season_player_source(db, other) == ("", "season_player_stats")


def test_missing_historical_ball_counts_remain_unknown_after_linking(db):
    _, sid, owner, alias = _linked_cards(db)
    db.execute(text("UPDATE match_batting_summary SET balls=NULL WHERE player_id=:alias AND runs=120"), {"alias": alias})
    ctes, source = season_player_source(db, sid)
    row = db.execute(text(f"WITH {ctes} SELECT * FROM {source} WHERE player_id=:pid"),
                     {"season_id": sid, "pid": owner}).mappings().one()
    assert row["runs"] == 200 and row["balls_faced"] is None


def test_reference_leader_alias_resolves_to_canonical_uuid_with_national_team(db):
    cid, sid = edition(db)
    owner, alias = player(db, "Rohit Sharma"), player(db, "RG Sharma")
    card(db, alias, cid, sid, team="India")
    _link(db, alias, owner)
    reference = {"batting": [["RG Sharma", 9, 9, 1, 648, "140", 659, 67, 14, 1, 5]]}
    rows = tournaments._official_player_rows(db, reference, "batting", tournaments._season_player_teams(db, sid))
    assert len(rows) == 1
    assert (rows[0]["id"], rows[0]["runs"], rows[0]["team_name"]) == (owner, 648, "India")


def test_no_raw_cards_retains_one_summary_instead_of_adding_overlapping_totals(db):
    _, sid = edition(db, "Summary-only Championship", "2025", "ODI")
    owner, alias = player(db, "Gautam Gambhir"), player(db, "G Gambhir")
    _summary(db, sid, owner, 2, 200)
    _summary(db, sid, alias, 2, 200)
    _link(db, alias, owner)
    ctes, source = season_player_source(db, sid)
    rows = db.execute(text(f"WITH {ctes} SELECT * FROM {source}"), {"season_id": sid}).mappings().all()
    assert len(rows) == 1 and rows[0]["player_id"] == owner and rows[0]["runs"] == 200


def test_official_reference_cannot_reintroduce_a_held_identity(db):
    _, sid = edition(db)
    held = player(db, "RG Sharma")
    db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
        VALUES(:pid,'Conflicting namesakes','{}','2026-12-26')"""), {"pid": held})
    clear_schema_cache()
    reference = {"batting": [["RG Sharma", 9, 9, 1, 648, "140", 659, 67, 14, 1, 5]]}
    assert tournaments._official_player_rows(db, reference, "batting", {}) == []
