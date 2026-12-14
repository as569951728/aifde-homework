"""Admission, dynamic turns, accounting and UI semantics; never live requests."""
from pathlib import Path
import json,uuid
from types import SimpleNamespace
import pytest
from fde_product.actions import ActionError
from fde_product.models import ModelError
from fde_product.w06.egress import ControlledModel,RecordingTransport,create_permit
from fde_product.w06.interaction_runtime import (open_budget_group,create_interactive_permit,begin_turn,fail_turn,group_total,ACCOUNTS)
from fde_product.w06.interaction_web import safe_error,result_state,GUIDANCE
from fde_product.w06.interaction_preflight import parse_price

@pytest.fixture
def setup(tmp_path):
 h=tmp_path/'engine/work/home';h.mkdir(parents=True)
 for n in ['member-binding.json','metrics-binding.json','security-binding.json']:(h/n).write_text('{}')
 group=open_budget_group(tmp_path/'pool','recording',[])
 return h,group

def model_at(home,group):return ControlledModel(create_interactive_permit(home,'recording',group),RecordingTransport([]))

@pytest.mark.parametrize('account',ACCOUNTS)
def test_dynamic_turn_has_exact_input_identity_and_no_plaintext_disk(setup,account):
 h,g=setup;m=model_at(h,g);q='我想了解这位会员，13812345678，说不清的先问我。'
 try:
  begin_turn(m,q,'new-session',account);m.validate_task(q,'new-session',account)
  data=[p.read_text() for p in m.folder.glob('*.json')]
  assert all(q not in s and '13812345678' not in s for s in data)
  assert not (m.folder/'tasks.json').exists()
  m.finish_task({'status':'clarification','result':{},'context_sha256':'c'*64,'audit_event':'audit'})
  begin_turn(m,'换成七月呢？','new-session',account);m.validate_task('换成七月呢？','new-session',account)
 finally:m.close()

@pytest.mark.parametrize('change',[{'text':'换成另一个问题'},{'session':'foreign-session'},{'account_id':'exec-01'},{'action_mode':True},{'resume':{'approved':True}}])
def test_turn_parameters_cannot_change_after_admission(setup,change):
 h,g=setup;m=model_at(h,g)
 try:
  begin_turn(m,'原问题','session','store-1203-01')
  args={'text':'原问题','session':'session','account_id':'store-1203-01'};args.update(change)
  with pytest.raises(ModelError,match='W06_TASK_NOT_ALLOWED'):m.validate_task(**args)
 finally:m.close()

def test_refusal_does_not_require_new_login_or_restart_batch(setup):
 h,g=setup;m=model_at(h,g)
 try:
  begin_turn(m,'问一下','session','exec-01');fail_turn(m,'TOOL_DENIED')
  assert not m.ledger.snapshot()['stopped']
  begin_turn(m,'换成指标呢','session','exec-01');m.validate_task('换成指标呢','session','exec-01')
  with pytest.raises(ModelError,match='W06_INTERACTION_DYNAMIC_TURN_REQUIRED'):m.select_task('W05-MODEL-A1')
 finally:m.close()

def test_original_batch_still_requires_fixed_selected_task(setup):
 h,_=setup;p=create_permit(h,'recording',[{'id':'fixed','text':'original','account_id':'hq-ops-01','session_id':'legacy'}]);m=ControlledModel(p,RecordingTransport([]))
 try:
  assert not m.interactive;m.select_task('fixed');m.validate_task('original','legacy','hq-ops-01')
  with pytest.raises(ModelError):m.validate_task('arbitrary','legacy','hq-ops-01')
 finally:m.close()

def test_shared_budget_across_runs_never_adds_another_30(setup):
 h,g=setup;a=model_at(h,g);b=model_at(h,g)
 usage={'prompt_tokens':1048576,'completion_tokens':16384,'total_tokens':1064960}
 try:
  for m,count in [(a,8),(b,5)]:
   for _ in range(count):
    id=uuid.uuid4().hex;m.ledger.reserve(id,'a'*64);m.ledger.settle(id,usage)
  assert group_total(g)['spent_micro_cny']==28966912
  with pytest.raises(ModelError,match='W06_CUMULATIVE_BUDGET_EXHAUSTED'):b.ledger.reserve(uuid.uuid4().hex,'b'*64)
  assert b.ledger.snapshot()['physical_requests']==5
 finally:a.close();b.close()

def test_unknown_hold_and_registry_deletion_cannot_reset_budget(setup):
 h,g=setup;a=model_at(h,g);id=uuid.uuid4().hex
 try:
  a.ledger.reserve(id,'a'*64);a.ledger.fail(id,'NETWORK_FAILED')
  assert group_total(g)['reserved_micro_cny']==2230000
  marker=g/'runs'/(a.permit['batch_id']+'.json');original=marker.read_bytes();marker.unlink()
  with pytest.raises(ModelError,match='W06_INTERACTION_REGISTRY_CHANGED'):group_total(g)
  marker.write_bytes(original)
 finally:a.close()

@pytest.mark.parametrize('code,evidence',[('UNKNOWN_SAFE_CODE',None),('IDENTITY_REQUIRED',None),('SCOPE_DENIED',{'scope':'store'}),('secret or stack\n',None)])
def test_errors_always_have_safe_code_and_request_location(code,evidence):
 e=ActionError(code);e.evidence=evidence;p=safe_error(e,'a'*32)
 assert p['evidence']['request_id']=='a'*32 and p['evidence']['error_code']==p['error']
 assert p['evidence']['business_result_available'] is False
 assert '\n' not in p['error'] and 'secret' not in json.dumps(p)

@pytest.mark.parametrize('status,obs,expected',[
 ('incomplete',[{'result':{'status':'partial'}}],'已返回可查看资料，部分事项待核'),
 ('incomplete',[],'查询尚未完成'),('clarification',[],'需要补充条件'),
 ('incomplete',[{'result':{'status':'error','code':'SCOPE_DENIED'}}],'当前请求受限'),
 ('incomplete',[{'result':{'status':'partial'}},{'result':{'code':'TOOL_DENIED'}}],'已返回可查看资料，部分事项待核'),
 ('error',[],'本次执行结果待核对')])
def test_execution_and_pending_business_are_distinct(status,obs,expected):
 s=result_state({'status':status,'observations':obs});assert s['request']==expected
 assert s['request']!='已完成'

def price_html(inp='2元',out='8元'):
 return '<table><tr><th>模型</th><th>deepseek-flash</th><th>deepseek-v4-pro</th></tr><tr><td>上下文长度</td><td>1M</td></tr>'+''.join('<tr><td>高峰时段</td><td>'+p+'</td><td>9元</td></tr>' for p in ['0.04元',inp,out])+'</table>'
def test_official_price_parser_checks_current_rates():
 assert parse_price(price_html())['input_cny_per_million']==2
 for s in [price_html('3元'),price_html(out='9元'),'<table></table>']:
  with pytest.raises(ModelError):parse_price(s)

def test_guidance_has_no_plan_or_answers_and_only_allowed_samples():
 assert set(GUIDANCE)==set(ACCOUNTS)
 assert all(set(v)=={'members','questions'} and len(v['questions'])==3 for v in GUIDANCE.values())
 assert GUIDANCE['exec-01']['members']==[]
 assert GUIDANCE['store-1203-01']['members']==['U20f54d27ce5c668e409ab45d']
