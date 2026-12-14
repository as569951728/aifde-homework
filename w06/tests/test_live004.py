"""LIVE004: a pending answer must be incomplete before UI restoration is eligible.

The historical fixture retains the failed model claim; no live request is replayed.
The observable break: the advertised final contract accepts a completion which
the same agent's existing evidence validator rejects.
"""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from jsonschema import validate, ValidationError
from test_live002_003 import agent

FIXTURE = Path(__file__).parent/'fixtures/live004-c-unknown.json'

def historical():
    return json.loads(FIXTURE.read_text())

def test_original_unknown_claim_rejected_and_incomplete_is_grounded():
    f=historical(); a=agent(); obs=f['observations']; claim=f['claim']
    assert [o['result']['status'] for o in obs]==['unknown','ok']
    assert claim['status']=='completed'
    assert a.validate_final_answer(claim,obs)==(False,'PARTIAL_RESULT_CANNOT_COMPLETE')
    control={**claim,'status':'incomplete'}
    assert a.validate_final_answer(control,obs)==(True,'GROUNDED')
    schema=a.build_final_contract(obs)
    validate(control,schema)
    with pytest.raises(ValidationError):validate(claim,schema)

@pytest.mark.parametrize('state,extra',[
    ('unknown',{}),('partial',{}),('conflict',{}),('not_found',{}),
    ('unsupported',{}),('error',{}),('clarify',{}),
    ('ok',{'coverage_complete':False}),('ok',{'page':{'complete':False}}),
])
def test_unfinished_evidence_cannot_advertise_completed(state,extra):
    obs=[{'name':'query_metrics','args':{},'result':{'status':state,'evidence_id':'current',**extra}}]
    a=agent(); schema=a.build_final_contract(obs)
    value={'status':'incomplete','summary':'只说明已有证据，未完成部分仍待核。','evidence_ids':['current'],'recommendations':[]}
    validate(value,schema)
    assert value['status']=='incomplete'
    assert a.validate_final_answer(value,obs)==(True,'GROUNDED')
    wrong={**value,'status':'completed'}
    assert a.validate_final_answer(wrong,obs)==(False,'PARTIAL_RESULT_CANNOT_COMPLETE')
    with pytest.raises(ValidationError):validate(wrong,schema)

def test_all_ok_complete_evidence_still_allows_completed():
    obs=[{'name':'query_metrics','args':{},'result':{'status':'ok','evidence_id':'current','coverage_complete':True,'page':{'complete':True}}}]
    a=agent(); schema=a.build_final_contract(obs)
    value={'status':'completed','summary':'已返回本轮查数结果。','evidence_ids':['current'],'recommendations':[]}
    validate(value,schema)
    assert a.validate_final_answer(value,obs)==(True,'GROUNDED')

@pytest.mark.parametrize('citations,code', [([], 'CURRENT_TURN_EVIDENCE_REQUIRED'),(['fake'], 'UNKNOWN_EVIDENCE'),(['old-turn'], 'UNKNOWN_EVIDENCE')])
def test_incomplete_still_requires_current_evidence(citations,code):
    f=historical();value={**f['claim'],'status':'incomplete','evidence_ids':citations}
    assert agent().validate_final_answer(value,f['observations'])==(False,code)
