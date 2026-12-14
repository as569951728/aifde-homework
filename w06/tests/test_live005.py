"""Original A2 evidence exposes a grounded answer to the wrong task."""
from pathlib import Path
import json
import pytest
from fde_product.w05.contracts import CohortRequest
from test_live002_003 import agent
from fde_product.w06.member_task import explicit_member_task

def historical():
    return json.loads((Path(__file__).parent/'fixtures/live005-a2.json').read_text())

def task():
    return {'member_ids':['U000d237dd3079fe7544bfefa'],
            'tools':['get_member','member_relations'],
            'parameters':{'reference_date':'2026-09-01','channel':'telephone','dormant_days':60},
            'exclusive':True}

def test_original_wrong_task_is_not_grounded_as_requested_details():
    f=historical();a=agent();a.current_member_task=task()
    assert a.validate_final_answer(f['original_observed_result'],f['observations']) == (
        False,'TASK_REQUIRED_TOOL_EVIDENCE_MISSING')

def test_original_cohort_contract_is_still_strict():
    with pytest.raises(ValueError,match='METRIC_FILTER_REQUIRED'):
        CohortRequest.model_validate(historical()['wrong_args'])

def test_original_current_turn_obligation_is_not_a_cohort():
    assert explicit_member_task(historical()['question']) == task()

@pytest.mark.parametrize('text', [
    '继续', '查询全公司净销售额', '查看上一轮会员资料',
    '不要查询会员U000d237dd3079fe7544bfefa的资料和关联记录',
    '请不要查询会员U000d237dd3079fe7544bfefa的资料和关联记录',
    '请筛选并给出有依据的运营建议，逐个候选取得详情和关联记录',
])
def test_no_explicit_affirmative_member_task_is_not_guessed(text):
    assert explicit_member_task(text) is None

def test_multiple_members_and_mixed_task_remain_explicit():
    other='U000640018b589ff6a8c41569'
    t=explicit_member_task('查询会员'+task()['member_ids'][0]+'和'+other+'的详情和关联记录，同时查询全公司指标。')
    assert t['member_ids']==task()['member_ids']+[other]
    assert not t['exclusive'] and t['parameters']=={}

def test_a_member_in_a_prohibition_is_not_added_to_queries():
    t=explicit_member_task('查询会员'+task()['member_ids'][0]+'的详情，请不要查询会员U000640018b589ff6a8c41569的关联记录。')
    assert t['member_ids']==task()['member_ids'] and t['tools']==['get_member']

@pytest.mark.parametrize('change', ['member','date','relation-missing','no-evidence'])
def test_wrong_or_missing_current_detail_is_not_sufficient(change):
    a=agent();a.current_member_task=task();mid=task()['member_ids'][0]
    obs=[{'name':tool,'args':{'member_id':mid,**(task()['parameters'] if tool=='get_member' else {})},
          'result':{'status':'ok','member_id':mid,'evidence_id':tool}} for tool in task()['tools']]
    if change=='member':obs[0]['result']['member_id']='Uanother'
    elif change=='date':obs[0]['args']['reference_date']='2026-08-01'
    elif change=='relation-missing':obs.pop()
    else:obs[0]['result'].pop('evidence_id')
    assert a.validate_final_answer({'status':'incomplete','evidence_ids':['get_member','member_relations']},obs)==(False,'TASK_REQUIRED_TOOL_EVIDENCE_MISSING')

def test_incomplete_still_cites_both_requested_queries():
    a=agent();a.current_member_task=task();mid=task()['member_ids'][0]
    obs=[{'name':tool,'args':{'member_id':mid,**(task()['parameters'] if tool=='get_member' else {})},
          'result':{'status':'unknown','member_id':mid,'evidence_id':tool}} for tool in task()['tools']]
    assert a.validate_final_answer({'status':'incomplete','evidence_ids':['get_member']},obs)==(False,'TASK_REQUIRED_CITATION_MISSING')
