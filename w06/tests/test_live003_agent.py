"""Real bound service, SQL, final schema and authorized public return. Recording only.

The response fixture follows the schema to exercise release. Independent expected
object IDs come from the original acceptance handoff, not this candidate's output.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import pytest
from fde_product.w05.registry import product_extension
from fde_product.w06.egress import ControlledModel,RecordingTransport,create_permit
from fde_product.w06.recording import RecordingModel
from fde_product.w06.testing import MAIN
from test_r3_bound import installation,home

EXPECTED = ['U9622a94dc48d860747e320ab','Uc4a0e1bfb78c68d5a62afc34']

class ContractFixture(RecordingModel):
    def reply(self,kind,messages,tools):
        if kind!='agent' or self.plan and self.plan[0]!='final':return super().reply(kind,messages,tools)
        if self.plan:self.plan.pop(0)
        schema=next(t['function']['parameters'] for t in tools if t['function']['name']=='submit_member_analysis')
        value={}
        for name in schema['required']:
            spec=schema['properties'][name]
            if 'const' in spec:value[name]=deepcopy(spec['const'])
            elif name=='status':value[name]='incomplete'
            elif name=='evidence_ids':value[name]=deepcopy(spec['items']['enum'])
            elif name=='task_scope':value[name]={'recommendations_requested':False,'statement':'仅核对名单'}
            elif spec.get('type')=='array':value[name]=[]
            else:raise AssertionError('Fixture needs explicit field: '+name)
        if getattr(self,'omit_registration',False):value.pop('registration_unknown_members',None)
        return {'role':'assistant','content':json.dumps(value,ensure_ascii=False)}

def run(h,case,plan,who='hq-ops-01',omit=False,metric_plan=None):
    task={'id':case,'text':'仅核对工具名单或指定指标，不要建议。','account_id':who,'session_id':case}
    permit=create_permit(h,'recording',[task])
    fixture=ContractFixture(h/'fixture-unused',plan=plan,metric_plan=metric_plan)
    fixture.omit_registration=omit
    def reply(body):
        fixture.count+=1
        message=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(message.get('tool_calls',[])):c['index']=i
        return {'choices':[{'message':message,'finish_reason':'tool_calls' if message.get('tool_calls') else 'stop'}],
                'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    model=ControlledModel(permit,RecordingTransport(reply));model.select_task(case)
    cls,options=product_extension(h);a=cls(h,model,**options)
    try:
        result=a.run(task['text'],case,identity=who)
        a.check_response(who,result)
        assert result['audit_event'] and not model.ledger.snapshot()['stopped']
        sent=[json.loads(b) for b in model.transport.requests]
        evidence=os.environ.get('W06_DEV_EVIDENCE_DIR')
        if evidence:
            dest=Path(evidence); dest.mkdir(exist_ok=True)
            (dest/(case+'.json')).write_text(json.dumps({'case':case,'mode':'recording','answer':result['result'],
                'status':result['status'],'audit_event':result['audit_event'],'home':str(h),
                'permit':str(permit),'requests':len(sent),'external_model_calls':0},ensure_ascii=False,indent=2)+'\n')
        return result,sent
    finally:a.close();model.close()

@pytest.mark.parametrize('store',['1203','1004'])
def test_hq_unknown_registration_survives_service_schema_and_public_answer(home,store):
    result,sent=run(home,'HQ-'+store,[[{'name':'member_cohort','args':{**MAIN,'store_id':store,'channel':'sms'}}],'final'])
    cohort=result['observations'][0]['result']; answer=result['result']
    assert cohort['registration_unknown_members']==EXPECTED
    assert answer['validation_passed'] and answer['registration_unknown_members']==EXPECTED
    assert answer['unknown_member_ids']==[]
    assert all(mid in answer['summary'] for mid in EXPECTED)
    assert '不确认归属所查门店' in answer['summary']
    assert result['status']=='incomplete'
    assert cohort['review_totals']['candidate']==(1 if store=='1203' else 0)
    assert cohort['review_totals']['unassigned_batch_gap_orders']==167
    assert len(sent)==2
    contract=next(t['function']['parameters'] for t in sent[-1]['tools'] if t['function']['name']=='submit_member_analysis')
    assert contract['properties']['registration_unknown_members']['const']==EXPECTED

@pytest.mark.parametrize('store',['1203','1004'])
def test_hq_model_omission_is_not_accepted(home,store):
    result,_=run(home,'OMIT-'+store,[[{'name':'member_cohort','args':{**MAIN,'store_id':store,'channel':'sms'}}],'final'],omit=True)
    assert result['result']['validation_passed'] is False
    assert result['status']=='incomplete'

def test_store_b_stays_denied_without_unknown_objects(home):
    result,sent=run(home,'STORE-B',[[{'name':'member_cohort','args':{**MAIN,'store_id':'1203','channel':'sms'}}],'final'],who='store-1203-01')
    assert result['observations'][0]['result']['code']=='POLICY_REVIEW_REQUIRED'
    assert all(mid not in json.dumps([result,sent],ensure_ascii=False) for mid in EXPECTED)
    assert result['result'].get('registration_unknown_members',[])==[]

def test_buyer_financial_entity_first_sentence_with_local_response(home):
    result,sent=run(home,'BUYER',[[{'name':'query_metrics','args':{'question':'2025-09-01至2026-09-01全公司购买人数'}}],'final'],
        metric_plan=[{'status':'query','metrics':['buyer_count'],'start':'2025-09-01','end':'2026-09-01','group_by':[],'filters':[]}])
    answer=result['result']
    assert answer['validation_passed']
    assert answer['summary'].startswith('本轮购买财务实体数（buyer_count）为 46058。')
    assert '不是已确认自然人数' in answer['summary']
    assert result['status']=='incomplete'
