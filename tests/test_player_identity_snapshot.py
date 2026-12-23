"""Reviewed fallback links must stay identity-bound and safe to serve offline."""

import csv
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text

from backend.player_identity_snapshot import PLAYER_DATA_LINKS
from backend.services.player_identity import resolve_player_data_ids
from data_pipeline.pipeline.player_identity import PLAYER_ALIASES


ROOT = Path(__file__).resolve().parents[1]


def name_key(value):
    value = ''.join(character for character in unicodedata.normalize('NFKD', value)
                    if not unicodedata.combining(character))
    return re.sub(r'[^a-z0-9]+', ' ', value.casefold()).strip()


@pytest.fixture
def connection():
    engine = create_engine('sqlite://')
    with engine.connect() as db:
        db.exec_driver_sql('CREATE TABLE players (id TEXT PRIMARY KEY, canonical_name TEXT, icc_id TEXT)')
        for table in ('player_batting_stats', 'player_bowling_stats', 'match_batting_summary', 'match_bowling_summary'):
            db.exec_driver_sql(f'CREATE TABLE {table} (player_id TEXT)')
        for identifier, link in PLAYER_DATA_LINKS.items():
            db.execute(text('INSERT INTO players VALUES (:id, :name, NULL)'),
                       {'id': identifier, 'name': link['name']})
            db.execute(text('INSERT INTO players VALUES (:id, :name, NULL)'),
                       {'id': link['source_id'], 'name': link['source_name']})
            db.execute(text('INSERT INTO player_batting_stats VALUES (:id)'),
                       {'id': link['source_id']})
        yield db
    engine.dispose()


def test_all_reviewed_metadata_aliases_resolve_without_runtime_register_files(connection):
    result = resolve_player_data_ids(connection, PLAYER_DATA_LINKS)
    assert result == {identifier: link['source_id'] for identifier, link in PLAYER_DATA_LINKS.items()}


def test_reviewed_link_stops_when_a_catalog_identity_has_been_renamed(connection):
    identifier = next(iter(PLAYER_DATA_LINKS))
    source = PLAYER_DATA_LINKS[identifier]['source_id']
    connection.execute(text('UPDATE players SET canonical_name = :name WHERE id = :id'),
                       {'name': 'Different Player', 'id': source})
    assert resolve_player_data_ids(connection, [identifier])[identifier] == identifier


def test_reviewed_link_cannot_replace_a_newly_populated_profile_or_conflicting_published_id(connection):
    identifier = next(iter(PLAYER_DATA_LINKS))
    source = PLAYER_DATA_LINKS[identifier]['source_id']
    connection.execute(text('INSERT INTO match_bowling_summary VALUES (:id)'), {'id': identifier})
    assert resolve_player_data_ids(connection, [identifier])[identifier] == identifier
    connection.execute(text('DELETE FROM match_bowling_summary WHERE player_id = :id'), {'id': identifier})
    connection.execute(text("UPDATE players SET icc_id = '1' WHERE id = :id"), {'id': identifier})
    connection.execute(text("UPDATE players SET icc_id = '2' WHERE id = :id"), {'id': source})
    assert resolve_player_data_ids(connection, [identifier])[identifier] == identifier


def test_snapshot_identifiers_and_publisher_evidence_agree_with_the_checked_in_register():
    with (ROOT / 'data/reference/cricsheet-register/people.csv').open(encoding='utf-8-sig') as source:
        people = {row['identifier']: row for row in csv.DictReader(source)}
    names = defaultdict(set)
    for identifier, person in people.items():
        for field in ('name', 'unique_name'):
            names[name_key(person[field])].add(identifier)
    with (ROOT / 'data/reference/cricsheet-register/names.csv').open(encoding='utf-8-sig') as source:
        for row in csv.DictReader(source):
            names[name_key(row['name'])].add(row['identifier'])

    for identifier, link in PLAYER_DATA_LINKS.items():
        assert UUID(identifier) != UUID(link['source_id'])
        assert people[link['register_id']]['key_cricinfo'] == link['espn_id']
        # The donor's source name can be a reviewed display alias rather than
        # a literal register spelling (Harry Brook, Phil Salt, Suryakumar Yadav).
        donor_names = {link['source_name']} | {
            alias for alias, canonical in PLAYER_ALIASES.items() if canonical == link['source_name']
        }
        assert any(link['register_id'] in names[name_key(name)] for name in donor_names)
        assert link['sources'] and all(source.startswith('https://') for source in link['sources'])
        if link['verification'] == 'exact_published_name':
            assert name_key(link['name']) in {name_key(name) for name in link['published_names']}
        elif link['verification'] == 'reviewed_pipeline_alias':
            assert PLAYER_ALIASES[link['pipeline_alias']] == link['source_name']
        elif link['verification'] == 'exact_register_alias':
            assert link['register_id'] in names[name_key(link['name'])]
        else:
            assert link['verification'] in {'published_nickname', 'published_spelling'}
            assert link['name'] in {'Jimmy Neesham', 'Joylord Gumbi'}
            assert len(link['sources']) >= 3


def test_ambiguous_sean_williams_record_is_not_linked_to_the_sierra_leone_namesake():
    assert '364ef967-e49e-48fe-80b0-c171932021e7' not in PLAYER_DATA_LINKS
    assert '60c37218-ea80-4757-9ab7-3560a2ebc80e' not in {
        link['source_id'] for link in PLAYER_DATA_LINKS.values()
    }


def test_mens_marumani_link_records_the_debuts_used_to_exclude_the_female_namesake():
    link = PLAYER_DATA_LINKS['a5a02658-c93d-4049-94e2-5936a4beb6c7']
    assert link['register_id'] == '3d5d51a5'
    assert link['espn_id'] == '946507'
    assert link['disambiguation'] == {
        'national_team': 'Zimbabwe men',
        'first_odi': '2021-07-16',
        'first_t20i': '2021-04-21',
        'excluded_register_id': '67a9fe72',
        'excluded_name': 'Tawananyasha Marumani',
    }
