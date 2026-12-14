import json
import pytest
from fde_product.models import ModelError
from fde_product.w06.egress import validate_body, DirectTransport, RecordingTransport


def body():
    return {'model':'deepseek-flash','messages':[{'role':'user','content':'仅课程数据'}],
            'stream':False,'max_tokens':8192,'thinking':{'type':'enabled'},'reasoning_effort':'low'}


def test_valid_complete_body_preserves_reasoning_and_function_arguments():
    value=body()
    value['messages'] += [{'role':'assistant','content':'','reasoning_content':'已处理的推理文本',
        'tool_calls':[{'id':'call_1','type':'function','function':{'name':'get_member','arguments':'{}'}}]}]
    assert validate_body(value)==value


@pytest.mark.parametrize('change',[
    {'model':'another-model'}, {'stream':True}, {'max_tokens':9000}, {'reasoning_effort':'high'},
    {'extra_body':{}}, {'cache':{}}, {'tools':[{'type':'web_search'}]},
    {'messages':[{'role':'user','content':[{'type':'image_url','image_url':'https://example.invalid'}]}]},
    {'messages':[{'role':'user','content':'x','metadata':{'secret':'x'}}]},
    {'tool_choice':'required'},
])
def test_body_rejects_unapproved_extensions(change):
    value=body();value.update(change)
    with pytest.raises(ModelError,match='W06_'):validate_body(value)


