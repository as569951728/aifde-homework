"""Integration regressions for the local synthetic, read-only W06 entry."""
import json
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
import tempfile

import pytest

from fde_product.actions import ActionError
from fde_product.w05.registry import product_extension
from fde_product.w06.recording import RecordingModel
from fde_product.w06.runtime import retire_home
from fde_product.w06.testing import rebase

ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = 'store-1203-01'


@pytest.fixture(scope='module')
def installation():
    if os.environ.get('W06_R3_TEST_HOME'):
        yield Path(os.environ['W06_R3_TEST_HOME']).resolve()
        return
    # Official new-home binder, never update any existing manifest or prepared source.
    with tempfile.TemporaryDirectory(prefix='test-r3-', dir=ROOT/'work') as folder:
        home = Path(folder)/'installed'
        prepared=Path(folder)/'prepared'
        for args in (['tools/w05.py','prepare','--input','requests/prepare-v6.1.json','--output',str(prepared)],
                     ['tools/w06_bind_local.py','--home',str(home),'--prepared',str(prepared)]):
            proc=subprocess.run([sys.executable,'-B',*args],cwd=ROOT,capture_output=True,text=True)
            assert proc.returncode==0,proc.stderr[-2000:]
        yield home


@pytest.fixture
def home(installation,tmp_path):
    result = tmp_path/'home'
    result.mkdir()
    for name in ('security-binding.json','member-binding.json','metrics-binding.json'):
        (result/name).write_text(rebase(installation/name,installation,result))
    return result


def start(home):
    cls, options = product_extension(home)
    return cls(home,RecordingModel(home/'requests'),**options)


def test_resume_real_graph_and_reject_changed_context_before_history(home,monkeypatch):
    a=start(home)
    first=a.run('13812345678','session',identity=ACCOUNT)
    assert first['audit_event'] and first['security_policy']['ref']=='qinghe-r3@2'
    a.close()
    a=start(home)
    try:
        second=a.run('继续','session',identity=ACCOUNT)
        assert second['audit_event']!=first['audit_event']
        audit=sqlite3.connect(home/'w06-audit.sqlite')
        events=audit.execute('select * from events').fetchall()
        audit.close()
        assert len(events)==2 and '13812345678' not in str(events) and '继续' not in str(events)
        assert all(b'13812345678' not in f.read_bytes() for f in home.glob('checkpoints.sqlite*'))
        def should_not_read(*args):pytest.fail('historical graph read')
        monkeypatch.setattr(a.graph,'get_state',should_not_read)
        with pytest.raises(ActionError, match='SESSION_IDENTITY_MISMATCH'):
            a.run('x','session',identity='exec-01')
        original=a.member_service.directory.accounts[ACCOUNT]
        for change in [{'scope':{'level':'store','store_ids':['9895']}},
                       {'role':'hq_member_ops','scope':{'level':'company'}},
                       {'role':'executive','scope':{'level':'company'}}]:
            monkeypatch.setitem(a.member_service.directory.accounts,ACCOUNT,{**original,**change})
            with pytest.raises(ActionError,match='SESSION_POLICY_RESTART_REQUIRED'):a.run('x','session',identity=ACCOUNT)
        monkeypatch.setitem(a.member_service.directory.accounts,ACCOUNT,original)
        a.prompt+='合成提示修订'
        with pytest.raises(ActionError, match='SESSION_POLICY_RESTART_REQUIRED'):a.run('x','session',identity=ACCOUNT)
    finally:a.close()


@pytest.mark.parametrize('stage',['model','ui','history','tool'])
def test_inflight_binding_change_blocks_boundary(home,monkeypatch,stage):
    a=start(home)
    path=home/'metrics-binding.json'
    def invalidate():path.write_text(path.read_text()+'\n')
    if stage=='model':
        initial=a.member_service.policy.before_model
        def project(*args):
            result=initial(*args)
            invalidate()
            return result
        monkeypatch.setattr(a.member_service.policy,'before_model',project)
    elif stage=='ui':
        initial=a.member_service.policy.restore_observed
        def restore(*args):
            result=initial(*args)
            invalidate()
            return result
        monkeypatch.setattr(a.member_service.policy,'restore_observed',restore)
    elif stage=='history':
        initial=a.bind_session
        def bind(*args):
            result=initial(*args)
            invalidate()
            return result
        monkeypatch.setattr(a,'bind_session',bind)
        monkeypatch.setattr(a.graph,'get_state',lambda *args:pytest.fail('history released'))
    else:
        a.model.inner.plan=[[{'name':'get_member','args':{'member_id':'U1'}}]]
        initial=a.model.inner.complete
        def request(*args):
            result=initial(*args)
            invalidate()
            return result
        monkeypatch.setattr(a.model.inner,'complete',request)
        monkeypatch.setattr(a.member_service.implementation,'call',lambda *args:pytest.fail('tool executed'))
    try:
        with pytest.raises(ActionError, match='W06_SECURITY_FILES_CHANGED_REBIND_REQUIRED'):
            a.run('合成检查','inflight',identity=ACCOUNT)
        assert a.model.inner.count==(1 if stage in ('ui','tool') else 0)
        assert not a.raw_results and not a.ui_receipts
        assert a.member_service.call_as(ACCOUNT,'get_member',{'member_id':'U1'})[0]['code']=='W06_SECURITY_FILES_CHANGED_REBIND_REQUIRED'
    finally:a.close()


