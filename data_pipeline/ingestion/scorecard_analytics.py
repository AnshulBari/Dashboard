"""Refresh public aggregates from compact completed scorecards, without deliveries.

The caller owns the transaction. Refresh once per imported batch so format-local
Impact percentile ranks are consistent and corrections replace old contributions.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from math import isfinite
from uuid import uuid4

from data_pipeline.ingestion.scorecard_scope import (
    eligible_player_clause, official_match_clause, rolling_window_start, table_available,
)


ANALYTICS_VERSION = 2
_COMPLETED = "COALESCE(m.is_live, false) = false AND m.match_date <= :today AND m.result_type IN ('win', 'tie', 'draw', 'no_result', 'abandoned')"
_REGULATION = "(m.format = 'Test' OR i.innings_number <= 2)"


def _bulk_upsert(db, table, columns, rows, conflict):
    """Bound round trips on Postgres while keeping the SQLite adapter contract."""
    rows = list(rows)
    if not rows:
        return
    updates = ', '.join(f'{column} = excluded.{column}' for column in columns if column not in conflict and column != 'id')
    for start in range(0, len(rows), 50):
        batch = rows[start:start + 50]
        markers = ', '.join('(' + ', '.join('?' for _ in columns) + ')' for _ in batch)
        db.execute(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES {markers} "
            f"ON CONFLICT ({', '.join(conflict)}) DO UPDATE SET {updates}",
            tuple(value for row in batch for value in row),
        )


def _rows(db, sql, params):
    result = db.execute(sql, params)
    columns = [column[0] for column in result.description]
    return [dict(zip(columns, row)) for row in result.fetchall()]


def _refresh_recent(db, match_format, today):
    params = {'format': match_format, 'today': today.isoformat(), 'cutoff': rolling_window_start(today).isoformat()}
    completed = _COMPLETED + official_match_clause(db)
    db.execute('DELETE FROM player_recent_stats WHERE format = :format', params)
    db.execute(f"""
        INSERT INTO player_recent_stats
        (player_id, format, window_start, last_match_date, matches, batting_innings,
         runs, balls_faced, bowling_innings, wickets, balls_bowled, runs_conceded)
        WITH eligible AS (
            SELECT m.id, m.match_date, m.format FROM matches m
            WHERE m.format = :format AND {completed} AND m.match_date >= :cutoff
        ), batting AS (
            SELECT s.player_id, COUNT(*) AS innings, SUM(s.runs) AS runs, SUM(s.balls) AS balls
            FROM match_batting_summary s JOIN innings i ON i.id = s.innings_id
            JOIN eligible m ON m.id = s.match_id WHERE {_REGULATION} GROUP BY s.player_id
        ), bowling AS (
            SELECT s.player_id, COUNT(*) AS innings, SUM(s.wickets) AS wickets,
                   SUM(s.balls_bowled) AS balls, SUM(s.runs_conceded) AS runs
            FROM match_bowling_summary s JOIN innings i ON i.id = s.innings_id
            JOIN eligible m ON m.id = s.match_id WHERE {_REGULATION} GROUP BY s.player_id
        ), appearances AS (
            SELECT s.player_id, m.id, m.match_date FROM match_batting_summary s JOIN eligible m ON m.id = s.match_id
            UNION SELECT s.player_id, m.id, m.match_date FROM match_bowling_summary s JOIN eligible m ON m.id = s.match_id
            UNION SELECT s.player_id, m.id, m.match_date FROM scorecard_lineups s JOIN eligible m ON m.id = s.match_id
              JOIN matches played ON played.id = m.id WHERE played.total_deliveries > 0
        ), activity AS (
            SELECT player_id, COUNT(DISTINCT id) AS matches, MAX(match_date) AS last_date
            FROM appearances GROUP BY player_id
        )
        SELECT a.player_id, :format, :cutoff, a.last_date, a.matches,
               COALESCE(b.innings, 0), COALESCE(b.runs, 0), COALESCE(b.balls, 0),
               COALESCE(w.innings, 0), COALESCE(w.wickets, 0), COALESCE(w.balls, 0), COALESCE(w.runs, 0)
        FROM activity a LEFT JOIN batting b ON b.player_id = a.player_id
        LEFT JOIN bowling w ON w.player_id = a.player_id
        WHERE 1 = 1 {eligible_player_clause(db, 'a')}
    """, params)
    return db.execute('SELECT COUNT(*) FROM player_recent_stats WHERE format = ?', (match_format,)).fetchone()[0]


def _number(value):
    return float(value) if value is not None and isfinite(float(value)) else None


def _percentiles(values, *, invert=False):
    """Equivalent to pandas rank(method='average', pct=True), per format."""
    usable = sorted((value, key) for key, value in values.items() if value is not None)
    if len(usable) <= 1:
        return dict.fromkeys(values, 50.0)
    usable.sort(key=lambda item: item[0], reverse=invert)
    result = dict.fromkeys(values)
    index = 0
    while index < len(usable):
        end = index + 1
        while end < len(usable) and usable[end][0] == usable[index][0]:
            end += 1
        percentile = ((index + 1 + end) / 2) * 100 / len(usable)
        for _, key in usable[index:end]:
            result[key] = percentile
        index = end
    return result


def _combined(first, second):
    if first is None:
        return 50.0 if second is None else second
    if second is None:
        return first
    return max(first, second) * .75 + min(first, second) * .25


def _weighted(scores, weights):
    return None if any(score is None for score in scores) else sum(score * weight for score, weight in zip(scores, weights))


def _context(row, field):
    value = _number(row.get(field))
    return min(100.0, max(0.0, value)) if value is not None else 50.0


def _refresh_impact(db, match_format, today):
    """Reuse the public model's weights and preserve archived context signals.

    Pressure, opposition, consistency and efficiency components cannot be
    recomputed from innings totals alone. Their prior values remain snapshots;
    new players receive the existing model's neutral 50 for those components.
    """
    params = {'format': match_format, 'today': today.isoformat()}
    completed = _COMPLETED + official_match_clause(db)
    rows = _rows(db, f"""
        WITH participants AS (
            SELECT player_id FROM player_batting_stats WHERE format = :format AND period = 'career'
            UNION SELECT player_id FROM player_bowling_stats WHERE format = :format AND period = 'career'
            UNION SELECT player_id FROM player_recent_stats WHERE format = :format
        ), appearances AS (
            SELECT s.player_id, m.match_date FROM match_batting_summary s JOIN matches m ON m.id = s.match_id WHERE m.format = :format AND {completed}
            UNION SELECT s.player_id, m.match_date FROM match_bowling_summary s JOIN matches m ON m.id = s.match_id WHERE m.format = :format AND {completed}
            UNION SELECT s.player_id, m.match_date FROM scorecard_lineups s JOIN matches m ON m.id = s.match_id WHERE m.format = :format AND {completed} AND m.total_deliveries > 0
        ), latest AS (SELECT player_id, MAX(match_date) AS latest_date FROM appearances GROUP BY player_id)
        SELECT p.player_id, b.innings AS bat_innings, b.runs AS bat_runs,
               b.batting_average AS bat_average, b.strike_rate AS bat_strike,
               w.innings AS bowl_innings, w.wickets AS bowl_wickets,
               w.balls_bowled AS bowl_balls, w.economy AS bowl_economy,
               r.matches AS recent_matches, r.batting_innings AS recent_bat_innings,
               r.runs AS recent_runs, r.balls_faced AS recent_balls,
               r.bowling_innings AS recent_bowl_innings, r.wickets AS recent_wickets,
               r.balls_bowled AS recent_bowl_balls, r.runs_conceded AS recent_conceded,
               f.recent_performance_component, f.consistency_component,
               f.opposition_strength_component, f.match_situation_component,
               f.efficiency_component, f.last_match_date AS prior_date, l.latest_date
        FROM participants p
        LEFT JOIN player_batting_stats b ON b.player_id = p.player_id AND b.format = :format AND b.period = 'career'
        LEFT JOIN player_bowling_stats w ON w.player_id = p.player_id AND w.format = :format AND w.period = 'career'
        LEFT JOIN player_recent_stats r ON r.player_id = p.player_id AND r.format = :format
        LEFT JOIN player_form f ON f.player_id = p.player_id AND f.format = :format
        LEFT JOIN latest l ON l.player_id = p.player_id
        WHERE 1 = 1 {eligible_player_clause(db, 'p')}
    """, params)
    by_player = {row['player_id']: row for row in rows}
    def rank(field, eligible, *, invert=False, denominator=None):
        values = {}
        for key, row in by_player.items():
            if not eligible(row):
                continue
            value = _number(row.get(field))
            if denominator:
                divisor = row.get(denominator)
                value = value / divisor if value is not None and divisor else None
            values[key] = value
        return _percentiles(values, invert=invert)

    bat_ok = lambda row: (row['bat_innings'] or 0) >= 3
    bowl_ok = lambda row: (row['bowl_innings'] or 0) >= 3 and (row['bowl_balls'] or 0) > 0
    recent_bat_ok = lambda row: (row['recent_bat_innings'] or 0) >= 2
    recent_bowl_ok = lambda row: (row['recent_bowl_innings'] or 0) >= 2 and (row['recent_bowl_balls'] or 0) > 0
    ranks = [
        rank('bat_average', bat_ok), rank('bat_strike', bat_ok), rank('bat_runs', bat_ok),
        rank('bowl_wickets', bowl_ok, denominator='bowl_innings'), rank('bowl_economy', bowl_ok, invert=True), rank('bowl_wickets', bowl_ok),
        rank('recent_runs', recent_bat_ok, denominator='recent_bat_innings'), rank('recent_runs', recent_bat_ok, denominator='recent_balls'),
        rank('recent_wickets', recent_bowl_ok, denominator='recent_bowl_innings'), rank('recent_conceded', recent_bowl_ok, denominator='recent_bowl_balls', invert=True),
    ]
    values = []
    calculated = datetime.now(timezone.utc).isoformat()
    for player_id, row in by_player.items():
        scores = [item.get(player_id) for item in ranks]
        bat = _weighted(scores[:3], (.45, .25, .30))
        bowl = _weighted(scores[3:6], (.45, .25, .30))
        if bat is not None:
            innings = row['bat_innings'] or 0
            bat = 50 + (bat - 50) * innings / (innings + 8)
        if bowl is not None:
            innings = row['bowl_innings'] or 0
            bowl = 50 + (bowl - 50) * innings / (innings + 8)
        performance = _combined(bat, bowl)
        recent = _combined(_weighted(scores[6:8], (.65, .35)), _weighted(scores[8:10], (.65, .35)))
        appearances = row['recent_matches'] or 0
        recent = 50 + (recent - 50) * appearances / (appearances + 5) if appearances else _context(row, 'recent_performance_component')
        pressure = _context(row, 'match_situation_component')
        opposition = _context(row, 'opposition_strength_component')
        consistency = _context(row, 'consistency_component')
        efficiency = _context(row, 'efficiency_component')
        impact = round(performance * .35 + recent * .30 + pressure * .15 + opposition * .10 + consistency * .05 + efficiency * .05, 2)
        # A source correction may move the last appearance to an earlier date.
        # Existing context dates are fallback only when the compact archive has
        # no appearance for this player-format; never let an old date win a max.
        latest_date = row['latest_date'] if row['latest_date'] is not None else row['prior_date']
        values.append((str(uuid4()), player_id, match_format, impact, recent, consistency, opposition, performance, pressure, efficiency,
                       (row['recent_bat_innings'] or 0) + (row['recent_bowl_innings'] or 0), str(latest_date)[:10] if latest_date else None, calculated))
    _bulk_upsert(db, 'player_form', (
        'id', 'player_id', 'format', 'form_score', 'recent_performance_component', 'consistency_component',
        'opposition_strength_component', 'venue_performance_component', 'match_situation_component',
        'efficiency_component', 'recent_innings_count', 'last_match_date', 'last_calculated_at',
    ), values, ('player_id', 'format'))
    db.execute("""DELETE FROM player_form WHERE format = :format AND player_id NOT IN (
        SELECT player_id FROM player_batting_stats WHERE format = :format AND period = 'career'
        UNION SELECT player_id FROM player_bowling_stats WHERE format = :format AND period = 'career'
        UNION SELECT player_id FROM player_recent_stats WHERE format = :format)
    """, params)
    if table_available(db, 'player_identity_reviews'):
        db.execute(
            "DELETE FROM player_form WHERE format = :format "
            "AND player_id IN (SELECT player_id FROM player_identity_reviews)", params,
        )
    return len(values)


def _refresh_venue(db, venue_id, match_format, today):
    params = {'venue': venue_id, 'format': match_format, 'today': today.isoformat()}
    completed = _COMPLETED + official_match_clause(db)
    summary = db.execute(f"""
        SELECT COUNT(DISTINCT m.id), AVG(CASE WHEN i.innings_number = 1 THEN i.total_runs END),
               AVG(CASE WHEN i.innings_number = 2 THEN i.total_runs END), MAX(i.total_runs), MIN(i.total_runs)
        FROM matches m LEFT JOIN innings i ON i.match_id = m.id AND {_REGULATION}
        WHERE m.venue_id = :venue AND m.format = :format AND {completed}
    """, params).fetchone()
    if not summary[0]:
        db.execute('DELETE FROM venue_stats WHERE venue_id = ? AND format = ?', (venue_id, match_format))
        return
    wins = db.execute(f"""
        SELECT SUM(CASE WHEN m.format <> 'Test' AND i.batting_team_id = m.winner_id THEN 1 ELSE 0 END),
               SUM(CASE WHEN m.format <> 'Test' AND i.batting_team_id <> m.winner_id THEN 1 ELSE 0 END),
               SUM(CASE WHEN m.toss_decision = 'bat' THEN 1 ELSE 0 END),
               SUM(CASE WHEN m.toss_decision = 'bat' AND m.toss_winner_id = m.winner_id THEN 1 ELSE 0 END),
               SUM(CASE WHEN m.toss_decision = 'field' THEN 1 ELSE 0 END),
               SUM(CASE WHEN m.toss_decision = 'field' AND m.toss_winner_id = m.winner_id THEN 1 ELSE 0 END)
        FROM matches m LEFT JOIN innings i ON i.match_id = m.id AND i.innings_number = 2
        WHERE m.venue_id = :venue AND m.format = :format AND {completed} AND m.result_type = 'win'
    """, params).fetchone()
    boundaries = db.execute(f"""
        SELECT SUM(s.fours), SUM(s.sixes), SUM(s.balls)
        FROM match_batting_summary s JOIN innings i ON i.id = s.innings_id JOIN matches m ON m.id = s.match_id
        WHERE m.venue_id = :venue AND m.format = :format AND {completed} AND {_REGULATION}
    """, params).fetchone()
    def rate(numerator, denominator, scale=100):
        return round(float(numerator or 0) * scale / denominator, 2) if denominator else None
    chase, defend = wins[0] or 0, wins[1] or 0
    fields = (
        'id', 'venue_id', 'format', 'total_matches', 'avg_first_innings_score', 'avg_second_innings_score', 'highest_total', 'lowest_total',
        'chasing_wins', 'defending_wins', 'chasing_win_pct', 'defending_win_pct', 'avg_fours_per_match', 'avg_sixes_per_match',
        'boundary_frequency', 'toss_bat_first_win_pct', 'toss_field_first_win_pct', 'pace_wickets_pct', 'spin_wickets_pct',
        'avg_powerplay_runs', 'avg_middle_overs_runs', 'avg_death_overs_runs', 'calculated_at',
    )
    values = (str(uuid4()), venue_id, match_format, summary[0],
              round(float(summary[1]), 2) if summary[1] is not None else None,
              round(float(summary[2]), 2) if summary[2] is not None else None, summary[3], summary[4],
              chase, defend, rate(chase, chase + defend), rate(defend, chase + defend),
              rate(boundaries[0], summary[0], 1), rate(boundaries[1], summary[0], 1),
              rate((boundaries[0] or 0) + (boundaries[1] or 0), boundaries[2]), rate(wins[3], wins[2]), rate(wins[5], wins[4]),
              None, None, None, None, None, datetime.now(timezone.utc).isoformat())
    _bulk_upsert(db, 'venue_stats', fields, [values], ('venue_id', 'format'))


def _refresh_season(db, season_id, today):
    params = {'season': season_id, 'today': today.isoformat()}
    completed = _COMPLETED + official_match_clause(db)
    db.execute('DELETE FROM season_player_stats WHERE season_id = ?', (season_id,))
    db.execute(f"""
        INSERT INTO season_player_stats
        (season_id, player_id, matches, batting_innings, not_outs, runs, balls_faced, fours, sixes,
         highest_score, fifties, hundreds, bowling_innings, balls_bowled, runs_conceded, wickets, maidens, best_wickets, best_runs)
        WITH eligible AS (SELECT m.id, m.format FROM matches m WHERE m.season_id = :season AND {completed}),
        batting AS (
            SELECT s.player_id, COUNT(*) AS innings, SUM(CASE WHEN s.is_not_out THEN 1 ELSE 0 END) AS not_outs,
                   SUM(s.runs) AS runs, SUM(s.balls) AS balls, SUM(s.fours) AS fours, SUM(s.sixes) AS sixes,
                   MAX(s.runs) AS highest, SUM(CASE WHEN s.runs >= 50 AND s.runs < 100 THEN 1 ELSE 0 END) AS fifties,
                   SUM(CASE WHEN s.runs >= 100 THEN 1 ELSE 0 END) AS hundreds
            FROM match_batting_summary s JOIN innings i ON i.id = s.innings_id JOIN eligible m ON m.id = s.match_id
            WHERE {_REGULATION} GROUP BY s.player_id
        ), figures AS (
            SELECT s.*, ROW_NUMBER() OVER (PARTITION BY s.player_id ORDER BY s.wickets DESC, s.runs_conceded, s.id) AS best
            FROM match_bowling_summary s JOIN innings i ON i.id = s.innings_id JOIN eligible m ON m.id = s.match_id WHERE {_REGULATION}
        ), bowling AS (
            SELECT player_id, COUNT(*) AS innings, SUM(balls_bowled) AS balls, SUM(runs_conceded) AS runs,
                   SUM(wickets) AS wickets, SUM(maidens) AS maidens,
                   MAX(CASE WHEN best = 1 THEN wickets END) AS best_wickets,
                   MAX(CASE WHEN best = 1 THEN runs_conceded END) AS best_runs
            FROM figures GROUP BY player_id
        ), appearances AS (
            SELECT s.player_id, m.id FROM match_batting_summary s JOIN eligible m ON m.id = s.match_id
            UNION SELECT s.player_id, m.id FROM match_bowling_summary s JOIN eligible m ON m.id = s.match_id
            UNION SELECT s.player_id, m.id FROM scorecard_lineups s JOIN eligible m ON m.id = s.match_id
              JOIN matches played ON played.id = m.id WHERE played.total_deliveries > 0
        ), activity AS (SELECT player_id, COUNT(DISTINCT id) AS matches FROM appearances GROUP BY player_id)
        SELECT :season, a.player_id, a.matches, COALESCE(b.innings, 0), COALESCE(b.not_outs, 0),
               COALESCE(b.runs, 0), COALESCE(b.balls, 0), COALESCE(b.fours, 0), COALESCE(b.sixes, 0),
               b.highest, COALESCE(b.fifties, 0), COALESCE(b.hundreds, 0),
               COALESCE(w.innings, 0), COALESCE(w.balls, 0), COALESCE(w.runs, 0),
               COALESCE(w.wickets, 0), COALESCE(w.maidens, 0), w.best_wickets, w.best_runs
        FROM activity a LEFT JOIN batting b ON b.player_id = a.player_id LEFT JOIN bowling w ON w.player_id = a.player_id
        WHERE 1 = 1 {eligible_player_clause(db, 'a')}
    """, params)
    first, last = db.execute(f'SELECT MIN(m.match_date), MAX(m.match_date) FROM matches m WHERE m.season_id = :season AND {completed}', params).fetchone()
    db.execute('UPDATE seasons SET start_date = ?, end_date = ?, updated_at = ? WHERE id = ?',
               (first, last, datetime.now(timezone.utc).isoformat(), season_id))


def refresh_derived_analytics(db, match_ids, previous_scopes=(), today=None):
    """Refresh completed-card snapshots once per batch in the caller's transaction.

    ``previous_scopes`` contains ``(format, venue_id, season_id)`` captured before
    source corrections. They ensure moved/reformatted matches leave no stale
    venue, season or Impact contributions behind. Returns refreshed cohort counts.
    """
    today = today or date.today()
    scopes = set(tuple(scope) for scope in previous_scopes if scope and scope[0])
    for match_id in set(match_ids):
        row = db.execute('SELECT format, venue_id, season_id FROM matches WHERE id = ?', (match_id,)).fetchone()
        if row:
            scopes.add(tuple(row))
    result = {'recent_players': 0, 'impact_players': 0, 'venues': 0, 'seasons': 0}
    for match_format in sorted({scope[0] for scope in scopes}):
        result['recent_players'] += _refresh_recent(db, match_format, today)
        result['impact_players'] += _refresh_impact(db, match_format, today)
    for venue_id, match_format in {(scope[1], scope[0]) for scope in scopes if scope[1]}:
        _refresh_venue(db, venue_id, match_format, today)
        result['venues'] += 1
    for season_id in {scope[2] for scope in scopes if scope[2]}:
        _refresh_season(db, season_id, today)
        result['seasons'] += 1
    return result
