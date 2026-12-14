"""Six targeted @2 regressions using the real graph, SQLite and local exporter."""
import http.client
import json
import sqlite3
import threading
from contextlib import contextmanager
from unittest.mock import Mock
from types import SimpleNamespace

import pytest
from test_r3_bound import ACCOUNT,installation,home,start
from fde_product.actions import ActionError
from fde_product.w06.runtime import retire_home,require_active_home
from fde_product.web import make_server


@contextmanager
def web(agent):
    server=make_server(agent,0,actions=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=120)
    headers={'Content-Type':'application/json','X-FDE-Client':'local-ui'}
    def post(path,data):
        conn.request('POST',path,json.dumps(data),headers)
        reply=conn.getresponse()
        cookie=reply.getheader('Set-Cookie')
        if cookie:headers['Cookie']=cookie.split(';')[0]
        return reply.status,json.loads(reply.read())
    try:yield post
    finally:
        conn.close();server.shutdown();server.server_close();thread.join()


def test_real_graph_second_read_stops_before_decode(home,monkeypatch):
    a=start(home)
    try:
        a.run('首次','s',identity=ACCOUNT)
        old=a.read_history
        def retire_after_explicit(config):
            loaded=old(config)
            retire_home(home)
            monkeypatch.setattr(a.saver.serde,'loads_typed',lambda *_:pytest.fail('decoded after retirement'))
            return loaded
        monkeypatch.setattr(a,'read_history',retire_after_explicit)
        with pytest.raises(ActionError,match='W06_HOME_RETIRED_NEW_HOME_REQUIRED'):
            a.run('继续','s',identity=ACCOUNT)
    finally:a.close()


def test_saver_blocks_other_thread_and_unscoped_list(home,monkeypatch):
    a=start(home)
    try:
        a.run('首次','private',identity=ACCOUNT)
        a.current_identity=a.member_service.identity(ACCOUNT)
        a.current_session='current'
        a.current_fingerprint=a.bind_session('current',a.current_identity)
        other={'configurable':{'thread_id':'private'}}
        decode=a.saver.serde.loads_typed
        monkeypatch.setattr(a.saver.serde,'loads_typed',lambda *_:pytest.fail('decoded foreign thread'))
        for read in (lambda:a.saver.get_tuple(other),lambda:a.saver.get(other),lambda:list(a.saver.list(other)),lambda:list(a.saver.list(None))):
            with pytest.raises(ActionError,match='SESSION_IDENTITY_MISMATCH'):read()
        monkeypatch.setattr(a.saver.serde,'loads_typed',decode)
        a.current_session='private'
        a.current_fingerprint=a.bind_session('private',a.current_identity)
        rows=a.saver.list(other)
        assert next(rows).checkpoint
        retire_home(home)
        monkeypatch.setattr(a.saver.serde,'loads_typed',lambda *_:pytest.fail('decoded stale list row'))
        with pytest.raises(ActionError,match='W06_HOME_RETIRED_NEW_HOME_REQUIRED'):next(rows)
    finally:a.close()


def test_corrupt_checkpoint_and_input_have_distinct_web_contract(home):
    a=start(home)
    try:
        a.run('首次','broken',identity=ACCOUNT)
        with a.connection:
            a.connection.execute("update checkpoints set type='msgpack', checkpoint=x'C1' where thread_id='broken'")
        with web(a) as post:
            assert post('/api/login',{'account_id':ACCOUNT})[0]==200
            assert post('/api/run',{'session_id':'broken','text':5})[1]['error']=='INVALID_REQUEST'
            status,body=post('/api/run',{'session_id':'broken','text':'继续'})
            assert status==409 and body['error']=='W06_CHECKPOINT_UNAVAILABLE' and body['reset_session']
    finally:a.close()


def test_unavailable_local_export_preserves_business_but_not_saved_claim(home):
    a=start(home)
    try:
        (home/'trace.jsonl').mkdir()
        result=a.run('只读','s',identity=ACCOUNT)
        assert result['status']=='incomplete' and result['diagnostics']['status']=='degraded'
        with sqlite3.connect(home/'w06-audit.sqlite') as db:
            status,trace=db.execute('select diagnostics,trace_ref from events').fetchone()
            evidence=json.loads(db.execute('select evidence_json from event_evidence').fetchone()[0])
        assert status=='degraded' and trace is None
        assert evidence['local_trace']['status']=='unconfirmed' and evidence['run_record']['status']=='saved'
        assert (home/evidence['run_record']['ref']).is_file()
        assert (home/'trace.jsonl').is_dir()
    finally:a.close()


