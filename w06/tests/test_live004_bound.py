"""Bound SQL/Agent/UI regression; only the external model is a recording fixture.

No production validation or projection is stubbed. Receipt faults are inserted
at the presentation boundary to prove that an incomplete answer is not a bypass.
"""
from copy import deepcopy
import html
import json
import os
from pathlib import Path
from test_r3_bound import installation, home
from test_live003_agent import ContractFixture
from test_live004 import historical
from fde_product.w05.registry import product_extension
from fde_product.w06.egress import ControlledModel, RecordingTransport, create_permit
from fde_product.w06.recording import RecordingModel

class CompletionFixture(ContractFixture):
    def reply(self,kind,messages,tools):
        if kind!='agent' or self.plan and self.plan[0]!='final':return RecordingModel.reply(self,kind,messages,tools)
        if self.plan:self.plan.pop(0)
        schema=next(t['function']['parameters'] for t in tools if t['function']['name']=='submit_member_analysis')
        value={}
        for name in schema['required']:
            spec=schema['properties'][name]
            if 'const' in spec:value[name]=deepcopy(spec['const'])
            elif name=='status':value[name]='completed'
            elif name=='summary':value[name]='本轮查数已返回，数值及口径见当轮工具证据。'
            elif name=='evidence_ids':value[name]=deepcopy(spec['items']['enum'])
            elif name=='task_scope':value[name]={'recommendations_requested':False,'statement':'只读核对，不要建议'}
            elif spec.get('type')=='array':value[name]=[]
            else:raise AssertionError(name)
        # Prefer completion when allowed. Thus the old loose schema reproduces
        # the real failure instead of a fixture that always chooses incomplete.
        value['status']=schema['properties']['status'].get('const','completed')
        if self.fault=='completed':value['status']='completed'
        if self.fault=='no-citation':value['evidence_ids']=[]
        if self.fault=='old-citation':value['evidence_ids']=[historical()['previous_task_evidence_id']]
        if self.fault=='fake-citation':value['evidence_ids']=['not-observed']
        content=json.dumps(value,ensure_ascii=False)
        if self.route=='submit':
            return {'role':'assistant','content':None,'tool_calls':[{'id':'final-'+str(self.count),'type':'function',
                'function':{'name':'submit_member_analysis','arguments':content}}]}
        return {'role':'assistant','content':content}

