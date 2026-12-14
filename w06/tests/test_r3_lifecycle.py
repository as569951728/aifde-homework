"""R3 development tests use synthetic inputs, explicit identities and local models."""
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3

import pytest

from fde_product.actions import ActionError
from fde_product.metrics.agent import MetricsAgent
from fde_product.metrics.common import dump
from fde_product.w06.agent import SecureMemberAgent
from fde_product.w06.policy import load_policy

ROOT = Path(__file__).resolve().parents[1]
CUSTOMER = ROOT / 'customer/w06'
WHO = {'account_id':'local', 'mode':'account', 'role':'store_manager', 'scope_level':'store', 'store_ids':['1203']}
SECRET = 'PRIVATE_SYNTHETIC_DIAGNOSTIC'


def policy():
    return load_policy(CUSTOMER/'policy.py', {'customer_dir':CUSTOMER,'policy_file':CUSTOMER/'security_policy.yaml'})


class Model:
    mode = 'recording'
    last_call = {'private':SECRET}

    def __init__(self, replies):
        self.replies = iter(replies)
        self.received = []

    def complete(self, messages, tools):
        self.received.append(json.loads(messages[1]['content']))
        return {'content':json.dumps(next(self.replies))}, {'total_tokens':3}


def metric(tmp_path, replies):
    project = tmp_path/'project'
    for name, value in {'catalog':[], 'scope':{}, 'dataset':{'private':SECRET},
                        'dimensions':{'dimensions':{}}}.items():
        dump(project/(name+'.json'), value)
    m = MetricsAgent(project, tmp_path/'runs', Model(replies))
    p = policy()
    m.record_guard = lambda record: p.before_log(WHO,'metric_trace',record,'s')
    return m


@pytest.mark.parametrize('fault', ['none','projection','disk','directory'])
def test_first_write_each_file_and_optional_failure(tmp_path, monkeypatch, fault):
    m = metric(tmp_path, [{'status':'query','metrics':['x']}, {'answer':SECRET}])
    from fde_product.metrics import engine
    monkeypatch.setattr(engine,'query_worker',lambda project, intent: {'status':'ok','rows':[[SECRET]],'columns':['x']})
    seen = {}
    def writer(path, view):
        assert SECRET not in json.dumps(view)
        seen[path.name] = view
        if fault=='disk': raise OSError(SECRET)
        dump(path,view)
    m.record_writer = writer
    if fault=='projection':
        def broken(record): raise ValueError(SECRET)
        m.record_guard = broken
    if fault=='directory':
        m.out.write_text('occupied')
    r = m.ask(SECRET, [{'role':'user','content':SECRET}])
    assert r['status']=='ok' and r['answer']==SECRET and r['rows']==[[SECRET]]
    assert r['model_usage']=={'total_tokens':6} and r['model_calls_with_usage']==2
    assert m.model.received[0]['history'][0]['content']==SECRET
    assert m.model.received[1]['result']['rows']==[[SECRET]]
    if fault=='none':
        assert set(seen)=={'dataset_snapshot.json','intent-trace.json','query_result.json','answer-trace.json','result.json'}
    else:
        assert r['diagnostics']['status']=='degraded'
        assert SECRET not in str(r['diagnostics'])
    if fault=='projection': assert not seen
    for path in m.out.glob('*/*.json'):
        assert SECRET not in path.read_text()


def test_error_trace_does_not_write_exception_or_last_call(tmp_path):
    m = metric(tmp_path, [])
    def fail(*args): raise ValueError(SECRET)
    m.model.complete = fail
    r = m.ask(SECRET)
    assert r['status']=='error'
    files = sorted(m.out.glob('*/*.json'))
    assert {f.name for f in files}=={'dataset_snapshot.json','intent-trace.json','result.json'}
    for f in files:
        assert SECRET not in f.read_text()


def test_foreign_or_missing_owner_never_loads_graph(tmp_path):
    agent = SecureMemberAgent.__new__(SecureMemberAgent)
    # Match normal constructor state; this old unit intentionally bypasses __init__.
    agent.model = SimpleNamespace(inner=None)
    agent.connection = sqlite3.connect(tmp_path/'old.sqlite')
    agent.connection.executescript('''
        create table w06_session_owner(session_id text primary key, account_id text, created_at text);
        create table w06_session_policy(session_id text primary key, ref text);
        create table w06_session_batch(session_id text primary key, batch_id text not null);
        create table checkpoints(thread_id text, checkpoint blob);
        insert into checkpoints values ('unowned', 'body');
        insert into w06_session_owner values ('old','local','old');
        insert into w06_session_owner values ('foreign','other','old');
    ''')
    agent.member_service = SimpleNamespace(policy_for=lambda who:policy(), verify_identity=lambda who:None)
    agent.session_fingerprint = lambda who:'f'*64
    for session,code in [('unowned','SESSION_OWNER_UNKNOWN'),('old','SESSION_POLICY_RESTART_REQUIRED'),('foreign','SESSION_IDENTITY_MISMATCH')]:
        with pytest.raises(ActionError, match=code):
            agent.bind_session(session,WHO)


@pytest.mark.parametrize('code',['SESSION_POLICY_RESTART_REQUIRED','W06_CHECKPOINT_UNAVAILABLE','W06_REQUIRED_AUDIT_UNAVAILABLE'])
def test_rejected_web_run_clears_old_answer_evidence_and_references(code):
    import shutil
    import subprocess
    from fde_product.web import PAGE
    from fde_product.interaction import SESSION_RESET_ERRORS,error_message
    assert code in SESSION_RESET_ERRORS
    assert '新建任务' in error_message('SESSION_POLICY_RESTART_REQUIRED')
    node=shutil.which('node')
    if not node:pytest.skip('Node is needed to exercise rendered page handlers')
    script=PAGE.split('<script>',1)[1].split('</script>')[0]
    before="""
    const assert=require('node:assert/strict');
    const elements={};
    const document={getElementById:id=>elements[id]??=( {replaceChildren(){this.children=[]}} ),
                    querySelectorAll:()=>[]};
    """
    after="""
    (async()=>{
      session='old';confirmation={};lastAction='old-action';
      for(const name of ['answer','evidence','draft','text'])el(name).textContent='old private';
      el('text').value='old question';
      global.fetch=async()=>({ok:false,json:async()=>({error:'SESSION_POLICY_RESTART_REQUIRED',
                                           message:'请新建任务',reset_session:true})});
      await el('send').onclick();
      assert.equal(session,null);assert.equal(confirmation,null);assert.equal(lastAction,null);
      assert.equal(el('answer').textContent,'新任务');assert.equal(el('evidence').textContent,'');
      assert.equal(el('draft').textContent,'');assert.equal(el('text').value,'');
      assert.equal(el('status').textContent,'请新建任务');
    })().catch(err=>{console.error(err);process.exit(1)});
    """
    if code=='W06_REQUIRED_AUDIT_UNAVAILABLE':
        after=after.replace('reset_session:true','reset_session:true,evidence:{local_trace:{status:"unconfirmed"}}')
        after=after.replace("assert.equal(el('evidence').textContent,'');","assert.equal(JSON.parse(el('evidence').textContent).local_trace.status,'unconfirmed');")
    after=after.replace('SESSION_POLICY_RESTART_REQUIRED',code)
    proc=subprocess.run([node,'-e',before+script+after],capture_output=True,text=True)
    assert proc.returncode==0,proc.stderr
