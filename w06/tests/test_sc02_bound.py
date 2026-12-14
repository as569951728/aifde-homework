"""Actual secure Agent and complete local recording transport for SC02."""
from copy import deepcopy
import json,os,sqlite3,shutil
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from test_r3_bound import installation,home
from test_live005_bound import execute

CASES=[('store-1203-01','U20f54d27ce5c668e409ab45d','sms'),
       ('store-1004-01','U438363e5b9b75c72ab6d8c38','telephone'),
       ('store-9895-01','U027166cbe1b1dafc4aeb92db',None)]

def expanded(value):
    if isinstance(value,dict):return {k:expanded(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [expanded(v) for v in value]
    if isinstance(value,bytes):value=value.decode('utf-8')
    if isinstance(value,str) and value.lstrip().startswith(('{','[')):
        try:return expanded(json.loads(value))
        except (ValueError,TypeError):pass
    return value

def evidence(home,label,outputs,bodies):
    serde=JsonPlusSerializer()
    with sqlite3.connect(home/'checkpoints.sqlite') as db:
        cp=[serde.loads_typed((k,b)) for k,b in db.execute('select type,checkpoint from checkpoints')]
        extra=[serde.loads_typed((k,b)) for k,b in db.execute('select type,value from writes')]
        metadata=expanded(db.execute('select metadata from checkpoints').fetchall())
    with sqlite3.connect(home/'w06-audit.sqlite') as db:
        audit=db.execute('select * from events').fetchall();refs=db.execute('select evidence_json from event_evidence').fetchall()
    runs=[json.loads((home/o['evidence_status']['run_record']['ref']).read_text()) for o in outputs]
    payload={'http':bodies,'checkpoints':cp,'checkpoint_writes':extra,'checkpoint_metadata':metadata,'audit':expanded(audit),'audit_refs':expanded(refs),'runs':runs,'ui':outputs}
    names=[]
    for out in outputs:
        for obs in out['observations']:
            r=obs['result'];names+=r.get('names',[])+r.get('masked_mobiles',[])
    counts={}
    for dest,v in payload.items():
        text=json.dumps(v,ensure_ascii=False,default=str)
        forbidden=['生鲜偏好','母婴-0到3岁']+(names if dest!='ui' else [])
        counts[dest]={t:text.count(t) for t in set(forbidden) if t}
    path=Path(os.environ['W06_DEV_EVIDENCE_DIR'])/'sc02';path.mkdir(exist_ok=True)
    (path/(label+'.json')).write_text(json.dumps({'payload':payload,'residual_counts':counts,'real_calls':0},ensure_ascii=False,indent=2,default=str)+'\n')
    assert all(n==0 for d in counts.values() for n in d.values()),counts

@pytest.mark.parametrize('account,mid,channel',CASES)
def test_store_case_detail_relation_summary_and_privacy(home,account,mid,channel):
    args={'member_id':mid}
    if channel:args['channel']=channel
    out,bodies=execute(home,'SC02-'+account,[[{'name':'get_member','args':args},
       {'name':'member_relations','args':{'member_id':mid,'page':{'offset':0,'limit':1}}}],'final'],
       a1=False,who=account,task_id='SC02',question='核对当前获准本店对象，说明已知、缺失、影响和下一步；不联系或派单。')
    o=out[-1];answer=o['result'];s=answer['summary']
    assert o['status']=='incomplete' and answer['validation_passed']
    assert mid in s and (channel or '未指定') in s
    assert all(x in s for x in ['已知：','缺失：','影响：','下一步：','DC-13','字段权限原则','本页'])
    assert 'DC-01/02/03' not in s and answer['recommendations']==[]
    assert '行号缺失' not in s, 'Actual valid numeric-string provenance must not be called missing'
    for ob in o['observations']:assert ob['result']['evidence_id'] in s
    detail=o['observations'][0]['result']
    assert detail['status']=='partial' and not set(detail)&{'policy','follow_up_requirements','recommendation_decision'}
    for v in detail['names']+detail['masked_mobiles']:assert v in s
    schema=next(t['function']['parameters'] for t in bodies[-1]['tools'] if t['function']['name']=='submit_member_analysis')
    forged={k:v for k,v in answer.items() if k in schema['properties']};forged['status']='completed'
    assert not Draft202012Validator(schema).is_valid(forged)
    evidence(home,account,out,bodies)

def test_same_session_member_channel_switch_does_not_reuse_case_or_citations(home):
    from test_live005_bound import FaultFixture
    from fde_product.w05.registry import product_extension
    from fde_product.w06.egress import ControlledModel,RecordingTransport,create_permit
    first='U927c173d1ad5a45210a06c62';second='U027166cbe1b1dafc4aeb92db';who='store-9895-01'
    tasks=[{'id':'case-a','text':'只核本店当前对象，说明缺口与下一步。','account_id':who,'session_id':'SC02-switch'},
           {'id':'case-b','text':'换一个对象核对，沿用当前权限，不沿用前一对象结论。','account_id':who,'session_id':'SC02-switch'}]
    fixture=FaultFixture(home/'unused',plan=[[{'name':'get_member','args':{'member_id':first,'channel':'telephone'}}],'final',
        [{'name':'get_member','args':{'member_id':second}}],'final'])
    fixture.route='submit';fixture.fault=None
    permit=create_permit(home,'recording',tasks)
    def reply(body):
        fixture.count+=1;msg=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(msg.get('tool_calls',[])):c['index']=i
        return {'choices':[{'message':msg,'finish_reason':'tool_calls' if msg.get('tool_calls') else 'stop'}],
                'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    model=ControlledModel(permit,RecordingTransport(reply));cls,options=product_extension(home);a=cls(home,model,**options);outputs=[]
    try:
        for t in tasks:
            model.select_task(t['id']);o=a.run(t['text'],t['session_id'],identity=who);a.check_response(who,o);outputs.append(o)
            assert o['status']=='incomplete' and o['result']['validation_passed']
            assert not a.raw_results and not a.ui_receipts
        left,right=[o['result'] for o in outputs]
        assert first in left['summary'] and first not in right['summary']
        assert '未指定' in right['summary'] and '请求渠道 telephone' not in right['summary']
        assert set(left['evidence_ids']).isdisjoint(right['evidence_ids'])
        assert all(ref not in right['summary'] for ref in left['evidence_ids'])
    finally:a.close();model.close()
    bodies=[json.loads(b) for b in model.transport.requests];evidence(home,'switch',outputs,bodies)
