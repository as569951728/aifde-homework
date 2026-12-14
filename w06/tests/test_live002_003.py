"""Developer regression expectations from the independent LIVE002/003 handoff.

Only synthetic fault injection here; no provider credentials or live retries.
"""
import copy
import json
import os
from pathlib import Path
import socket
from urllib.error import URLError

import pytest
from jsonschema import validate, ValidationError
from fde_product.models import ModelError
from fde_product.w06 import egress
from fde_product.w06.agent import SecureMemberAgent
from fde_product.w06.policy import load_module
from test_w06_egress import controlled, api_reply, call

ROOT = Path(os.environ.get('W06_TEST_BASELINE',Path(__file__).resolve().parents[1]))
PRESENT = load_module(ROOT/'customer/w06/presentation.py', 'live003_presentation_')
UNKNOWN = ['Uunknown_one', 'Uunknown_two']

def observations(ids=None):
    return [{'name':'member_cohort','args':{'reference_date':'2026-09-01',
        'start':'2025-09-01','end':'2026-09-01','store_id':'1203',
        'metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}]},'result':{
        'status':'partial','evidence_id':'current','member_ids':[], 'unknown_members':[],
        'blocked_members':[], 'unresolved_sources':[], 'registration_unknown_members':UNKNOWN if ids is None else ids,
        'result_scope':{},'snapshot_version':'fixture', 'members':[],
        'query_impact':{'snapshot_version':'fixture'},
        'review_totals':{'reviewed_financial_objects':0,'candidate':0,'pending':0,'not_recommended':0,
            'registration_unknown_separate':len(UNKNOWN if ids is None else ids),'unassigned_batch_gap_orders':0},
        'review_records':{'candidate':[],'pending':[],'not_recommended':[]},
        'page':{'total':0,'returned':0,'offset':0,'limit':100,'complete':True}}}]

def agent():
    a=object.__new__(SecureMemberAgent); a.presentation=PRESENT
    return a

def answer(obs):
    return {'status':'incomplete','summary':PRESENT.fact_summary(obs),'evidence_ids':['current'],
        'recommendations':[], 'member_ids':[], 'unknown_member_ids':[], 'blocked_member_ids':[],
        'unresolved_source_ids':[], 'registration_unknown_members':copy.deepcopy(obs[-1]['result']['registration_unknown_members'])}

def test_unknown_registration_is_locatable_in_summary_and_schema():
    obs=observations(); schema=agent().build_final_contract(obs)
    assert all(mid in schema['properties']['summary']['const'] for mid in UNKNOWN)
    assert schema['properties']['registration_unknown_members']['const']==UNKNOWN
    assert 'registration_unknown_members' in schema['required']
    assert schema['properties']['unknown_member_ids']['const']==[]
    assert '不确认归属所查门店' in schema['properties']['summary']['const']
    validate(answer(obs),schema)
    assert agent().validate_final_answer(answer(obs),obs)==(True,'GROUNDED')

@pytest.mark.parametrize('mutation',['missing','empty','one','other','duplicate'])
def test_missing_or_replaced_registration_set_rejected(mutation):
    obs=observations(); value=answer(obs)
    if mutation=='missing':del value['registration_unknown_members']
    else:value['registration_unknown_members']={'empty':[], 'one':UNKNOWN[:1], 'other':['Uother'], 'duplicate':[UNKNOWN[0]]*2}[mutation]
    with pytest.raises(ValidationError):validate(value,agent().build_final_contract(obs))
    assert agent().validate_final_answer(value,obs)==(False,'REGISTRATION_UNKNOWN_SET_MISMATCH')

def test_latest_scope_and_empty_set_do_not_inherit_prior_objects():
    obs=observations()+observations([]); value=answer(obs)
    schema=agent().build_final_contract(obs)
    assert schema['properties']['registration_unknown_members']['const']==[]
    assert not any(mid in schema['properties']['summary']['const'] for mid in UNKNOWN)
    validate(value,schema)

