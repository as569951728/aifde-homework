"""Developer checks: local processes and actual Agent session registry, no provider calls."""
import json
from pathlib import Path
import time

import pytest
from fde_product.actions import ActionError
from fde_product.models import ModelError
from fde_product.w05.registry import product_extension
from fde_product.w06 import egress
from fde_product.w06.egress import ControlledModel, RecordingTransport, create_permit
from fde_product.w06.recording import RecordingModel
from test_r3_bound import installation, home
from test_w06_egress import controlled, api_reply, call


def ready_worker(pipe, body, key, timeout, deadline):
    pipe.send_bytes(b'READY')
    if pipe.poll(3) and pipe.recv_bytes(8)==b'GO':
        Path(body.decode()).write_text('authorized local substitute')
        pipe.send_bytes(b'{"response":{"local":true},"headers":{}}')
    pipe.close()


def silent_worker(pipe, body, key, timeout, deadline):
    pipe.poll(10)
    pipe.close()


def test_worker_ready_requires_final_parent_grant(tmp_path,monkeypatch):
    monkeypatch.setattr(egress,'_https_worker',ready_worker)
    marker=tmp_path/'sent'
    def reject():raise ModelError('OPERATOR_STOP')
    with pytest.raises(ModelError,match='OPERATOR_STOP'):
        egress.isolated_https(str(marker).encode(),'synthetic',3,reject)
    assert not marker.exists()
    value,headers=egress.isolated_https(str(marker).encode(),'synthetic',3,lambda:None)
    assert value=={'local':True} and headers=={} and marker.exists()


def test_worker_hard_deadline_includes_startup(monkeypatch):
    monkeypatch.setattr(egress,'_https_worker',silent_worker)
    start=time.monotonic()
    with pytest.raises(ModelError,match='MODEL_TIMEOUT'):
        egress.isolated_https(b'no network','synthetic',0.25,lambda:None)
    assert time.monotonic()-start<2.5


@pytest.mark.parametrize('status',['incomplete','clarification','refused'])
def test_business_state_is_not_transport_failure(controlled,status):
    _,permit,agent,start=controlled
    model=start([api_reply()])
    try:
        call(model,agent)
        model.finish_task({'status':status,'result':{'validation_passed':True}})
        assert not model.ledger.snapshot()['stopped']
        assert json.loads((permit.parent/'first.task-completion.json').read_text())['status']==status
    finally:model.close()


def test_first_failure_survives_task_finish(controlled):
    _,_,agent,start=controlled;model=start([api_reply({})])
    try:
        with pytest.raises(ModelError):call(model,agent)
        code=model.failure_code
        with pytest.raises(ModelError,match=code):model.finish_task({'status':'incomplete'})
        assert model.failure_code==code and code!='W06_BATCH_STOPPED'
    finally:model.close()


def test_a2_requires_same_batch_successful_a1(controlled):
    h,_,_,_=controlled
    tasks=[{'id':name,'text':name,'account_id':'hq-ops-01','session_id':'pair'}
           for name in ('W05-MODEL-A1','W05-MODEL-A2')]
    p=create_permit(h,'recording',tasks);m=ControlledModel(p,RecordingTransport([]))
    try:
        with pytest.raises(ModelError,match='W06_A1_SUCCESS_REQUIRED'):m.select_task('W05-MODEL-A2')
        assert m.ledger.snapshot()['stopped'] and m.transport.requests==[]
    finally:m.close()


def open_agent(h,m):
    cls,options=product_extension(h)
    return cls(h,m,**options)


def controlled_agent(h,session):
    task={'id':'first','text':'course','account_id':'hq-ops-01','session_id':session}
    permit=create_permit(h,'recording',[task]);m=ControlledModel(permit,RecordingTransport([]))
    return open_agent(h,m),m


def test_session_batch_owner_cannot_be_taken_by_other_batch_or_normal_agent(home):
    a,m=controlled_agent(home,'reserved')
    b,n=controlled_agent(home,'reserved')
    regular=open_agent(home,RecordingModel(home/'ordinary-fixtures'))
    try:
        who=a.member_service.identity('hq-ops-01')
        first=a.bind_session('reserved',who)
        assert a.bind_session('reserved',who)==first
        for other in (b,regular):
            with pytest.raises(ActionError,match='W06_SESSION_BATCH_MISMATCH'):
                other.bind_session('reserved',who)
        assert a.connection.execute('select batch_id from w06_session_batch').fetchall()==[(m.permit['batch_id'],)]
    finally:
        a.close();b.close();regular.close();m.close();n.close()


def test_normal_session_claim_between_preflight_and_bind_blocks_controlled(home):
    a,m=controlled_agent(home,'race')
    regular=open_agent(home,RecordingModel(home/'ordinary-fixtures'))
    try:
        who=a.member_service.identity('hq-ops-01')
        regular.bind_session('race',who)
        with pytest.raises(ActionError,match='W06_FRESH_SESSION_REQUIRED'):a.bind_session('race',who)
        assert not a.connection.execute('select * from w06_session_batch').fetchall()
    finally:a.close();regular.close();m.close()
