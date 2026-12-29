"""A separated namesake entry keeps its bookmark and offers verified people."""
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.models import entities  # noqa: F401
from backend.routes.players import get_player
from backend.routes.search import _players
from backend.services.career_metadata import identity_review, profile_revision
from backend.services.career_records import clear_schema_cache
from backend.services.player_identity import resolve_player_data_id
from backend.services.player_statistics import clear_population_cache
from backend.utils.database import Base
from test_career_reads import source


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    clear_schema_cache()
    clear_population_cache()
    with Session(engine) as session:
        yield session
    clear_schema_cache()
    clear_population_cache()
    engine.dispose()


def split_profiles(db):
    anchor, first, second = (str(uuid4()) for _ in range(3))
    for pid, name, country in ((anchor, 'D Jansen', None),
                               (first, 'Duan Jansen', 'South Africa'),
                               (second, 'Dollin Jansen', 'Isle of Man')):
        db.execute(text("""INSERT INTO players(id,canonical_name,full_name,country,role,is_active)
            VALUES (:id,:name,:name,:country,'bowler',true)"""),
            {'id':pid,'name':name,'country':country})
    db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
        VALUES (:id,'Shared initials combine different people','{}','2026-12-27')"""), {'id':anchor})
    for pid, registry in ((first,'registry-first'),(second,'registry-second')):
        db.execute(text("""INSERT INTO player_identity_splits
            (anchor_player_id,registry_id,canonical_player_id,reference,evidence,created_at)
            VALUES (:anchor,:registry,:owner,'reviewed-test','{}','2026-12-28')"""),
            {'anchor':anchor,'registry':registry,'owner':pid})
        db.execute(text("""INSERT INTO player_name_mappings(id,player_id,source,name_variant)
            VALUES (:id,:owner,:source,'D Jansen')"""),
            {'id':str(uuid4()),'owner':pid,'source':f'pname:{pid}'})
    source(db, first, 'ODI')
    source(db, first, 'T20I')
    source(db, second, 'T20I')
    return anchor, first, second


def test_anchor_bookmark_never_redirects_to_one_namesake_and_exposes_format_choices(db):
    anchor, first, second = split_profiles(db)
    assert resolve_player_data_id(db,anchor) == anchor
    profile = get_player(anchor,'International',db)
    assert profile['canonical_id'] == anchor
    assert profile['runs'] is profile['impact_score'] is None
    review = profile['identity_review']
    assert review['status'] == 'identity_split'
    assert {row['id'] for row in review['profiles']} == {first,second}
    assert {row['name']:row['formats'] for row in review['profiles']} == {
        'Duan Jansen':['ODI','T20I'], 'Dollin Jansen':['T20I']}
    assert 'Choose' in review['message']
    assert profile_revision(db).startswith('2026-12-28')


def test_initials_suggest_separate_full_names_with_countries_not_composite_anchor(db):
    anchor, first, second = split_profiles(db)
    found = _players(db,'D Jansen','International')
    assert {row['id'] for row in found} == {first,second}
    assert anchor not in {row['id'] for row in found}
    assert {row['label'] for row in found} == {'Duan Jansen','Dollin Jansen'}
    assert any('South Africa' in row['subtitle'] for row in found)
    assert any('Isle of Man' in row['subtitle'] for row in found)


def test_incomplete_or_still_held_split_fails_closed_and_legacy_schema_stays_readable(db):
    anchor, first, second = split_profiles(db)
    db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
        VALUES (:id,'Not yet verified','{}','2026-12-28')"""), {'id':second})
    assert identity_review(db,anchor) == {'status':'under_review','message':'Shared initials combine different people'}
    db.execute(text('DROP TABLE player_identity_splits'))
    clear_schema_cache()
    assert identity_review(db,anchor)['status'] == 'under_review'


def test_retired_person_remains_searchable_when_composite_anchors_are_hidden(db):
    split_profiles(db)
    retired = str(uuid4())
    db.execute(text("""INSERT INTO players(id,canonical_name,full_name,country,role,is_active)
        VALUES (:id,'Retired Batter','Retired Batter','South Africa','batsman',false)"""), {'id':retired})
    assert [row['id'] for row in _players(db,'Retired Batter','International')] == [retired]


def test_search_does_not_open_an_empty_unsupported_format_for_a_split_person(db):
    _,first,second=split_profiles(db)
    odi={row['id']:row['href'] for row in _players(db,'D Jansen','ODI')}
    assert odi[first]==f'/players/{first}?format=ODI'
    assert odi[second]==f'/players/{second}'
    t20i=_players(db,'D Jansen','T20I')
    assert all(row['href'].endswith('?format=T20I') for row in t20i)


def test_identical_published_names_remain_distinct_in_search_and_bookmark_choices(db):
    anchor, first, second = split_profiles(db)
    for pid,country in ((first,'Pakistan'),(second,'France')):
        db.execute(text("""UPDATE players SET canonical_name='Usman Khan',
            full_name='Usman Khan',country=:country WHERE id=:id"""),{'id':pid,'country':country})
    db.execute(text("UPDATE players SET canonical_name='Usman Khan',full_name='Usman Khan' WHERE id=:id"),{'id':anchor})
    found = _players(db,'Usman Khan','ODI')
    assert {row['id'] for row in found} == {first,second}
    assert all(row['label']=='Usman Khan' for row in found)
    assert {row['subtitle'].split(' · ')[0] for row in found} == {'Pakistan','France'}
    assert next(row['href'] for row in found if row['id']==first) == f'/players/{first}?format=ODI'
    assert next(row['href'] for row in found if row['id']==second) == f'/players/{second}'
    review = get_player(anchor,'International',db)['identity_review']
    assert {(row['id'],row['country']) for row in review['profiles']} == {(first,'Pakistan'),(second,'France')}