def test_refused_or_no_cohort_cannot_invent_unknown_registration():
    obs=[{'name':'member_cohort','result':{'status':'error','code':'POLICY_REVIEW_REQUIRED',
        'evidence_id':'current','reason':'公司口径仍待批准。'}}]
    value={'status':'incomplete','summary':PRESENT.fact_summary(obs),'evidence_ids':['current'],
        'recommendations':[],'registration_unknown_members':UNKNOWN}
    with pytest.raises(ValidationError):validate(value,agent().build_final_contract(obs))
    assert agent().validate_final_answer(value,obs)==(False,'REGISTRATION_UNKNOWN_SET_MISMATCH')

@pytest.mark.parametrize('exception,category',[
    (TimeoutError('SYNTHETIC_PRIVATE_ERROR'),'timeout'),
    (URLError(socket.gaierror(-2,'SYNTHETIC_PRIVATE_HOST')),'dns'),
    (ConnectionResetError('SYNTHETIC_PRIVATE_ERROR'),'connection'),
    (json.JSONDecodeError('SYNTHETIC_PRIVATE_ERROR','SYNTHETIC_PRIVATE_RESPONSE',0),'invalid_json'),
])
def test_failure_before_parsed_response_is_diagnosed_and_never_retried(controlled,exception,category):
    _,permit,a,start=controlled
    def fail(body):raise exception
    model=start(fail)
    try:
        with pytest.raises(Exception):call(model,a)
        records=list(permit.parent.glob('*.failure.json')); assert len(records)==1
        d=json.loads(records[0].read_text())
        assert d['stage']=='transport' and d['category']==category and not d['ledger_settled']
        assert d['response_parsed'] is False and d['request_evidence_saved'] is True
        assert records[0].stat().st_mode & 0o777 == 0o600
        s=model.ledger.snapshot()
        assert s['stopped'] and s['physical_requests']==1 and s['reserved_micro_cny']==2_230_000
        assert s['attempts'][0]['cost_micro_cny'] is None
        with pytest.raises(ModelError):call(model,a)
        assert len(model.transport.requests)==1
        assert 'SYNTHETIC_PRIVATE' not in json.dumps(d)
    finally:model.close()

@pytest.mark.parametrize('suffix,stage,settled',[
    ('.request.json','request_evidence',False),('.meta.json','request_metadata',False),
    ('.receipt.json','response_receipt',True),
])
def test_evidence_failure_stage_preserves_actual_settlement(controlled,monkeypatch,suffix,stage,settled):
    _,permit,a,start=controlled; model=start([api_reply()]); write=egress.private_write
    def fault(path,data):
        if str(path).endswith(suffix):raise OSError('SYNTHETIC_PRIVATE_PATH')
        return write(path,data)
    monkeypatch.setattr(egress,'private_write',fault)
    try:
        with pytest.raises(OSError):call(model,a)
        d=json.loads(next(permit.parent.glob('*.failure.json')).read_text())
        assert d['stage']==stage and d['category']=='os_error' and d['ledger_settled']==settled
        assert model.ledger.snapshot()['stopped']
        assert len(model.transport.requests)==(1 if settled else 0)
        assert model.ledger.snapshot()['reserved_micro_cny']==(0 if settled else 2_230_000)
        assert 'SYNTHETIC_PRIVATE' not in json.dumps(d)
    finally:model.close()

def test_total_diagnostic_write_failure_keeps_original_stop(controlled,monkeypatch):
    _,permit,a,start=controlled
    def fail(body):raise TimeoutError('SYNTHETIC_PRIVATE_ERROR')
    model=start(fail); write=egress.private_write
    def fault(path,data):
        if str(path).endswith('.failure.json'):raise OSError('SYNTHETIC_PRIVATE_PATH')
        return write(path,data)
    monkeypatch.setattr(egress,'private_write',fault)
    try:
        with pytest.raises(ModelError,match='MODEL_TIMEOUT'):call(model,a)
        assert model.diagnostic_failure_code=='W06_FAILURE_DIAGNOSTIC_WRITE_FAILED'
        assert model.ledger.snapshot()['stopped']
        assert model.ledger.snapshot()['reserved_micro_cny']==2_230_000
    finally:model.close()
