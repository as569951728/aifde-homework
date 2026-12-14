"""Real SQL, permissions, typed validators and UI receipts; local model fixtures only."""
from copy import deepcopy
import json,os,shutil
from pathlib import Path
import pytest
from test_r3_bound import installation,home
from test_interact_repairs import CASES
from test_interaction_bound import application
from test_live005_bound import FaultFixture
from test_sc02_bound import evidence
from fde_product.w05.registry import product_extension
from fde_product.w06.egress import ControlledModel,RecordingTransport
from fde_product.w06.interaction_runtime import open_budget_group,create_interactive_permit,InteractiveApplication
from fde_product.w06.interaction_web import result_state

class ObservedFinal(FaultFixture):
    def reply(self,kind,messages,tools):
        final=kind=='agent' and self.plan and self.plan[0]=='final'
        msg=super().reply(kind,messages,tools)
        if final:
            value=json.loads(msg['tool_calls'][0]['function']['arguments'])
            value['summary']=self.claim['summary']
            value['status']=self.claim['status']
            if self.citation_fault:value['evidence_ids']=['f'*64]
            content=json.dumps(value,ensure_ascii=False)
            if self.final_route=='json':return {'role':'assistant','content':content}
            msg['tool_calls'][0]['function']['arguments']=content
        return msg

