"""Read-only, identity-aware edition statistics from compact scorecards.

Unlinked editions retain the indexed aggregate path. Reviewed aliases are
combined from individual innings, never by adding overlapping career/edition
totals. Original summaries and source identities remain unchanged.
"""

from sqlalchemy import text

from backend.services.career_records import metadata_available
from backend.services.player_identity import identity_ctes
from backend.services.match_classification import classification_available, official_match_clause


_FIELDS = (
    "season_id", "player_id", "matches", "batting_innings", "not_outs", "runs",
    "balls_faced", "fours", "sixes", "highest_score", "fifties", "hundreds",
    "bowling_innings", "balls_bowled", "runs_conceded", "wickets", "maidens",
    "best_wickets", "best_runs",
)


def season_player_source(db, season_id: str) -> tuple[str, str]:
    """Return optional CTEs and a relation with the season_player_stats shape.

Only explicitly reviewed links participate. An imported aggregate with no raw
innings cannot be safely added to another aggregate: in that exceptional case
retain the largest single edition record, favouring the canonical owner on a
tie. Unrelated reference-only records are preserved verbatim.
    """
    if not metadata_available(db, "identity_links", "alias_player_id"):
        return "", "season_player_stats"
    identities = identity_ctes(db)
    linked = db.execute(text(f"""WITH {identities}, participants AS (
        SELECT player_id FROM season_player_stats WHERE season_id=:season_id
        UNION SELECT b.player_id FROM match_batting_summary b
          JOIN matches m ON m.id=b.match_id WHERE m.season_id=:season_id
        UNION SELECT b.player_id FROM match_bowling_summary b
          JOIN matches m ON m.id=b.match_id WHERE m.season_id=:season_id
    ) SELECT 1 FROM reviewed_player_links l JOIN participants p ON p.player_id=l.alias_player_id
      LIMIT 1"""), {"season_id": season_id}).first()
    classified = (db.execute(text("""SELECT 1 FROM match_classification_reviews mc JOIN matches m ON m.id=mc.match_id
        WHERE m.season_id=:season_id LIMIT 1"""), {"season_id": season_id}).first() if classification_available(db) else None)
    if not linked and not classified:
        return "", "season_player_stats"

    def complete(column):
        return f"CASE WHEN COUNT({column})=COUNT(*) THEN SUM({column}) END"

    # A linked player can have distinct innings under either ID, and the same
    # imported innings under both. Choose the canonical original once, then sum.
    ctes = f"""{identities}, canonical_season_participants AS (
        SELECT player_id FROM season_player_stats WHERE season_id=:season_id
        UNION SELECT b.player_id FROM match_batting_summary b
          JOIN matches m ON m.id=b.match_id WHERE m.season_id=:season_id
        UNION SELECT b.player_id FROM match_bowling_summary b
          JOIN matches m ON m.id=b.match_id WHERE m.season_id=:season_id
    ), linked_season_players AS (
        SELECT DISTINCT l.canonical_player_id AS player_id FROM reviewed_player_links l
        JOIN canonical_season_participants p ON p.player_id=l.alias_player_id
        UNION SELECT im.canonical_player_id FROM canonical_season_participants p
        JOIN player_identity_map im ON im.player_id=p.player_id
        WHERE {1 if classified else 0}=1
    ), canonical_season_matches AS (
        SELECT m.id, m.format FROM matches m WHERE m.season_id=:season_id
          AND match_date <= CURRENT_DATE AND COALESCE(is_live,false)=false
          AND result_type IN ('win','tie','draw','no_result','abandoned')
          {official_match_clause(db, 'm')}
    ), canonical_bat_candidates AS (
        SELECT im.canonical_player_id AS player_id,b.match_id,b.innings_id,
          b.runs,b.balls,b.fours,b.sixes,b.is_not_out,
          ROW_NUMBER() OVER (PARTITION BY im.canonical_player_id,b.match_id,b.innings_id
            ORDER BY CASE WHEN b.player_id=im.canonical_player_id THEN 0 ELSE 1 END,b.id) AS identity_position
        FROM match_batting_summary b
        JOIN canonical_season_matches m ON m.id=b.match_id
        JOIN innings i ON i.id=b.innings_id
        JOIN player_identity_map im ON im.player_id=b.player_id
        JOIN linked_season_players l ON l.player_id=im.canonical_player_id
        WHERE i.innings_number <= CASE WHEN m.format='Test' THEN 4 ELSE 2 END
    ), canonical_bat_cards AS (
        SELECT * FROM canonical_bat_candidates WHERE identity_position=1
    ), canonical_bowl_candidates AS (
        SELECT im.canonical_player_id AS player_id,b.match_id,b.innings_id,
          b.wickets,b.balls_bowled,b.runs_conceded,b.maidens,
          ROW_NUMBER() OVER (PARTITION BY im.canonical_player_id,b.match_id,b.innings_id
            ORDER BY CASE WHEN b.player_id=im.canonical_player_id THEN 0 ELSE 1 END,b.id) AS identity_position
        FROM match_bowling_summary b
        JOIN canonical_season_matches m ON m.id=b.match_id
        JOIN innings i ON i.id=b.innings_id
        JOIN player_identity_map im ON im.player_id=b.player_id
        JOIN linked_season_players l ON l.player_id=im.canonical_player_id
        WHERE i.innings_number <= CASE WHEN m.format='Test' THEN 4 ELSE 2 END
          AND b.balls_bowled>0
    ), canonical_bowl_cards AS (
        SELECT * FROM canonical_bowl_candidates WHERE identity_position=1
    ), canonical_season_bat AS (
        SELECT player_id, COUNT(*) AS batting_innings,
          CASE WHEN COUNT(is_not_out)=COUNT(*) THEN SUM(CASE WHEN is_not_out THEN 1 ELSE 0 END) END AS not_outs,
          {complete('runs')} AS runs, {complete('balls')} AS balls_faced,
          {complete('fours')} AS fours, {complete('sixes')} AS sixes,
          MAX(runs) AS highest_score,
          CASE WHEN COUNT(runs)=COUNT(*) THEN SUM(CASE WHEN runs>=50 AND runs<100 THEN 1 ELSE 0 END) END AS fifties,
          CASE WHEN COUNT(runs)=COUNT(*) THEN SUM(CASE WHEN runs>=100 THEN 1 ELSE 0 END) END AS hundreds
        FROM canonical_bat_cards GROUP BY player_id
    ), canonical_season_bowl AS (
        SELECT player_id, COUNT(*) AS bowling_innings,
          {complete('balls_bowled')} AS balls_bowled,
          {complete('runs_conceded')} AS runs_conceded,
          {complete('wickets')} AS wickets, {complete('maidens')} AS maidens
        FROM canonical_bowl_cards GROUP BY player_id
    ), canonical_season_best AS (
        SELECT player_id,wickets,runs_conceded,
          ROW_NUMBER() OVER (PARTITION BY player_id ORDER BY CASE WHEN wickets IS NULL THEN 1 ELSE 0 END,wickets DESC,
            CASE WHEN runs_conceded IS NULL THEN 1 ELSE 0 END,runs_conceded,match_id,innings_id) AS best_position
        FROM canonical_bowl_cards
    ), canonical_season_appearances AS (
        SELECT player_id,match_id FROM canonical_bat_cards
        UNION SELECT player_id,match_id FROM canonical_bowl_cards
    ), canonical_season_activity AS (
        SELECT player_id,COUNT(*) AS matches FROM canonical_season_appearances GROUP BY player_id
    ), canonical_season_rebuilt AS (
        SELECT (SELECT id FROM seasons WHERE id=:season_id) AS season_id,a.player_id,a.matches,
          COALESCE(b.batting_innings,0) AS batting_innings,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.not_outs END AS not_outs,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.runs END AS runs,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.balls_faced END AS balls_faced,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.fours END AS fours,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.sixes END AS sixes,
          b.highest_score,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.fifties END AS fifties,
          CASE WHEN b.player_id IS NULL THEN 0 ELSE b.hundreds END AS hundreds,
          COALESCE(w.bowling_innings,0) AS bowling_innings,
          CASE WHEN w.player_id IS NULL THEN 0 ELSE w.balls_bowled END AS balls_bowled,
          CASE WHEN w.player_id IS NULL THEN 0 ELSE w.runs_conceded END AS runs_conceded,
          CASE WHEN w.player_id IS NULL THEN 0 ELSE w.wickets END AS wickets,
          CASE WHEN w.player_id IS NULL THEN 0 ELSE w.maidens END AS maidens,
          best.wickets AS best_wickets,best.runs_conceded AS best_runs
        FROM canonical_season_activity a
        LEFT JOIN canonical_season_bat b ON b.player_id=a.player_id
        LEFT JOIN canonical_season_bowl w ON w.player_id=a.player_id
        LEFT JOIN canonical_season_best best ON best.player_id=a.player_id AND best.best_position=1
    ), canonical_season_fallback AS (
        SELECT s.*,im.canonical_player_id,
          ROW_NUMBER() OVER (PARTITION BY im.canonical_player_id ORDER BY
            COALESCE(s.matches,0) DESC,COALESCE(s.batting_innings,0)+COALESCE(s.bowling_innings,0) DESC,
            CASE WHEN s.player_id=im.canonical_player_id THEN 0 ELSE 1 END,s.player_id) AS fallback_position
        FROM season_player_stats s JOIN player_identity_map im ON im.player_id=s.player_id
        JOIN linked_season_players l ON l.player_id=im.canonical_player_id
        WHERE s.season_id=:season_id
          AND {0 if classified else 1}=1
          AND NOT EXISTS (SELECT 1 FROM canonical_season_activity a WHERE a.player_id=im.canonical_player_id)
    ), canonical_season_stats AS (
        SELECT {','.join('s.' + field for field in _FIELDS)} FROM season_player_stats s
        WHERE s.season_id=:season_id
          AND NOT EXISTS (SELECT 1 FROM linked_season_players l JOIN player_identity_map im
            ON im.canonical_player_id=l.player_id WHERE im.player_id=s.player_id)
        UNION ALL SELECT {','.join(_FIELDS)} FROM canonical_season_rebuilt
        UNION ALL SELECT {','.join('canonical_player_id' if field == 'player_id' else field for field in _FIELDS)}
          FROM canonical_season_fallback WHERE fallback_position=1
    )"""
    return ctes, "canonical_season_stats"
