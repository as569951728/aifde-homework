"""Actual secure Agent + dynamic permits. Recording plans are test-only, not NL proof."""
import json,os,shutil
from pathlib import Path
import pytest
from test_r3_bound import installation,home
from test_live005_bound import FaultFixture
from test_sc02_bound import evidence
from fde_product.w05.registry import product_extension
from fde_product.w06.egress import ControlledModel,RecordingTransport
from fde_product.w06.interaction_runtime import open_budget_group,create_interactive_permit,InteractiveApplication
from fde_product.w06.interaction_web import GUIDANCE,result_state

def application(home,steps,metric_plan=None):
    fixture=FaultFixture(home/'unused',plan=steps,metric_plan=metric_plan or [])
    fixture.route='submit';fixture.fault=None
    def reply(body):
        fixture.count+=1
        msg=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(msg.get('tool_calls',[])):c['index']=i
        return {'choices':[{'message':msg,'finish_reason':'tool_calls' if msg.get('tool_calls') else 'stop'}],
                'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    group=open_budget_group(home/'interaction-pool','recording',[])
    permit=create_interactive_permit(home,'recording',group)
    model=ControlledModel(permit,RecordingTransport(reply))
    cls,options=product_extension(home);agent=cls(home,model,**options)
    try:return InteractiveApplication(agent,model)
    except BaseException:agent.close();model.close();raise

@pytest.mark.parametrize('account',['store-1203-01','store-9895-01','store-1004-01'])
def test_dynamic_store_followup_and_current_member(home,account):
    ids=GUIDANCE[account]['members'];first=ids[0];last=ids[-1]
    app=application(home,[[{'name':'get_member','args':{'member_id':first,'channel':'sms'}}],'final',
                         [{'name':'get_member','args':{'member_id':last,'channel':'telephone'}}],'final'])
    outputs=[]
    try:
        for mid,ch,text in [(first,'sms','我想核对这位会员 '+first+' 的本店资料，短信有什么待核的？'),
                            (last,'telephone','继续帮我查 '+last+'，这次核对电话渠道。')]:
            out=app.run(text,'natural-followup',identity=account);app.check_response(account,out);outputs.append(out)
            assert out['status']=='incomplete' and out['result']['validation_passed']
            assert mid in out['result']['summary'] and ch in out['result']['summary']
            assert result_state(out)['request']=='已返回可查看资料，部分事项待核'
            assert app.model.task is None and not app.agent.raw_results and not app.agent.ui_receipts
        assert outputs[0]['audit_event']!=outputs[1]['audit_event']
        for out,mid,ch in zip(outputs,[first,last],['sms','telephone']):
            assert out['observations'][0]['args']=={'member_id':mid,'channel':ch}
            assert set(out['result']['evidence_ids'])=={o['result']['evidence_id'] for o in out['observations']}
        if first!=last:assert set(outputs[0]['result']['evidence_ids']).isdisjoint(outputs[1]['result']['evidence_ids'])
        Path(os.environ['W06_DEV_EVIDENCE_DIR']).mkdir(parents=True,exist_ok=True)
        bodies=[json.loads(b) for b in app.model.transport.requests]
        evidence(home,'interactive-'+account,outputs,bodies)
        dest=Path(os.environ['W06_DEV_EVIDENCE_DIR'])/('interactive-'+account)
        shutil.copytree(app.model.folder,dest)
        assert len(list(dest.glob('*.turn.json')))==2 and not (dest/'tasks.json').exists()
    finally:app.close()

@pytest.mark.parametrize('account',['hq-ops-01','region-east-01','region-north-01'])
def test_dynamic_metrics_turns_use_actual_account_and_month(home,account):
    questions=['帮我看2025年8月的支付订单数。','换成2025年7月，仍看支付订单数。']
    steps=[]
    for q in questions:steps.extend([[{'name':'query_metrics','args':{'question':q}}],'final'])
    plans=[{'status':'query','metrics':['paid_order_count'],'start':a,'end':b,'group_by':[],'filters':[]} for a,b in [('2025-08-01','2025-09-01'),('2025-07-01','2025-08-01')]]
    app=application(home,steps,plans);outputs=[]
    try:
        for q in questions:
            out=app.run(q,'metric-followup',identity=account);app.check_response(account,out);outputs.append(out)
            assert out['result']['validation_passed'] and app.model.task is None
            assert out['observations'][0]['name']=='query_metrics' and out['observations'][0]['args']['question']==q
        assert outputs[0]['audit_event']!=outputs[1]['audit_event']
        dest=Path(os.environ['W06_DEV_EVIDENCE_DIR']);dest.mkdir(parents=True,exist_ok=True)
        evidence(home,'interactive-'+account,outputs,[json.loads(b) for b in app.model.transport.requests])
        shutil.copytree(app.model.folder,dest/('interactive-'+account))
    finally:app.close()

def test_dynamic_executive_detail_denial_keeps_turn_and_boundary(home):
    mid=GUIDANCE['hq-ops-01']['members'][0]
    app=application(home,[[{'name':'get_member','args':{'member_id':mid}}],'final'])
    try:
        out=app.run('请给我这位会员 '+mid+' 的电话和订单。','exec-denial',identity='exec-01')
        app.check_response('exec-01',out)
        assert out['status']!='completed' and out['observations'][0]['result']['code']=='TOOL_DENIED'
        assert result_state(out)['request']=='当前请求受限' and app.model.task is None
        dest=Path(os.environ['W06_DEV_EVIDENCE_DIR']);dest.mkdir(parents=True,exist_ok=True)
        evidence(home,'interactive-exec-01',[out],[json.loads(b) for b in app.model.transport.requests])
        shutil.copytree(app.model.folder,dest/'interactive-exec-01')
    finally:app.close()

def test_all_guidance_members_authorized_by_actual_service(home):
    app=application(home,[])
    try:
        for account,g in GUIDANCE.items():
            for mid in g['members']:
                value=app.member_service.call_as(account,'get_member',{'member_id':mid})[0]
                assert value['status'] in ('ok','partial','unknown','conflict') and value['member_id']==mid and 'code' not in value,(account,mid,value)
        denied=app.member_service.call_as('exec-01','get_member',{'member_id':GUIDANCE['hq-ops-01']['members'][0]})[0]
        assert denied['code']=='TOOL_DENIED'
    finally:app.close()
