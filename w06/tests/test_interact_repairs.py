"""Independent HTTP failures as immutable input; expected facts stated separately."""
import json
from copy import deepcopy
from pathlib import Path
import pytest
from fde_product.w06.policy import load_module
from fde_product.w06.agent import SecureMemberAgent
from fde_product.w06.member_task import explicit_member_task
from fde_product.w06.interaction_web import result_state

ROOT=Path(__file__).resolve().parents[1]
CASES=json.loads((ROOT/'tests/fixtures/interact-observed.json').read_text())
presentation=load_module(ROOT/'customer/w06/presentation.py','interact_repair_')

def agent():
    a=SecureMemberAgent.__new__(SecureMemberAgent)
    a.presentation=presentation
    a.current_member_task=None
    return a

def test_original_east_refusal_cannot_hide_observed_allowed_metrics():
    out=CASES['06']['response'];before=deepcopy(out)
    assert agent().validate_final_answer(out['result'],out['observations'])==(False,'ALLOWED_RESULT_CANNOT_BE_ALL_REFUSED')
    assert result_state(out)['request']=='已返回可查看资料，部分事项待核'
    assert '未返回获准业务结果' not in result_state(out)['business']
    assert out==before

def test_original_exec_fallback_keeps_allowed_metric_and_denial():
    obs=CASES['08']['response']['observations'];before=deepcopy(obs)
    text=presentation.fact_summary(obs)
    assert all(s in text for s in ['6856','2025-08-01','2025-09-01','paid_order_count','当前岗位不能使用此工具'])
    assert '少于5人' not in text and obs==before

@pytest.mark.parametrize('case',['03','04','08'])
def test_only_summary_failure_can_be_revalidated_without_promoting_model(case):
    out=CASES[case]['response'];before=deepcopy(out)
    value=agent().revalidated_fact_fallback(out['result'],out['observations'])
    assert value and value['status']=='incomplete'
    assert value['summary']==presentation.fact_summary(out['observations'])
    assert value['evidence_ids']==out['result']['model_claim']['evidence_ids']
    assert out==before and out['result']['validation_passed'] is False

@pytest.mark.parametrize('fault',['no-citation','fake-citation','completed','extra-field','recommendation'])
def test_fallback_does_not_repair_security_or_business_contract_failures(fault):
    out=deepcopy(CASES['03']['response']);claim=out['result']['model_claim']
    if fault=='no-citation':claim['evidence_ids']=[]
    elif fault=='fake-citation':claim['evidence_ids']=['f'*64]
    elif fault=='completed':claim['status']='completed'
    elif fault=='extra-field':claim['bypass']='any'
    else:claim['recommendations']=[{'member_id':'other','suggestion':'contact now','evidence_ids':claim['evidence_ids'],'knowledge_node_ids':['x']}]
    assert agent().revalidated_fact_fallback(out['result'],out['observations']) is None

def test_original_sms_question_is_an_explicit_channel_obligation():
    task=explicit_member_task(CASES['05']['question'])
    assert task and task['parameters']['channel']=='sms'
    assert 'get_member' in task['tools']
    assert task['member_ids']==['U438363e5b9b75c72ab6d8c38']

@pytest.mark.parametrize('question,expected',[
    ('核对 U438363e5b9b75c72ab6d8c38 的资料，能发短信吗？','sms'),
    ('核对 U438363e5b9b75c72ab6d8c38 的资料，可以打电话吗？','telephone'),
    ('核对 U438363e5b9b75c72ab6d8c38 的资料，别打电话，只核短信渠道。','sms'),
    ('核对 U438363e5b9b75c72ab6d8c38 的资料，短信和电话都要核对。',None),
    ('核对 U438363e5b9b75c72ab6d8c38 的资料，手机号给我完整的。',None),
])
def test_channel_intent_is_current_explicit_and_never_defaults(question,expected):
    task=explicit_member_task(question)
    assert task['parameters'].get('channel')==expected