def test_recording_transport_needs_no_socket_or_secret(monkeypatch):
    def forbidden(*a,**kw):raise AssertionError('network used')
    import socket
    monkeypatch.setattr(socket,'create_connection',forbidden)
    t=RecordingTransport([{'choices':[{'message':{'role':'assistant','content':'ok'},'finish_reason':'stop'}],
                          'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}}])
    data=json.dumps(body()).encode();reply,headers=t.send(data,1)
    assert t.requests==[data] and reply['usage']['total_tokens']==5 and headers=={}


def test_direct_transport_rejects_blank_credential():
    with pytest.raises(ModelError,match='W06_'):DirectTransport('')


from types import SimpleNamespace
from fde_product.w06.egress import ControlledModel,create_permit,encoded
from fde_product.observability import FileExporter


@pytest.fixture
def controlled(tmp_path):
    home=(tmp_path/'home').resolve();home.mkdir()
    for name in ('member-binding.json','metrics-binding.json','security-binding.json'):(home/name).write_text('{}')
    task={'id':'first','text':'课程查询','account_id':'hq-ops-01','session_id':'first'}
    permit=create_permit(home,'recording',[task])
    class Policy:
        runtime_security_enabled=True
        controlled_egress_required=True
        def stamp(self):return {'ref':'qinghe-r4@1'}
        def before_model(self,identity,messages,tools,session,kind):
            return json.loads(json.dumps(messages,ensure_ascii=False).replace('13812345678','〔已遮盖〕')),tools
    identity={'account_id':'hq-ops-01'}
    agent=SimpleNamespace(home=home,current_identity=identity,current_session='first',
        member_service=SimpleNamespace(policy_for=lambda _:Policy()),runtime_problem=lambda _:None,
        provider=SimpleNamespace(_active_span_processor=SimpleNamespace(_span_processors=[
            SimpleNamespace(span_exporter=FileExporter(home/'trace.jsonl'))])))
    def start(responses):
        model=ControlledModel(permit,RecordingTransport(responses));model.select_task('first');return model
    yield home,permit,agent,start


def api_reply(usage=None,finish='stop'):
    return {'choices':[{'message':{'role':'assistant','content':'ok'},'finish_reason':finish}],
            'usage':usage if usage is not None else {'prompt_tokens':7,'completion_tokens':3,'total_tokens':10}}


def call(model,agent,messages=None):
    return model.complete_guarded(messages or body()['messages'],[],agent,agent.current_identity,'agent')


def test_wire_evidence_exact_and_budget_reconciles(controlled):
    home,permit,agent,start=controlled;model=start([api_reply()])
    try:
        answer,usage=call(model,agent)
        sent=model.transport.requests[0]
        assert len(model.transport.requests)==1 and answer['content']=='ok'
        assert next(permit.parent.glob('*.request.json')).read_bytes()==sent
        assert model.ledger.snapshot()['spent_micro_cny']==38
        assert model.ledger.snapshot()['reserved_micro_cny']==0
        assert b'controlled-transport-not-a-credential' not in sent
    finally:model.close()


def test_truncation_retry_has_separate_budget_and_wire(controlled):
    home,permit,agent,start=controlled
    model=start([api_reply({'prompt_tokens':7,'completion_tokens':8192,'total_tokens':8199},'length'),api_reply()])
    try:
        call(model,agent)
        assert [json.loads(b)['max_tokens'] for b in model.transport.requests]==[8192,16384]
        assert model.ledger.snapshot()['physical_requests']==2
        assert len(list(permit.parent.glob('*.request.json')))==2
    finally:model.close()


def test_unknown_usage_keeps_reservation_and_permanently_stops(controlled):
    home,permit,agent,start=controlled;model=start([api_reply({}),api_reply()])
    try:
        with pytest.raises(ModelError):call(model,agent)
        s=model.ledger.snapshot();assert s['stopped'] and s['reserved_micro_cny']==2_230_000
        with pytest.raises(ModelError):call(model,agent)
        assert len(model.transport.requests)==1
    finally:model.close()


def test_unprocessed_reasoning_never_reaches_transport(controlled):
    home,permit,agent,start=controlled;model=start([api_reply()])
    try:
        with pytest.raises(ModelError,match='W06_UNPROCESSED_WIRE_BODY'):
            call(model,agent,[{'role':'assistant','content':'ok','reasoning_content':'13812345678'}])
        assert model.transport.requests==[] and model.ledger.snapshot()['stopped']
        assert not list(permit.parent.glob('*.request.json'))
    finally:model.close()


@pytest.mark.parametrize('change',['identity','binding','permit','telemetry','endpoint'])
def test_changed_context_stops_before_send(controlled,change):
    home,permit,agent,start=controlled;model=start([api_reply()])
    try:
        if change=='identity':agent.current_identity={'account_id':'store-1203-01'}
        elif change=='binding':(home/'member-binding.json').write_text('{"changed":true}')
        elif change=='permit':permit.write_text(permit.read_text()+' ')
        elif change=='telemetry':agent.provider._active_span_processor._span_processors.append(SimpleNamespace(span_exporter=object()))
        elif change=='endpoint':model.url='https://example.invalid'
        with pytest.raises(ModelError):call(model,agent)
        assert model.transport.requests==[] and model.ledger.snapshot()['stopped']
    finally:model.close()


def test_binding_change_between_length_attempts_blocks_retry(controlled):
    home,permit,agent,start=controlled
    def respond(body):
        (home/'metrics-binding.json').write_text('{"changed":true}')
        return api_reply({'prompt_tokens':7,'completion_tokens':8192,'total_tokens':8199},'length')
    model=start(respond)
    try:
        with pytest.raises(ModelError):call(model,agent)
        assert len(model.transport.requests)==1 and model.ledger.snapshot()['stopped']
    finally:model.close()


def test_evidence_failure_stops_before_network(controlled,monkeypatch):
    home,permit,agent,start=controlled;model=start([api_reply()])
    try:
        from fde_product.w06 import egress
        def unavailable(*a,**kw):raise OSError('disk')
        monkeypatch.setattr(egress,'private_write',unavailable)
        with pytest.raises(OSError):call(model,agent)
        assert model.transport.requests==[] and model.ledger.snapshot()['stopped']
    finally:model.close()


def test_task_argument_mismatch_stops_without_a_call(controlled):
    home,permit,agent,start=controlled;model=start([api_reply()])
    try:
        with pytest.raises(ModelError):model.validate_task('替换问题','first','hq-ops-01')
        assert model.ledger.snapshot()['stopped'] and model.transport.requests==[]
    finally:model.close()


def test_live_cannot_be_enabled_without_operator_and_offline_evidence(controlled):
    home,permit,agent,start=controlled
    with pytest.raises(ModelError,match='W06_LIVE_ATTESTATIONS_REQUIRED'):
        create_permit(home,'live',[{'id':'x','text':'test','account_id':'hq-ops-01','session_id':'x'}])


@pytest.mark.parametrize('field',['SSLKEYLOGFILE','OTEL_EXPORTER_OTLP_ENDPOINT','OTEL_EXPORTER_OTLP_HEADERS'])
def test_debug_and_remote_telemetry_environment_block_before_send(controlled,monkeypatch,field):
    home,permit,agent,start=controlled;model=start([api_reply()])
    try:
        monkeypatch.setenv(field,'PRIVATE_SETTING_NEVER_LOGGED')
        with pytest.raises(ModelError,match='W06_EXTERNAL_DIAGNOSTICS_ENV_FORBIDDEN'):call(model,agent)
        assert not model.transport.requests
        assert all('PRIVATE_SETTING_NEVER_LOGGED' not in p.read_text(errors='ignore') for p in permit.parent.glob('*.json'))
    finally:model.close()


@pytest.mark.parametrize('finish',[None,{'phone':'13812345678'},'13812345678','tool_calls'])
def test_invalid_completion_metadata_never_saved(controlled,finish):
    home,permit,agent,start=controlled;model=start([api_reply(finish=finish)])
    try:
        with pytest.raises(ModelError,match='W06_INVALID_FINISH_REASON'):call(model,agent)
        assert model.ledger.snapshot()['stopped']
        assert not list(permit.parent.glob('*.receipt.json'))
    finally:model.close()


def test_deadline_limits_transport_allowance_and_expired_is_zero_send(controlled,monkeypatch):
    import time
    home,permit,agent,start=controlled;model=start([api_reply(),api_reply()]);seen=[]
    original=model.transport.send
    def send(body,timeout):seen.append(timeout);return original(body,timeout)
    monkeypatch.setattr(model.transport,'send',send)
    try:
        model.monotonic_deadline=time.monotonic()+.5
        call(model,agent)
        assert 0<seen[0]<=.5
        model.monotonic_deadline=time.monotonic()-1
        with pytest.raises(ModelError,match='W06_BATCH_EXPIRED'):call(model,agent)
        assert len(seen)==1 and model.ledger.snapshot()['physical_requests']==1
    finally:model.close()


def test_provider_ids_are_hashes_and_raw_extra_usage_is_not_saved(controlled):
    home,permit,agent,start=controlled;r=api_reply();r['id']='13812345678';r['usage']['private']='SYNTHETIC_SECRET'
    model=start([r])
    try:
        call(model,agent)
        saved=json.loads(next(permit.parent.glob('*.receipt.json')).read_text())
        assert 'response-id' in saved['provider_identifiers_sha256']
        assert '13812345678' not in json.dumps(model.last_call)
        assert 'SYNTHETIC_SECRET' not in json.dumps(model.last_call)
        assert '13812345678' not in json.dumps(saved) and 'SYNTHETIC_SECRET' not in json.dumps(saved)
    finally:model.close()


def test_task_id_cannot_write_outside_private_batch(controlled):
    home,permit,agent,start=controlled
    with pytest.raises(ModelError,match='W06_TASK_SPEC'):
        create_permit(home,'recording',[{'id':'../../outside','text':'x','account_id':'hq-ops-01','session_id':'x'}])
