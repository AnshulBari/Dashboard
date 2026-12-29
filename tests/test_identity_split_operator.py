"""Operator payloads must remain bound to the reviewed person and source bytes."""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

import pytest

spec=importlib.util.spec_from_file_location('split_operator',Path(__file__).parents[1]/'scripts/split_player_identity.py')
operator=importlib.util.module_from_spec(spec)
spec.loader.exec_module(operator)


@pytest.fixture
def inputs(tmp_path):
    people=[{'registry_id':'8dc152d1','name':'Duan Jansen','country':'South Africa','date_of_birth':'2000-05-01','provider_ids':{'ICC':'70815'}},
            {'registry_id':'c90346a0','name':'Dollin Jansen','country':'Isle of Man','date_of_birth':'2006-03-10','provider_ids':{'ICC':'88080'}}]
    plan={'reference':'reviewed-input','people':people,'profiles':[]}
    for person in people:
        payload={'source':'ICC','source_player_id':person['provider_ids']['ICC'],
                 'identity':{key:person[key] for key in ('name','country','date_of_birth')},
                 'profile_fields':{'role':'bowler'},'profile_fields_source':{'source':'ICC','source_player_id':person['provider_ids']['ICC'],'source_url':'https://www.icc-cricket.com/players/'+person['provider_ids']['ICC']}}
        path=tmp_path/(person['registry_id']+'.json')
        raw=json.dumps(payload).encode();path.write_bytes(raw)
        plan['profiles'].append({'registry_id':person['registry_id'],'primary':True,'path':str(path),'sha256':sha256(raw).hexdigest()})
    return plan


def test_operator_adds_provenance_without_mutating_retained_provider_payloads(inputs):
    before=deepcopy(inputs)
    raw=[Path(item['path']).read_bytes() for item in inputs['profiles']]
    loaded=operator.load_profile_inputs(inputs)
    assert len(loaded)==2 and inputs==before
    assert loaded[0][1]['profile_fields_source']['name_identity_verified'] is True
    assert loaded[1][1]['profile_fields']['display_name']=='Dollin Jansen'
    assert raw==[Path(item['path']).read_bytes() for item in inputs['profiles']]


@pytest.mark.parametrize('field,value',[('name','Marco Jansen'),('country','Namibia'),('date_of_birth','2000-05-02')])
def test_operator_rejects_changed_published_identity_even_with_updated_file_digest(inputs,field,value):
    item=inputs['profiles'][0];path=Path(item['path'])
    payload=json.loads(path.read_text());payload['identity'][field]=value
    raw=json.dumps(payload).encode();path.write_bytes(raw);item['sha256']=sha256(raw).hexdigest()
    with pytest.raises(ValueError,match='identity changed'):
        operator.load_profile_inputs(inputs)


def test_operator_rejects_changed_source_bytes_before_any_database_operation(inputs):
    Path(inputs['profiles'][0]['path']).write_text('{}')
    with pytest.raises(ValueError,match='changed after review'):
        operator.load_profile_inputs(inputs)


def test_operator_requires_a_complete_primary_record_for_both_people(inputs):
    inputs['profiles'][1]['primary']=False
    with pytest.raises(ValueError,match='exactly one'):
        operator.load_profile_inputs(inputs)
