"""Compare catalog scorecards to a dated, retained source inventory."""
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path

from sqlalchemy import text
from data_pipeline.pipeline.competition_names import canonical_competition_name


@lru_cache(maxsize=1)
def source_inventory():
    return json.loads((Path(__file__).resolve().parents[1] / 'data/coverage_inventory.json').read_text(encoding='utf-8'))


def coverage_report(db):
    inventory = source_inventory()
    records = db.execute(text("""
        SELECT m.external_id, m.format, m.match_date, c.name AS competition, s.name AS season,
               m.total_deliveries,
               CASE WHEN EXISTS (SELECT 1 FROM innings i WHERE i.match_id = m.id) THEN 1 ELSE 0 END AS has_innings,
               CASE WHEN EXISTS (SELECT 1 FROM match_batting_summary b WHERE b.match_id = m.id) THEN 1 ELSE 0 END AS has_batting,
               CASE WHEN EXISTS (SELECT 1 FROM match_bowling_summary b WHERE b.match_id = m.id) THEN 1 ELSE 0 END AS has_bowling
        FROM matches m LEFT JOIN competitions c ON c.id = m.competition_id
        LEFT JOIN seasons s ON s.id = m.season_id
        WHERE COALESCE(m.is_live, false) = false AND m.match_date <= CURRENT_DATE
    """)).mappings().all()
    catalog = {str(row['external_id']): row for row in records}
    years = defaultdict(lambda: {'catalog_matches': 0, 'scorecards_available': 0, 'source_matches': 0, 'source_missing': 0})
    formats = defaultdict(lambda: {'catalog_matches': 0, 'scorecards_available': 0, 'source_matches': 0, 'source_missing': 0, 'first_match': None, 'latest_match': None})
    editions = defaultdict(lambda: {'catalog_matches': 0, 'scorecards_available': 0})
    def card(row):
        return bool(row['has_innings'] and row['has_batting'] and row['has_bowling'])
    for row in records:
        fmt = row['format']
        day = str(row['match_date'])[:10]
        bucket = years[(fmt, day[:4])]
        for group in (bucket, formats[fmt]):
            group['catalog_matches'] += 1
            group['scorecards_available'] += int(card(row))
        formats[fmt]['first_match'] = min(formats[fmt]['first_match'] or day, day)
        formats[fmt]['latest_match'] = max(formats[fmt]['latest_match'] or day, day)
        if row['competition'] and row['season']:
            key = (canonical_competition_name(row['competition']), fmt, row['season'])
            editions[key]['catalog_matches'] += 1
            editions[key]['scorecards_available'] += int(card(row))
    missing = []
    for mid, (fmt, day, competition, season) in inventory['matches'].items():
        row = catalog.get(mid)
        absent = row is None or (bool(row['total_deliveries']) and not card(row))
        for group in (years[(fmt, day[:4])], formats[fmt]):
            group['source_matches'] += 1
            group['source_missing'] += int(absent)
        if absent:
            missing.append({'source_id': mid, 'format': fmt, 'date': day, 'competition': competition, 'season': season,
                            'action': 'import' if row is None else 'review_scorecard'})
    reference = json.loads((Path(__file__).resolve().parents[1] / 'data/cwc_coverage_reference.json').read_text())
    for season in reference['editions']:
        editions[('ICC Cricket World Cup', 'ODI', season)]  # Include completely absent editions.
    tournaments = []
    for (name, fmt, season), values in sorted(editions.items()):
        if name not in {'ICC Cricket World Cup', "ICC Men's T20 World Cup", 'ICC Champions Trophy', 'Indian Premier League', 'ICC World Test Championship'}:
            continue
        expected = reference['editions'].get(season) if name == 'ICC Cricket World Cup' else None
        expected_cards = expected['statistical_matches'] if expected else None
        available = values['scorecards_available']
        tournaments.append({
            'name': name, 'format': fmt, 'season': season, **values,
            'expected_statistical_matches': expected_cards,
            'expected_scheduled_matches': expected['scheduled_matches'] if expected else None,
            'scorecard_gap': max(expected_cards - available, 0) if expected_cards is not None else None,
            'status': ('reference_count_met' if available == expected_cards else 'partial') if expected_cards is not None else 'unverified',
        })
    checks = {}
    for name, table, expression in (
        ('batting_totals_mismatch', 'match_batting_summary', 'SUM(runs) + COALESCE(i.total_extras,0)'),
        ('bowling_totals_mismatch', 'match_bowling_summary', 'SUM(runs_conceded) + COALESCE(i.extras_byes,0) + COALESCE(i.extras_legbyes,0) + COALESCE(i.extras_penalty,0)'),
    ):
        checks[name] = db.execute(text(f'''SELECT COUNT(*) FROM (
            SELECT i.id FROM innings i JOIN {table} s ON s.innings_id=i.id
            GROUP BY i.id,i.total_runs,i.total_extras,i.extras_byes,i.extras_legbyes,i.extras_penalty
            HAVING {expression} <> i.total_runs) flagged''')).scalar() or 0
    return {
        'source_checked_at': inventory['checked_at'],
        'source_note': inventory.get('archive_note', 'Compared with the downloaded source archives.'),
        'scope': inventory['scope'], 'source_url': inventory['source_url'],
        'notice': 'Source coverage is not full cricket history. Matching counts do not prove every scorecard value is correct. Matches abandoned without play may have no innings.',
        'reference': {key: reference[key] for key in ('source', 'source_url', 'retrieved')},
        'formats': [{'format': fmt, **values} for fmt, values in sorted(formats.items())],
        'years': [{'format': fmt, 'year': year, **values} for (fmt, year), values in sorted(years.items(), reverse=True)],
        'tournaments': tournaments, 'importable_missing': missing,
        'total_matches': len(records), 'source_matches': len(inventory['matches']),
        'checks': checks,
    }
