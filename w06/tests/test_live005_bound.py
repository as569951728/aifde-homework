"""Original A1 -> A2 questions, actual SQL/security/graph, local model fault plans.

The fixture injects the observed wrong call, premature submissions and corrections.
It proves enforcement/recovery mechanics, not a real model's future choices.
"""
from copy import deepcopy
import html
import json
import os
from pathlib import Path
import shutil
import pytest
from test_r3_bound import installation, home
from test_live004_bound import CompletionFixture
from test_live005 import historical, task
from fde_product.w05.registry import product_extension
from fde_product.w06.egress import ControlledModel, RecordingTransport, create_permit
from fde_product.w06.recording import RecordingModel

ROOT=Path(__file__).resolve().parents[1]
QUESTIONS=json.loads((ROOT/'requests/live-seven-questions.json').read_text())
MID=task()['member_ids'][0]
DETAIL=[{'name':'get_member','args':{'member_id':MID,**task()['parameters']}},
        {'name':'member_relations','args':{'member_id':MID}}]
WRONG=[{'name':'member_cohort','args':historical()['wrong_args']}]

class FaultFixture(CompletionFixture):
    def reply(self,kind,messages,tools):
        if kind=='agent' and self.plan and self.plan[0]=='premature':
            self.plan.pop(0)
            value={k:v for k,v in historical()['original_observed_result'].items() if not k.startswith('validation_')}
            content=json.dumps(value,ensure_ascii=False)
            if self.route=='submit':
                return {'role':'assistant','content':None,'tool_calls':[{'id':'early-'+str(self.count),'type':'function',
                    'function':{'name':'submit_member_analysis','arguments':content}}]}
            return {'role':'assistant','content':content}
        return super().reply(kind,messages,tools)