@pytest.mark.parametrize('diagnostics_written',[True,False])
def test_required_audit_failure_returns_only_safe_references(home,diagnostics_written):
    a=start(home)
    try:
        (home/'w06-audit.sqlite').mkdir()
        if not diagnostics_written:
            (home/'trace.jsonl').mkdir()
            (home/'runs').write_text('occupied')
        with web(a) as post:
            assert post('/api/login',{'account_id':ACCOUNT})[0]==200
            status,body=post('/api/run',{'session_id':'private_session','text':'合成原问题禁止泄漏'})
        assert status==409 and body['error']=='W06_REQUIRED_AUDIT_UNAVAILABLE' and body['reset_session']
        assert '合成原问题' not in str(body) and 'private_session' not in str(body) and 'observations' not in body
        evidence=body['evidence']
        assert evidence['required_audit']['status']=='unconfirmed' and evidence['model_call']=='may_have_run'
        assert evidence['checkpoint']['status']=='saved'
        if diagnostics_written:
            assert evidence['local_trace']['status']=='saved' and evidence['local_trace']['trace_id'] in (home/'trace.jsonl').read_text()
            assert evidence['run_record']['status']=='saved' and (home/evidence['run_record']['ref']).is_file()
        else:
            assert evidence['local_trace']['status']=='unconfirmed'
            assert evidence['run_record']=={'status':'unconfirmed'}
        assert evidence['metric_records']=={}
    finally:a.close()


def test_formal_undo_denied_before_ledger_and_legacy_route_preserved():
    ledger=Mock()
    ledger.undo.return_value={'status':'undone'}
    formal=SimpleNamespace(accounts_public=lambda:[{'account_id':ACCOUNT}],member_service=SimpleNamespace(policy=SimpleNamespace(local_model_only=True)),ledger=ledger,role='operator')
    with web(formal) as post:
        post('/api/login',{'account_id':ACCOUNT})
        status,body=post('/api/undo',{'action_id':'old','session_id':'s'})
        assert status==409 and body['error']=='W06_READ_ONLY'
    ledger.undo.assert_not_called()
    with web(SimpleNamespace(ledger=ledger,role='operator')) as post:
        assert post('/api/undo',{'action_id':'old','session_id':'s'})[0]==200
    ledger.undo.assert_called_once_with('old','s','operator')


@pytest.mark.parametrize('damaged',['','{','{}'])
def test_retirement_corruption_stays_blocked_and_pending(tmp_path,damaged):
    (tmp_path/'security-binding.json').write_text('{}')
    (tmp_path/'w06-retired.json').write_text(damaged)
    result=retire_home(tmp_path)
    assert result['status']=='retired_evidence_pending' and result['receipt_integrity']=='unverified'
    assert (tmp_path/'w06-retired.json').read_text()==damaged
    with pytest.raises(ValueError,match='HOME_RETIRED'):require_active_home(tmp_path)


def test_cli_audit_failure_keeps_individual_diagnostic_states(home,monkeypatch):
    import runpy
    import sys
    from fde_product import models
    from fde_product.metrics.common import dump
    from fde_product.w06.recording import RecordingModel
    from fde_product.w06.agent import SecureMemberAgent
    from test_r3_bound import ROOT
    # Exercise tools/product.py main and the real local SQLite/runtime paths. Only the
    # gateway is replaced with the course recording double and a single diagnostic writer fails.
    recording=RecordingModel(home/'requests',plan=[[{'name':'query_metrics','args':{'question':'内部测试正文'}}],'final'])
    monkeypatch.setattr(models,'CompatibleModel',lambda **kwargs:recording)
    original=SecureMemberAgent.__init__
    def configure(self,*args,**kwargs):
        original(self,*args,**kwargs)
        def write(path,data):
            if path.name=='result.json':raise OSError('LOCAL_SYNTHETIC_FAILURE_BODY')
            dump(path,data)
        self.metrics.record_writer=write
    monkeypatch.setattr(SecureMemberAgent,'__init__',configure)
    (home/'w06-audit.sqlite').mkdir()
    monkeypatch.setattr(sys,'argv',['product.py','run','--home',str(home),'--account',ACCOUNT,
                                  '--session','private_cli_session','--text','内部测试正文'])
    with pytest.raises(SystemExit) as failure:runpy.run_path(str(ROOT/'tools/product.py'),run_name='__main__')
    raw=str(failure.value)
    assert all(v not in raw for v in ('内部测试正文','private_cli_session','LOCAL_SYNTHETIC_FAILURE_BODY'))
    payload=json.loads(raw)
    assert payload['error']=='W06_REQUIRED_AUDIT_UNAVAILABLE' and '可能已调用' in payload['message']
    evidence=payload['evidence']
    assert evidence['required_audit']['status']=='unconfirmed'
    assert evidence['local_trace']['status']=='saved'
    assert evidence['run_record']['status']=='saved' and (home/evidence['run_record']['ref']).is_file()
    [(trace,files)]=evidence['metric_records'].items()
    assert files=={'dataset_snapshot.json':'saved','intent-trace.json':'saved','result.json':'unconfirmed'}
    for name,status in files.items():assert (home/'metric-runs'/trace/name).exists()==(status=='saved')


def test_verified_retirement_receipt_and_mismatched_binding(tmp_path):
    binding=tmp_path/'security-binding.json'
    binding.write_text('{}')
    assert retire_home(tmp_path)['receipt_integrity']=='verified'
    assert retire_home(tmp_path)=={'status':'already_retired','receipt':'w06-retired.json','receipt_integrity':'verified'}
    binding.write_text('{"different":true}')
    assert retire_home(tmp_path)['status']=='retired_evidence_pending'
    with pytest.raises(ValueError,match='HOME_RETIRED'):require_active_home(tmp_path)