def observed_application(home,case,route,citation_fault=False):
    original=CASES[case];old=original['response'];calls=[{'name':o['name'],'args':o['args']} for o in old['observations']]
    fixture=ObservedFinal(home/'unused',plan=[calls,'final'],metric_plan=[{
        'status':'query',**next((o['result']['intent'] for o in old['observations'] if o['name']=='query_metrics'), {'metrics':['paid_order_count'],'start':'2025-08-01','end':'2025-09-01','group_by':[],'filters':[]})}])
    fixture.route='submit';fixture.fault=None;fixture.final_route=route;fixture.citation_fault=citation_fault
    fixture.claim=old['result'].get('model_claim',old['result'])
    def reply(body):
        fixture.count+=1;msg=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(msg.get('tool_calls',[])):c['index']=i
        return {'choices':[{'message':msg,'finish_reason':'tool_calls' if msg.get('tool_calls') else 'stop'}],
            'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    group=open_budget_group(home/'pool','recording',[]);permit=create_interactive_permit(home,'recording',group)
    model=ControlledModel(permit,RecordingTransport(reply));cls,options=product_extension(home)
    return InteractiveApplication(cls(home,model,**options),model)

def retain(app,home,label,outputs):
    dest=Path(os.environ['W06_DEV_EVIDENCE_DIR']);dest.mkdir(parents=True,exist_ok=True)
    bodies=[json.loads(b) for b in app.model.transport.requests]
    evidence(home,label,outputs,bodies)
    shutil.copytree(app.model.folder,dest/label)
    (dest/(label+'-result.json')).write_text(json.dumps(outputs,ensure_ascii=False,indent=2)+'\n')

@pytest.mark.parametrize('case',['03','04','06','08'])
@pytest.mark.parametrize('route',['submit','json'])
def test_original_failures_return_current_verified_facts_without_accepting_model(home,case,route):
    app=observed_application(home,case,route);original=CASES[case]
    try:
        out=app.run(original['question'],'observed-'+case,identity=original['account']);app.check_response(original['account'],out)
        answer=out['result'];assert out['status']=='incomplete'
        assert answer['validation_passed'] is False and answer['validation_code']=='FINAL_TYPED_CONTRACT'
        assert answer['fallback_validation']=={'passed':True,'code':'CURRENT_EVIDENCE_REVALIDATED','source':'current_checked_tool_observations','model_answer_accepted':False}
        assert '未通过校验' in result_state(out)['request']
        assert set(answer['evidence_ids'])=={o['result']['evidence_id'] for o in out['observations']}
        assert answer['recommendations']==[]
        if case in ('03','04'):
            detail=out['observations'][0]['result']
            assert detail['names'] and detail['masked_mobiles']
            assert all(v in answer['summary'] for v in detail['names']+detail['masked_mobiles'])
            assert '会员代号-' not in answer['summary'] and '手机字段按当前去向隐藏' not in answer['summary']
            assert '本店' in answer['summary'] and 'DC-13' in answer['summary']
        elif case=='06':assert '3106' in answer['summary'] and '6856' not in answer['summary']
        else:
            assert '6856' in answer['summary'] and '当前岗位不能使用此工具' in answer['summary']
            assert out['observations'][1]['result']['code']=='TOOL_DENIED'
        retain(app,home,'original-'+case+'-'+route,[out])
    finally:app.close()

@pytest.mark.parametrize('fault',['missing','forged','other-account','old-session','bad-citation'])
def test_failed_answer_restoration_still_requires_current_identity_receipt_and_citations(home,fault):
    app=observed_application(home,'03','submit',citation_fault=fault=='bad-citation');a=app.agent
    original=a.present
    def corrupt(safe):
        if fault!='bad-citation':
            for cid,(tool,args,raw) in a.raw_results.items():
                policy=a.member_service.policy_for(a.current_identity)
                if fault=='missing':a.ui_receipts.pop(cid,None)
                elif fault=='forged':a.ui_receipts[cid]='forged'
                else:
                    who={**a.current_identity,'account_id':'exec-01'} if fault=='other-account' else a.current_identity
                    session='past-session' if fault=='old-session' else a.current_session
                    a.ui_receipts[cid]=policy._observation_receipt(who,session,tool,args,raw)
        return original(safe)
    a.present=corrupt
    try:
        case=CASES['03'];out=app.run(case['question'],'bad-receipt',identity=case['account'])
        assert not out['result'].get('fallback_validation',{}).get('passed')
        assert out['result']['validation_passed'] is False
        for v in case['response']['observations'][0]['result']['names']+case['response']['observations'][0]['result']['masked_mobiles']:
            assert v not in out['result']['summary']
        if fault!='bad-citation':assert all(o['result']['code']=='W06_UI_EVIDENCE_UNVERIFIED' for o in out['observations'])
        retain(app,home,'blocked-'+fault,[out])
    finally:app.close()

def test_original_missing_sms_argument_is_rejected_then_requeried_with_same_member(home):
    case=CASES['05'];mid='U438363e5b9b75c72ab6d8c38'
    missing=[{'name':o['name'],'args':o['args']} for o in case['response']['observations']]
    corrected=deepcopy(missing);corrected[0]['args']['channel']='sms'
    app=application(home,[missing,corrected,'final'])
    try:
        out=app.run(case['question'],'sms-current',identity=case['account']);app.check_response(case['account'],out)
        a=out['result'];assert a['validation_passed'] and out['status']=='incomplete'
        assert '请求渠道 sms' in a['summary'] and '未指定' not in a['summary']
        assert any(x['code']=='TASK_CHANNEL_MISMATCH' for x in a['task_validation']['rejected_calls'])
        assert a['task_validation']['required_queries_observed']
        assert out['observations'][0]['args']=={'member_id':mid,'channel':'sms'}
        assert all(o['args']['member_id']==mid for o in out['observations'])
        assert '允许联系' in a['summary'] and '仍待核' in a['summary']
        retain(app,home,'original-sms',[out])
    finally:app.close()

def test_sms_followup_without_id_does_not_inherit_previous_phone_channel(home):
    mid='U438363e5b9b75c72ab6d8c38';phone=[{'name':'get_member','args':{'member_id':mid,'channel':'telephone'}}]
    sms=[{'name':'get_member','args':{'member_id':mid,'channel':'sms'}}]
    app=application(home,[phone,'final',phone,sms,'final']);outputs=[]
    try:
        for q in ['核对 '+mid+' 的资料，电话渠道有哪些待核？','没写限制是不是就能发短信？']:
            out=app.run(q,'channel-followup',identity='store-1004-01');outputs.append(out)
            assert out['result']['validation_passed'] and out['status']=='incomplete'
        assert '请求渠道 sms' in outputs[-1]['result']['summary']
        assert '请求渠道 telephone' not in outputs[-1]['result']['summary']
        assert outputs[-1]['observations'][0]['args']['channel']=='sms'
        assert app.agent.current_contact_channel is None
        retain(app,home,'channel-followup',outputs)
    finally:app.close()