@pytest.mark.parametrize('failure',['diagnostic','audit','checkpoint','projection'])
def test_actual_storage_failure_contract(home,monkeypatch,failure):
    a=start(home)
    try:
        if failure=='diagnostic':
            (home/'runs').write_text('occupied')
            assert a.run('查询','diag',identity=ACCOUNT)['diagnostics']['status']=='degraded'
        elif failure=='audit':
            (home/'w06-audit.sqlite').mkdir()
            with pytest.raises(ActionError,match='W06_REQUIRED_AUDIT_UNAVAILABLE'):
                a.run('查询','audit',identity=ACCOUNT)
        elif failure=='checkpoint':
            a.saver.setup()
            a.connection.execute("create trigger readonly_checkpoint before insert on checkpoints begin select raise(abort,'fail'); end")
            with pytest.raises(ActionError,match='W06_CHECKPOINT_UNAVAILABLE'):
                a.run('查询','checkpoint',identity=ACCOUNT)
        else:
            project=a.member_service.policy.before_log
            from fde_product.models import ModelError
            def reject(identity,kind,record,session):
                if kind=='checkpoint':raise ModelError('W06_LOG_PROJECTION_FAILED')
                return project(identity,kind,record,session)
            monkeypatch.setattr(a.member_service.policy,'before_log',reject)
            with pytest.raises(ActionError,match='W06_CHECKPOINT_UNAVAILABLE'):
                a.run('查询','no-project',identity=ACCOUNT)
    finally:a.close()


def test_retirement_survives_restart_and_preserves_checkpoint(home):
    a=start(home)
    try:
        a.run('合成','same',identity=ACCOUNT)
        assert retire_home(home)['status']=='retired'
        assert retire_home(home)['status']=='already_retired'
        with pytest.raises(ActionError,match='W06_HOME_RETIRED_NEW_HOME_REQUIRED'):
            a.run('再查','same',identity=ACCOUNT)
        assert (home/'checkpoints.sqlite').is_file()
        with pytest.raises(ValueError,match='W06_HOME_RETIRED_NEW_HOME_REQUIRED'):start(home)
    finally:a.close()


def test_registered_member_input_drift_blocks_cached_service(home,tmp_path):
    # Rebase one authentic dependency onto byte-identical test input. The expected
    # content hash stays exactly as emitted by the official binder.
    path=home/'member-binding.json'
    b=json.loads(path.read_text())
    deps=b['module_dependencies']
    rel=next(k for k in deps if k.endswith('/evidence/inputs/raw/knowledge/catalog.json'))
    clone=tmp_path/'catalog.json'
    clone.write_bytes((home/rel).read_bytes())
    deps[str(clone)]=deps.pop(rel)
    path.write_text(json.dumps(b))
    a=start(home)
    try:
        who=a.member_service.identity(ACCOUNT)
        assert a.member_service.verify_identity(who) is None
        clone.write_text('{}')
        problem=a.member_service.verify_identity(who)
        assert problem['code']=='W06_SECURITY_FILES_CHANGED_REBIND_REQUIRED'
        assert a.member_service.view(who,'get_member',{}, {'status':'ok','stale':'row'},'ui')==problem
        with pytest.raises(ActionError,match=problem['code']):a.run('继续','s',identity=ACCOUNT)
    finally:a.close()


def test_newly_loaded_binding_requires_new_session(home):
    a=start(home)
    a.run('合成','old',identity=ACCOUNT)
    a.close()
    metrics=home/'metrics-binding.json'
    metrics.write_text(metrics.read_text()+'\n')
    a=start(home)
    try:
        with pytest.raises(ActionError,match='SESSION_POLICY_RESTART_REQUIRED'):a.run('继续','old',identity=ACCOUNT)
        assert a.run('重新查询','new',identity=ACCOUNT)['session_id']=='new'
    finally:a.close()


