"""LIVE001: wire metadata must not disable tool validation or failure evidence.

Fixtures are synthetic. They reproduce an observed W05 wire shape, not the lost
R4 live response. The independent seven business expectations are not used here.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from fde_product.models import ModelError
from fde_product.w06 import egress
from test_w06_egress import controlled, api_reply, call


def tool_reply(indexed=True):
    result=api_reply(finish='tool_calls')
    result['id']='SYNTHETIC_PROVIDER_ID'
    message=result['choices'][0]['message']
    message.update(content=None,reasoning_content='SYNTHETIC_HIDDEN_REASONING',tool_calls=[
        {'id':'call_1','type':'function','function':{'name':'get_member','arguments':'{"member_id":"U1"}'}}])
    if indexed:message['tool_calls'][0]['index']=0
    return result


def failure_record(folder):
    files=list(folder.glob('*.response-failure.json'))
    assert len(files)==1
    assert files[0].stat().st_mode&0o777==0o600
    return json.loads(files[0].read_text())


@pytest.mark.parametrize('count',[1,2])
def test_indexed_provider_calls_reach_adapter_in_canonical_form(controlled,count):
    _,permit,agent,start=controlled;r=tool_reply()
    if count==2:
        second=deepcopy(r['choices'][0]['message']['tool_calls'][0])
        second.update(index=1,id='call_2');r['choices'][0]['message']['tool_calls'].append(second)
    original=deepcopy(r);model=start([r,api_reply()])
    try:
        result,_=call(model,agent)
        assert [c['id'] for c in result['tool_calls']]==['call_1','call_2'][:count]
        assert all(set(c)=={'id','type','function'} for c in result['tool_calls'])
        assert r==original
        # Canonical output is also accepted by the unchanged outgoing history validator.
        call(model,agent,[{'role':'user','content':'course'},result])
        sent=json.loads(model.transport.requests[1])
        assert 'index' not in sent['messages'][1]['tool_calls'][0]
        assert model.ledger.snapshot()['physical_requests']==2
        assert not model.ledger.snapshot()['stopped']
    finally:model.close()


@pytest.mark.parametrize('mutation,reason',[
    ('null_calls','calls_type'),('object_call','call_type'),('extra_key','call_fields'),
    ('negative_index','call_index'),('boolean_index','call_index'),('string_index','call_index'),
    ('wrong_index','call_index'),('bad_name','function_name'),('object_args','arguments_type'),
    ('extra_function_key','function_fields'),('missing_id','call_fields'),('wrong_type','call_kind'),
])
def test_invalid_calls_stop_and_leave_minimal_diagnostic(controlled,mutation,reason):
    _,permit,agent,start=controlled;r=tool_reply();msg=r['choices'][0]['message'];c=msg['tool_calls'][0]
    if mutation=='null_calls':msg['tool_calls']=None
    elif mutation=='object_call':msg['tool_calls']=['SYNTHETIC_PRIVATE_VALUE']
    elif mutation=='extra_key':c['SYNTHETIC_PRIVATE_KEY']='SYNTHETIC_PRIVATE_VALUE'
    elif mutation=='negative_index':c['index']=-1
    elif mutation=='boolean_index':c['index']=False
    elif mutation=='string_index':c['index']='0'
    elif mutation=='wrong_index':c['index']=1
    elif mutation=='bad_name':c['function']['name']='SYNTHETIC_PRIVATE_VALUE'
    elif mutation=='object_args':c['function']['arguments']={'secret':'SYNTHETIC_PRIVATE_VALUE'}
    elif mutation=='extra_function_key':c['function']['SYNTHETIC_PRIVATE_KEY']='SYNTHETIC_PRIVATE_VALUE'
    elif mutation=='missing_id':del c['id']
    elif mutation=='wrong_type':c['type']='web_search'
    model=start([r,api_reply()])
    try:
        with pytest.raises(ModelError,match='W06_EGRESS_TOOL_CALL'):call(model,agent)
        s=model.ledger.snapshot()
        assert s['stopped'] and s['physical_requests']==1 and s['reserved_micro_cny']==2_230_000
        assert s['attempts'][0]['status']=='unknown' and s['attempts'][0]['cost_micro_cny'] is None
        d=failure_record(permit.parent)
        assert d['stage']=='response_contract' and d['reason']==reason
        assert d['code']=='W06_EGRESS_TOOL_CALL'
        assert d['validated_usage']=={'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}
        assert d['provider_identifiers_sha256']['response-id']==hashlib.sha256(b'SYNTHETIC_PROVIDER_ID').hexdigest()
        saved='\n'.join(p.read_text() for p in permit.parent.glob('*.json'))
        for marker in ('SYNTHETIC_HIDDEN_REASONING','SYNTHETIC_PRIVATE_VALUE','SYNTHETIC_PRIVATE_KEY','SYNTHETIC_PROVIDER_ID'):
            assert marker not in saved
        with pytest.raises(ModelError):call(model,agent)
        assert len(model.transport.requests)==1
        assert model.failure_code=='W06_EGRESS_TOOL_CALL'
    finally:model.close()


@pytest.mark.parametrize('value,reason',[(None,'response_type'),({'choices':[None]},'choice_type'),
    ({'choices':[]},'choices_shape'),({'choices':[{'message':None}]},'message_type')])
def test_malformed_envelope_fails_with_structural_reason(controlled,value,reason):
    _,permit,agent,start=controlled;model=start([value])
    try:
        with pytest.raises(ModelError,match='W06_INVALID_MODEL_RESPONSE'):call(model,agent)
        d=failure_record(permit.parent)
        assert d['reason']==reason and d['validated_usage'] is None
        assert model.ledger.snapshot()['reserved_micro_cny']==2_230_000
    finally:model.close()


@pytest.mark.parametrize('invalid_usage',[{}, {'prompt_tokens':True,'completion_tokens':3,'total_tokens':4},
    {'prompt_tokens':7,'completion_tokens':3,'total_tokens':11}])
def test_invalid_usage_is_not_saved_as_billable_fact(controlled,invalid_usage):
    _,permit,agent,start=controlled;r=api_reply(invalid_usage);model=start([r])
    try:
        with pytest.raises(ModelError,match='BUDGET_INVALID_USAGE'):call(model,agent)
        d=failure_record(permit.parent)
        assert d['stage']=='usage_settlement' and d['validated_usage'] is None
        assert model.ledger.snapshot()['attempts'][0]['cost_micro_cny'] is None
    finally:model.close()


def test_diagnostic_write_failure_keeps_primary_rejection_and_stops(controlled,monkeypatch):
    _,permit,agent,start=controlled;r=tool_reply();r['choices'][0]['message']['tool_calls'][0]['index']=True
    model=start([r]);write=egress.private_write
    def fault(path,data):
        if str(path).endswith('.response-failure.json'):raise OSError('SYNTHETIC_PRIVATE_ERROR')
        return write(path,data)
    monkeypatch.setattr(egress,'private_write',fault)
    try:
        with pytest.raises(ModelError,match='W06_EGRESS_TOOL_CALL'):call(model,agent)
        assert model.failure_code=='W06_EGRESS_TOOL_CALL'
        assert model.diagnostic_failure_code=='W06_RESPONSE_DIAGNOSTIC_WRITE_FAILED'
        assert model.ledger.snapshot()['stop_code']=='W06_EGRESS_TOOL_CALL'
        assert not list(permit.parent.glob('*.response-failure.json'))
    finally:model.close()


def test_receipt_write_failure_keeps_settlement_and_stops(controlled,monkeypatch):
    _,permit,agent,start=controlled;model=start([api_reply()]);write=egress.private_write
    def fault(path,data):
        if str(path).endswith('.receipt.json'):raise OSError('SYNTHETIC_PRIVATE_ERROR')
        return write(path,data)
    monkeypatch.setattr(egress,'private_write',fault)
    try:
        with pytest.raises(OSError):call(model,agent)
        s=model.ledger.snapshot()
        assert s['stopped'] and s['spent_micro_cny']==38 and s['reserved_micro_cny']==0
        d=failure_record(permit.parent)
        assert d['stage']=='response_receipt' and d['ledger_settled'] is True
        assert 'SYNTHETIC_PRIVATE_ERROR' not in json.dumps(d)
    finally:model.close()


def test_free_text_exception_reason_is_never_copied_to_diagnostic(controlled,monkeypatch):
    _,permit,agent,start=controlled;model=start([api_reply()]);write=egress.private_write
    class Fault(OSError):
        reason='SYNTHETIC_PRIVATE_EXCEPTION_REASON'
        position='SYNTHETIC_PRIVATE_POSITION'
    def fault(path,data):
        if str(path).endswith('.receipt.json'):raise Fault('SYNTHETIC_PRIVATE_ERROR')
        return write(path,data)
    monkeypatch.setattr(egress,'private_write',fault)
    try:
        with pytest.raises(OSError):call(model,agent)
        d=failure_record(permit.parent)
        assert d['reason']=='validation_or_evidence_failed' and d['call_position'] is None
    finally:model.close()


def test_unknown_message_keys_and_finish_values_do_not_leak(controlled):
    _,permit,agent,start=controlled;r=api_reply(finish='SYNTHETIC_PRIVATE_FINISH')
    r['choices'][0]['message']['SYNTHETIC_PRIVATE_KEY']='SYNTHETIC_PRIVATE_VALUE'
    model=start([r])
    try:
        with pytest.raises(ModelError,match='W06_INVALID_MODEL_RESPONSE'):call(model,agent)
        d=failure_record(permit.parent)
        assert d['reason']=='message_fields'
        assert d['shape']['message']['unknown_field_count']==1
        assert 'SYNTHETIC_PRIVATE' not in json.dumps(d)
    finally:model.close()
