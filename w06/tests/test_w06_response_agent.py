"""Real Agent/SQL with indexed local response fixtures; no provider requests."""
import json
import pytest

from fde_product.models import ModelError
from fde_product.w05.registry import product_extension
from fde_product.w06.egress import ControlledModel,RecordingTransport,create_permit
from fde_product.w06.recording import RecordingModel
from test_r3_bound import installation,home


def build(home,mutation=None):
    task={'id':'first','text':'核对指定课程会员的短信联系事实。','account_id':'hq-ops-01','session_id':'indexed'}
    permit=create_permit(home,'recording',[task])
    fixture=RecordingModel(home/'unused-response-fixture',plan=[[
        {'name':'get_member','args':{'member_id':'U485c6c17e0d34702cba0c2ca','channel':'sms'}}],'final'])
    def reply(body):
        fixture.count+=1
        message=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
        for i,c in enumerate(message.get('tool_calls',[])):
            c['index']=i
            if mutation=='index':c['index']=True
            if mutation=='tool':c['function']['name']='run_arbitrary_shell'
        return {'choices':[{'message':message,'finish_reason':'tool_calls' if message.get('tool_calls') else 'stop'}],
                'usage':{'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}
    model=ControlledModel(permit,RecordingTransport(reply));model.select_task('first')
    cls,options=product_extension(home);agent=cls(home,model,**options)
    return task,permit,model,agent


def test_indexed_calls_run_real_authorized_tool_and_next_model_turn(home):
    task,permit,model,agent=build(home)
    try:
        result=agent.run(task['text'],task['session_id'],identity=task['account_id'])
        items=[x for x in result['observations'] if x['name']=='get_member']
        assert len(items)==1 and items[0]['result']['status']=='ok'
        assert result['audit_event'] and result['security_policy']['ref']=='qinghe-r4@1'
        assert len(model.transport.requests)>=2
        histories=[m for b in model.transport.requests[1:] for m in json.loads(b)['messages'] if m.get('tool_calls')]
        assert histories and all('index' not in c for m in histories for c in m['tool_calls'])
        assert not model.ledger.snapshot()['stopped']
        assert (permit.parent/'first.task-completion.json').exists()
    finally:agent.close();model.close()


@pytest.mark.parametrize('mutation',['index','tool'])
def test_bad_provider_calls_never_reach_business_tool(home,monkeypatch,mutation):
    task,permit,model,agent=build(home,mutation)
    def must_not_call(*args,**kwargs):pytest.fail('business tool executed for rejected response')
    monkeypatch.setattr(agent.member_service.implementation,'call',must_not_call)
    try:
        with pytest.raises(ModelError,match='W06_EGRESS_TOOL_CALL'):
            agent.run(task['text'],task['session_id'],identity=task['account_id'])
        assert model.failure_code=='W06_EGRESS_TOOL_CALL' and len(model.transport.requests)==1
        assert model.ledger.snapshot()['stopped']
        assert not (permit.parent/'first.task-completion.json').exists()
        assert list(permit.parent.glob('*.response-failure.json'))
    finally:agent.close();model.close()