def test_scoped_hq_snapshot_used_by_integrated_service(home):
    from fde_product.w06.testing import MAIN
    a=start(home)
    try:
        who=a.member_service.identity('hq-ops-01')
        def call(name,args,session):
            return a.member_service.call(name,args,who,session_context=[session,a.session_fingerprint(who)])
        result=call('member_cohort',{**MAIN,'store_id':'1203','channel':'sms'},'one')
        assert result['status'] in ('ok','partial') and result['members']
        args={'member_id':result['members'][0]['member_id'],'query':result['query'],'snapshot_token':result['page']['snapshot_token']}
        assert call('get_member',args,'one')['presentation_scope']=='same_query_verified_cohort_context'
        assert call('get_member',args,'two')['code']=='QUERY_SNAPSHOT_MISMATCH'
    finally:a.close()


def test_live_graph_tools_never_dispatch_without_signed_run(home,monkeypatch):
    a=start(home)
    try:
        monkeypatch.setattr(a,'tool_node',lambda *args:pytest.fail('unguarded dispatch'))
        for state,expected in [({},'IDENTITY_REQUIRED'),({'identity':a.member_service.identity(ACCOUNT)},'IDENTITY_MISMATCH')]:
            with pytest.raises(ActionError,match=expected):a.graph_tools(state)
        a.current_identity=a.member_service.identity(ACCOUNT)
        with pytest.raises(ActionError,match='SESSION_POLICY_RESTART_REQUIRED'):
            a.graph_tools({'identity':a.current_identity})
    finally:a.close()


def test_http_release_rechecks_account_and_version(home):
    a=start(home)
    try:
        result=a.run('本店合成查询','one',identity=ACCOUNT)
        a.check_response(ACCOUNT,result)
        with pytest.raises(ActionError,match='SESSION_POLICY_RESTART_REQUIRED'):
            a.check_response('exec-01',result)
        retire_home(home)
        with pytest.raises(ActionError,match='W06_HOME_RETIRED_NEW_HOME_REQUIRED'):
            a.check_response(ACCOUNT,result)
    finally:a.close()


def test_real_metric_totals_and_partial_keep_usage_and_safe_first_files(home):
    a=start(home)
    try:
        for metric,expected,calls in [('paid_order_count','ok',2),('buyer_count','partial',1)]:
            model=a.model.inner
            model.plan=[[{'name':'query_metrics','args':{'question':'合成数字查询'}}],'final']
            model.metric_plan=[{'status':'query','metrics':[metric],'start':'2025-07-01','end':'2025-08-01','group_by':[],'filters':[]}]
            result=a.run('合成数字查询',metric,identity='hq-ops-01')
            observed=result['observations'][0]['result']
            assert observed['status']==expected and observed['rows']
            assert observed['model_calls_with_usage']==calls
            assert 'total_tokens' in observed['model_usage']
            records=list((home/'metric-runs'/observed['trace_id']).glob('*.json'))
            assert len(records)==(5 if expected=='ok' else 4)
            for path in records:
                view=json.loads(path.read_text())
                assert view['record_type']=='metric_diagnostic'
                assert not {'question','messages','reply','rows','intent','answer','call'}&view.keys()
    finally:a.close()


def test_process_restart_reuses_same_version_history(home):
    runner="""
import json,sys
from pathlib import Path
from fde_product.w05.registry import product_extension
from fde_product.w06.recording import RecordingModel
home=Path(sys.argv[1])
cls,kw=product_extension(home)
agent=cls(home,RecordingModel(home/'process-requests'),**kw)
try:
    result=agent.run(sys.argv[2],'process-restart',identity='store-1203-01')
    print(json.dumps({'context':result['context_sha256'],'session':result['session_id']}))
finally:agent.close()
"""
    summaries=[]
    for text in ('合成第一轮意图','继续合成意图'):
        proc=subprocess.run([sys.executable,'-B','-c',runner,str(home),text],capture_output=True,text=True)
        assert proc.returncode==0,proc.stderr[-1000:]
        summaries.append(json.loads(proc.stdout.strip().splitlines()[-1]))
    assert summaries[0]==summaries[1]
    second=json.loads(sorted((home/'process-requests').glob('*.json'))[-1].read_text())
    assert any(m.get('content')=='合成第一轮意图' for m in second['messages'])
    assert any(m.get('content')=='继续合成意图' for m in second['messages'])