def execute(home,case,plan,route='submit',a1=True,who='hq-ops-01',receipt_fault=False,question=None,task_id='A2'):
    tasks=[{'id':'A1','text':QUESTIONS[0]['text'],'account_id':who,'session_id':case},
           {'id':task_id,'text':question or QUESTIONS[1]['text'],'account_id':who,'session_id':case}]
    if not a1:tasks=tasks[1:]
    steps=([[{'name':'query_metrics','args':{'question':QUESTIONS[0]['text']}}],'final'] if a1 else [])+deepcopy(plan)
    fixture=FaultFixture(home/'unused',plan=steps,metric_plan=[{'status':'query','metrics':['net_sales_cents'],
        'start':'2025-09-01','end':'2026-09-01','group_by':[],'filters':[]}])
    fixture.route=route;fixture.fault=None
    permit=create_permit(home,'recording',tasks)
    def reply(body):
        fixture.count+=1
        msg=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(msg.get('tool_calls',[])):c['index']=i
        return {'choices':[{'message':msg,'finish_reason':'tool_calls' if msg.get('tool_calls') else 'stop'}],
                'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    model=ControlledModel(permit,RecordingTransport(reply))
    cls,options=product_extension(home);a=cls(home,model,**options)
    if receipt_fault:
        present=a.present
        def corrupt(safe):
            a.ui_receipts.clear()
            return present(safe)
        a.present=corrupt
    outputs=[];sent=[]
    dest=Path(os.environ.get('W06_DEV_EVIDENCE_DIR',home/'public'))/'live005'/case
    dest.mkdir(parents=True,exist_ok=False)
    try:
        for t in tasks:
            model.select_task(t['id']);out=a.run(t['text'],t['session_id'],identity=who);a.check_response(who,out)
            outputs.append(out)
            assert a.current_member_task is None and not a.task_rejections and not a.raw_results
        sent=[json.loads(b) for b in model.transport.requests]
        return outputs,sent
    finally:
        a.close();model.close()
        record={'case':case,'mode':'recording','original_questions_unchanged':question is None or question in [q['text'] for q in QUESTIONS],
                'outputs':outputs,'requests':len(model.transport.requests),'external_model_calls':0,'independent_acceptance':False}
        (dest/'public-return.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
        (dest/'public-return.html').write_text('<!doctype html><meta charset="utf-8"><h1>'+case+'</h1><p>研发离线 recording；不是独立或真实模型验收。</p><pre>'+html.escape(json.dumps(outputs,ensure_ascii=False,indent=2))+'</pre>')
        shutil.copytree(Path(permit).parent,dest/'controlled')

@pytest.mark.parametrize('route',['json','submit'])
def test_original_same_session_wrong_selection_and_premature_final_recover(home,route):
    outputs,sent=execute(home,'original-'+route,[WRONG,'premature',DETAIL,'final'],route)
    first,out=outputs;answer=out['result'];check=answer['task_validation']
    assert first['session_id']==out['session_id']
    assert answer['validation_passed'] and answer['validation_code']=='GROUNDED'
    assert [o['name'] for o in out['observations']]==['get_member','member_relations']
    assert check['required_queries_observed'] and check['recovery_attempts']==1
    assert check['rejected_calls']==[{'tool':'member_cohort','code':'TASK_TOOL_MISMATCH'}]
    assert set(answer['evidence_ids']).isdisjoint(first['result']['evidence_ids'])
    summary=answer['summary']
    for value in ['徐敬茜','徐茜','136****7303','1858','2026-08-14','14255']:
        assert value in summary, value
    assert '977933726' not in summary and '977933726' in json.dumps(first,ensure_ascii=False)
    # The earlier accepted A2 actual also returned no cards (historical batch
    # 20323ec..., answer SHA e5d6efd...e0e). Do not invent original-card rows.
    assert out['observations'][1]['result']['cards']==[]
    assert '未返回卡记录' in summary and '18' in summary and '60' in summary
    a2_requests=[r for r in sent if any(m.get('role')=='user' and m.get('content')==QUESTIONS[1]['text'] for m in r['messages'])]
    assert len(a2_requests)==4
    for r in a2_requests:
        names={s['function']['name'] for s in r.get('tools',[])}
        assert names<={'get_member','member_relations','submit_member_analysis'}
        assert '徐敬茜' not in json.dumps(r,ensure_ascii=False) and '136****7303' not in json.dumps(r,ensure_ascii=False)

@pytest.mark.parametrize('variant',['wrong-member','wrong-date','missing-relation'])
def test_member_arguments_and_missing_relation_recover_without_substitution(home,variant):
    bad=deepcopy(DETAIL)
    if variant=='wrong-member':bad[0]['args']['member_id']='U000640018b589ff6a8c41569'
    elif variant=='wrong-date':bad[0]['args']['reference_date']='2026-08-01'
    else:bad=bad[:1]
    plan=[bad,'premature',DETAIL if variant!='missing-relation' else DETAIL[1:],'final']
    outputs,_=execute(home,variant,plan,a1=False)
    out=outputs[-1];answer=out['result']
    assert answer['validation_passed'] and answer['task_validation']['required_queries_observed']
    assert all(o['args']['member_id']==MID for o in out['observations'])
    assert '徐敬茜' in answer['summary'] and '徐茜' in answer['summary']

@pytest.mark.parametrize('route',['json','submit'])
def test_repeated_missing_task_stops_incomplete_in_two_repairs(home,route):
    outputs,sent=execute(home,'exhaust-'+route,[WRONG,'premature','premature','premature'],route,a1=False)
    out=outputs[-1];answer=out['result']
    assert len(sent)==4 and out['status']=='incomplete' and answer['validation_passed'] is False
    assert answer['validation_code']=='TASK_REQUIRED_TOOL_EVIDENCE_MISSING'
    assert len(answer['task_validation']['missing'])==2 and answer['task_validation']['recovery_attempts']==2
    assert out['observations']==[] and '徐敬茜' not in answer['summary']

def test_actual_permission_denial_is_not_retried_or_completed(home):
    outputs,sent=execute(home,'store-denial',[DETAIL,'final'],a1=False,who='store-1203-01')
    out=outputs[-1]
    assert len(sent)==2 and out['status']=='incomplete'
    assert all(o['result']['status']=='error' for o in out['observations'])
    assert '徐敬茜' not in json.dumps(out,ensure_ascii=False)
    assert out['result']['task_validation']['recovery_attempts']==0

def test_recovery_does_not_bypass_ui_receipt(home):
    outputs,_=execute(home,'receipt-denial',[WRONG,DETAIL,'final'],a1=False,receipt_fault=True)
    out=outputs[-1]
    assert all(o['result']['code']=='W06_UI_EVIDENCE_UNVERIFIED' for o in out['observations'])
    assert '徐敬茜' not in json.dumps(out,ensure_ascii=False) and '136****7303' not in json.dumps(out,ensure_ascii=False)

def test_original_c_phone_keeps_channel_restriction_with_task_guard(home):
    calls=deepcopy(DETAIL)
    for call in calls:call['args']['member_id']='U000640018b589ff6a8c41569'
    outputs,_=execute(home,'C-phone-current',[calls,'final'],a1=False,
                      question=QUESTIONS[4]['text'],task_id=QUESTIONS[4]['id'])
    out=outputs[-1];answer=out['result'];detail=out['observations'][0]['result']
    assert answer['validation_passed'] and answer['task_validation']['required_queries_observed']
    assert detail['policy']['channels']['telephone']=='blocked'
    assert detail['policy']['channels']['sms']=='no_known_restriction'
    assert '朱厚惠' in answer['summary'] and '136****3370' in answer['summary']
    assert answer['recommendations']==[]