def test_current_unknown_public_release_and_receipt_guards(home):
    dest=Path(os.environ.get('W06_DEV_EVIDENCE_DIR',home/'public'))/'live004'
    dest.mkdir(parents=True,exist_ok=False)
    plan=[[{'name':o['name'],'args':o['args']} for o in historical()['observations']],'final']
    rows=[];agent=None
    def run(case,route='json',fault=None):
        nonlocal agent
        task={'id':case,'text':historical()['question'],'account_id':'hq-ops-01','session_id':case}
        permit=create_permit(home,'recording',[task]);fixture=CompletionFixture(home/'unused',plan=deepcopy(plan))
        fixture.route=route;fixture.fault=fault
        def reply(body):
            fixture.count+=1
            message=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
            for i,call in enumerate(message.get('tool_calls',[])):call['index']=i
            return {'choices':[{'message':message,'finish_reason':'tool_calls' if message.get('tool_calls') else 'stop'}],
                    'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
        model=ControlledModel(permit,RecordingTransport(reply));model.select_task(case)
        if agent is None:
            cls,options=product_extension(home);agent=cls(home,model,**options)
        else:agent.model.inner=model
        present=type(agent).present
        def checked_present(safe):
            if fault in ('missing-receipt','forged-receipt','old-session','cross-account'):
                for call_id,(tool,args,raw) in agent.raw_results.items():
                    policy=agent.member_service.policy_for(agent.current_identity)
                    if fault=='missing-receipt':agent.ui_receipts.pop(call_id,None)
                    elif fault=='forged-receipt':agent.ui_receipts[call_id]='invalid'
                    else:
                        who=agent.current_identity;session=agent.current_session
                        if fault=='cross-account':who={**who,'account_id':'exec-01'}
                        else:session='earlier-session'
                        agent.ui_receipts[call_id]=policy._observation_receipt(who,session,tool,args,raw)
            return present(agent,safe)
        agent.present=checked_present
        try:
            out=agent.run(task['text'],case,identity=task['account_id']);agent.check_response(task['account_id'],out)
            requests=[json.loads(b) for b in model.transport.requests];answer=out['result']
            record={'case':case,'route':route,'fault':fault,'output':out,'permit':str(permit),'requests':len(requests),
                    'external_model_calls':0,'independent_acceptance':False}
            (dest/(case+'.json')).write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
            (dest/(case+'.html')).write_text('<!doctype html><meta charset="utf-8"><h1>'+case+'</h1><p>离线 recording 公开返回，不是独立或真实模型验收。</p><pre>'+html.escape(json.dumps(answer,ensure_ascii=False,indent=2))+'</pre>')
            assert len(requests)==2 and out['status']=='incomplete'
            assert not agent.raw_results and not agent.ui_receipts and agent.current_identity is None
            outbound=json.dumps(requests,ensure_ascii=False)
            assert '萧若曼' not in outbound and '186****2607' not in outbound
            if fault is None:
                assert answer['validation_passed'] is True and answer['validation_code']=='GROUNDED'
                assert '萧若曼' in answer['summary'] and '186****2607' in answer['summary']
                assert '会员代号-' not in answer['summary'] and '手机字段按当前去向隐藏' not in answer['summary']
                detail=out['observations'][0]['result']
                assert detail['status']=='unknown'
                assert detail['policy']['channels']=={'telephone':'unknown','sms':'unknown'}
                assert detail['recommendation_allowed'] is False
                assert answer['recommendations']==[] and 'DNC_SCOPE_UNCONFIRMED' in answer['summary']
            else:
                assert '萧若曼' not in answer['summary'] and '186****2607' not in answer['summary']
                if fault.endswith('receipt') or fault in ('old-session','cross-account'):
                    assert all(o['result']['code']=='W06_UI_EVIDENCE_UNVERIFIED' for o in out['observations'])
                    assert '萧若曼' not in json.dumps(out,ensure_ascii=False)
                else:assert answer['validation_passed'] is False
            rows.append({'case':case,'route':route,'fault':fault,'status':'passed','requests':len(requests)})
        finally:model.close()
    try:
        for route in ('json','submit'):
            run('C-unknown-'+route,route)
            run('reject-completed-'+route,route,'completed')
        for fault in ('no-citation','fake-citation','old-citation','missing-receipt','forged-receipt','old-session','cross-account'):
            run('reject-'+fault,'submit',fault)
    finally:
        if agent:agent.close()
        (dest/'results.json').write_text(json.dumps({'cases':rows,'external_model_calls':0,'live_permits_created':0},ensure_ascii=False,indent=2)+'\n')
    assert len(rows)==11

def test_a1_a2_same_session_switch_c_phone_and_buyer(home):
    # One new recording batch; A1 and A2 really share the same checkpoint session.
    tasks=[{'id':case,'text':text,'account_id':'hq-ops-01','session_id':session} for case,text,session in [
        ('A1','2025-09-01至2026-09-01全公司净销售额','switch'),
        ('A2','切换会员资料，不要沿用全公司指标','switch'),
        ('C-phone','核对电话限制与等级冲突','phone'),
        ('E-buyer','核对财务实体购买人数，精确自然人数仍待核','buyer')]]
    detail=lambda mid:[{'name':'get_member','args':{'member_id':mid,'reference_date':'2026-09-01','channel':'telephone','dormant_days':60}},
                       {'name':'member_relations','args':{'member_id':mid}}]
    plan=[[{'name':'query_metrics','args':{'question':tasks[0]['text']}}],'final',
          detail('U000d237dd3079fe7544bfefa'),'final',detail('U000640018b589ff6a8c41569'),'final',
          [{'name':'query_metrics','args':{'question':'2025-09-01至2026-09-01全公司购买人数'}}],'final']
    metric_plan=[{'status':'query','metrics':[metric],'start':'2025-09-01','end':'2026-09-01','group_by':[],'filters':[]} for metric in ['net_sales_cents','buyer_count']]
    permit=create_permit(home,'recording',tasks);fixture=CompletionFixture(home/'unused',plan=plan,metric_plan=metric_plan)
    fixture.route='submit';fixture.fault=None
    def reply(body):
        fixture.count+=1
        msg=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(msg.get('tool_calls',[])):c['index']=i
        return {'choices':[{'message':msg,'finish_reason':'tool_calls' if msg.get('tool_calls') else 'stop'}],
                'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    model=ControlledModel(permit,RecordingTransport(reply));cls,options=product_extension(home);a=cls(home,model,**options)
    dest=Path(os.environ.get('W06_DEV_EVIDENCE_DIR',home/'public'))/'associated-switch';dest.mkdir(parents=True,exist_ok=False)
    rows=[];a1_ids=[]
    try:
        for task in tasks:
            model.select_task(task['id']);out=a.run(task['text'],task['session_id'],identity=task['account_id']);a.check_response(task['account_id'],out)
            (dest/(task['id']+'.json')).write_text(json.dumps({'task':task,'output':out,'permit':str(permit),'mode':'recording'},ensure_ascii=False,indent=2)+'\n')
            ans=out['result'];assert ans['validation_passed'] is True
            if task['id']=='A1':
                assert '977933726' in json.dumps(out['observations'])
                a1_ids=ans['evidence_ids']
            elif task['id']=='A2':
                assert not set(a1_ids)&set(ans['evidence_ids'])
                assert '977933726' not in json.dumps(ans)
                assert all(x in ans['summary'] for x in ['徐敬茜','徐茜','136****7303','14255','2026-08-14'])
            elif task['id']=='C-phone':
                assert all(x in ans['summary'] for x in ['朱厚惠','136****3370','普通','银卡'])
                assert out['observations'][0]['result']['policy']['channels']['telephone']=='blocked'
            else:
                assert ans['summary'].startswith('本轮购买财务实体数（buyer_count）为 46058。')
                assert '不是已确认自然人数' in ans['summary'] and out['status']=='incomplete'
            rows.append({'case':task['id'],'status':'passed'})
        outbound=b''.join(model.transport.requests).decode()
        assert all(x not in outbound for x in ['徐敬茜','徐茜','136****7303','朱厚惠','136****3370'])
    finally:
        a.close();model.close()
        (dest/'results.json').write_text(json.dumps({'cases':rows,'request_count':len(model.transport.requests),'external_model_calls':0},ensure_ascii=False,indent=2)+'\n')
    assert len(rows)==4
