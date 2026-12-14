"""Bound, budgeted Chat Completions transport. Recording uses the same admission path.

This is a local operator-controlled course entry, not a corporate approval service.
The live transport is never constructed by recording mode and has no proxy fallback.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
import multiprocessing
from pathlib import Path
import re
import sqlite3
import ssl
import threading
import time
from urllib import request,error
import uuid

from ..models import CompatibleModel, ModelError, NoRedirect
from .budget import BudgetLedger, BudgetError, MAX_COMPLETION_TOKENS
from .transport_diagnostics import TransportFailure, diagnostic as failure_diagnostic, transport_code
from .response import ResponseContractError, canonical_response, response_diagnostic, provider_identifiers

ENDPOINT = 'https://api.deepseek.com/chat/completions'
MODEL = 'deepseek-flash'
POLICY = 'qinghe-course-exp@3'
COURSE_TASKS_SHA256 = '8b0bdaebbfd1086ee1be2dce0c5e54186f786a0bba97902e61496fee36bfce83'
ACCOUNT_TASK_DIGESTS = {
    "hq-ops-01": "42e7f22b0b65f820323b32994b8764d88f63d053ecb530eaf084e8da99e4090d",
    "region-east-01": "fc19f70c398079bf818256487169727d2e1778380c919f0d21051bd3a3643ff9",
    "region-north-01": "9ea299a90c4bda970c9e48ac5eb1175dec8eef610bbed5bdefca897d854d70a4",
    "store-1203-01": "bb2c10b82d41b973f2f046fb738b37e51c272755d2af117da1700aaa27145944",
    "store-9895-01": "dc41a4c7937af6a47dcebd4ef7ed6894207c504b5e815aa6aaea03d3e79a7ce7",
    "store-1004-01": "ccadf67196ba0018f772f456daae8686f6720231ffc0c0b5fbe2c869c4909977",
    "exec-01": "5bd53780b596fbba061220e0256a342e06a2c7470e9ea4f66b4e54042c1bfa8f"
}
TOOLS = {'get_member','member_cohort','member_relations','query_metrics','retrieve_knowledge','submit_member_analysis'}
BINDINGS = ('member-binding.json','metrics-binding.json','security-binding.json')
MAX_BODY_BYTES = 2_000_000


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False).encode()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(ok, code):
    if not ok: raise ModelError(code)


def private_write(path, data):
    path=Path(path)
    require(not path.is_symlink(), 'W06_EGRESS_EVIDENCE_PATH')
    fd=os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd,'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())


def error_code(exc):
    code=getattr(exc,'code','')
    return code if isinstance(code,str) and re.fullmatch('[A-Z][A-Z0-9_]{0,99}',code) else 'W06_TRANSPORT_OR_EVIDENCE_FAILED'


def check_environment():
    forbidden={'SSLKEYLOGFILE','SSL_CERT_FILE','SSL_CERT_DIR','REQUESTS_CA_BUNDLE'}
    require(not any(k in forbidden or k.startswith('OTEL_EXPORTER_OTLP') for k in os.environ),
            'W06_EXTERNAL_DIAGNOSTICS_ENV_FORBIDDEN')


def validate_live_tasks(home,tasks):
    require(isinstance(tasks, list) and len(tasks) == 5, 'W06_LIVE_TASK_SCOPE')
    required = {'id', 'account_id', 'text', 'session_id'}
    require(all(isinstance(t, dict) and set(t) == required for t in tasks), 'W06_LIVE_TASK_SCOPE')
    questions = [{k: t[k] for k in ('id', 'account_id', 'text')} for t in tasks]
    require(hashlib.sha256(encoded(questions)).hexdigest() == ACCOUNT_TASK_DIGESTS.get(tasks[0]['account_id']), 'W06_LIVE_TASK_SCOPE')
    sessions = [t['session_id'] for t in tasks]
    require(all(isinstance(s, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', s) for s in sessions)
            and len(set(sessions)) == 1, 'W06_LIVE_SESSION_SCOPE')
    return questions


def require_unused_sessions(home,tasks):
    p=Path(home)/'checkpoints.sqlite'
    if not p.exists():return
    with sqlite3.connect(p) as db:
        tables={r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        for session in {t['session_id'] for t in tasks}:
            for table,column in (('w06_session_owner','session_id'),('w06_session_policy','session_id'),('checkpoints','thread_id'),('writes','thread_id')):
                if table in tables:
                    require(not db.execute(f'select 1 from {table} where {column}=? limit 1',[session]).fetchone(),
                            'W06_FRESH_SESSION_REQUIRED')


def validate_attestations(value, home):
    require(isinstance(value,dict),'W06_LIVE_ATTESTATIONS_REQUIRED')
    required={'credential_env','checked_at','offline_candidate_sha256','offline_evidence_ref','offline_evidence_sha256','verified_model','authorization_sha256'}
    require(set(value)==required and value['credential_env'] in {'DEEPSEEK_API_KEY','FDE_MODEL_KEY'}
            and value['verified_model']==MODEL and value['authorization_sha256']=='23a549d5a547952550ea0c001b95c95e2225e7ae879c7bd70cb3fe9b16c8c2b7','W06_LIVE_CONDITIONS_PENDING')
    checked=datetime.fromisoformat(value['checked_at']);now=datetime.now(timezone.utc)
    require(checked.utcoffset() is not None and 0<=(now-checked).total_seconds()<=7200,'W06_ATTESTATION_EXPIRED')
    manifest=plain_json(Path(home).parents[1]/'source-manifest.json')
    require(value['offline_candidate_sha256']==manifest.get('candidate_sha256'),'W06_OFFLINE_CANDIDATE_MISMATCH')
    evidence=Path(value['offline_evidence_ref'])
    require(evidence.is_absolute() and not evidence.is_symlink() and evidence.is_file()
            and sha(evidence)==value['offline_evidence_sha256'],'W06_OFFLINE_EVIDENCE_REQUIRED')
    verdict=plain_json(evidence)
    require(verdict.get('schema')=='w06-controlled-offline-1' and verdict.get('decision')=='passed'
            and verdict.get('candidate_sha256')==value['offline_candidate_sha256']
            and verdict.get('scope')=='controlled-egress-offline'
            and verdict.get('live_tasks_sha256')==COURSE_TASKS_SHA256,
            'W06_OFFLINE_EVIDENCE_REQUIRED')


def plain_json(path):
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result: raise ValueError('duplicate')
            result[k]=v
        return result
    p=Path(path)
    require(p.is_file() and not p.is_symlink(),'W06_EGRESS_FILE_REQUIRED')
    return json.loads(p.read_text(),object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('constant')))


def validate_body(body):
    require(isinstance(body,dict),'W06_EGRESS_BODY')
    base={'model','messages','stream','max_tokens','thinking','reasoning_effort'}
    require(set(body) in (base,base|{'tools','tool_choice'}),'W06_EGRESS_PARAMETERS')
    require(body['model']==MODEL and body['stream'] is False
            and type(body['max_tokens']) is int and body['max_tokens'] in (8192,MAX_COMPLETION_TOKENS)
            and body['thinking']=={'type':'enabled'} and body['reasoning_effort']=='low','W06_EGRESS_PARAMETERS')
    require(isinstance(body['messages'],list) and bool(body['messages']),'W06_EGRESS_MESSAGES')
    for m in body['messages']:
        require(isinstance(m,dict) and set(m)<={'role','content','name','tool_calls','tool_call_id','reasoning_content'}
                and m.get('role') in {'system','user','assistant','tool'},'W06_EGRESS_MESSAGES')
        require(m.get('content') is None or isinstance(m.get('content'),str),'W06_EGRESS_TEXT_ONLY')
        for key in ('name','tool_call_id','reasoning_content'):
            require(key not in m or m[key] is None or isinstance(m[key],str),'W06_EGRESS_MESSAGES')
        if 'tool_calls' in m:
            require(m['role']=='assistant' and isinstance(m['tool_calls'],list),'W06_EGRESS_TOOL_CALL')
            for c in m['tool_calls']:
                require(isinstance(c,dict) and set(c)=={'id','type','function'} and c['type']=='function'
                        and isinstance(c['id'],str) and isinstance(c['function'],dict)
                        and set(c['function'])=={'name','arguments'} and c['function']['name'] in TOOLS
                        and isinstance(c['function']['arguments'],str),'W06_EGRESS_TOOL_CALL')
    if 'tools' in body:
        require(body['tool_choice']=='auto' and isinstance(body['tools'],list) and bool(body['tools']), 'W06_EGRESS_TOOLS')
        for t in body['tools']:
            require(isinstance(t,dict) and set(t)=={'type','function'} and t['type']=='function','W06_EGRESS_TOOLS')
            f=t['function']
            require(isinstance(f,dict) and set(f)<={'name','description','parameters','strict'}
                    and f.get('name') in TOOLS and isinstance(f.get('parameters'),dict),'W06_EGRESS_TOOLS')
    require(len(encoded(body))<=MAX_BODY_BYTES,'W06_EGRESS_BODY_SIZE')
    return body


class RecordingTransport:
    """Consumes API-shaped fixture responses or a local callable; never opens a socket."""
    mode='recording'
    def __init__(self, responses):
        self.responses=responses if callable(responses) else iter(deepcopy(responses))
        self.requests=[]

    def send(self, body, timeout):
        self.requests.append(bytes(body))
        try: response=self.responses(json.loads(body)) if callable(self.responses) else next(self.responses)
        except StopIteration: raise ModelError('W06_RECORDING_RESPONSES_EXHAUSTED') from None
        return deepcopy(response),{}


def _https_worker(pipe, body, key, timeout, deadline):
    """Spawned one-request worker. Parent kills it at the hard deadline; no raw disk copy."""
    stage='worker_start'
    try:
        check_environment()
        require(time.monotonic()<deadline,'MODEL_TIMEOUT')
        context=ssl.create_default_context();context.keylog_filename=None
        req=request.Request(ENDPOINT,data=body,method='POST',headers={
            'Content-Type':'application/json','Authorization':'Bearer '+key})
        opener=request.build_opener(request.ProxyHandler({}),NoRedirect,request.HTTPSHandler(context=context))
        stage='worker_ready'
        pipe.send_bytes(b'READY')
        require(pipe.poll(max(0,deadline-time.monotonic())) and pipe.recv_bytes(8)==b'GO','W06_SEND_NOT_GRANTED')
        require(time.monotonic()<deadline,'MODEL_TIMEOUT')
        stage='http_open'
        with opener.open(req,timeout=min(timeout,deadline-time.monotonic())) as response:
            stage='response_read'
            raw=response.read(2_000_001)
            require(len(raw)<=2_000_000,'W06_EGRESS_RESPONSE_LIMIT')
            headers={k.lower():v for k,v in response.headers.items() if k.lower() in {'x-request-id','request-id'}}
        stage='response_decode'
        parsed=json.loads(raw)
        stage='worker_result'
        pipe.send_bytes(encoded({'response':parsed,'headers':headers}))
    except BaseException as exc:
        info=failure_diagnostic(exc,stage)
        code=transport_code(exc)
        if isinstance(exc,error.HTTPError):exc.close()
        pipe.send_bytes(encoded({'error':code,'diagnostic':info}))
    finally:pipe.close()


def isolated_https(body,key,timeout,authorize):
    """The kill deadline covers DNS, TLS, headers and slow reads, including worker startup."""
    ctx=multiprocessing.get_context('spawn');reader,writer=ctx.Pipe(duplex=True)
    deadline=time.monotonic()+timeout
    worker=ctx.Process(target=_https_worker,args=(writer,body,key,timeout,deadline),daemon=True)
    worker.start();writer.close()
    def expire():
        if worker.is_alive():worker.terminate()
    timer=threading.Timer(max(0,deadline-time.monotonic()),expire);timer.daemon=True;timer.start()
    stage='worker_ready'
    try:
        remaining=deadline-time.monotonic()
        require(remaining>0 and reader.poll(remaining),'MODEL_TIMEOUT')
        ready=reader.recv_bytes(4_000_000)
        if ready!=b'READY':
            data=json.loads(ready)
            info=data.get('diagnostic',{})
            raise TransportFailure(data.get('error','W06_SEND_NOT_GRANTED'),info.get('stage','worker_ready'),info.get('category','unexpected'),info.get('http_status'))
        stage='send_grant'
        authorize()
        require(time.monotonic()<deadline,'MODEL_TIMEOUT')
        reader.send_bytes(b'GO')
        stage='worker_result'
        remaining=deadline-time.monotonic()
        require(remaining>0 and reader.poll(remaining),'MODEL_TIMEOUT')
        data=json.loads(reader.recv_bytes(4_000_000))
        require(time.monotonic()<deadline,'MODEL_TIMEOUT')
        if 'error' in data:
            info=data.get('diagnostic',{})
            raise TransportFailure(data['error'],info.get('stage','worker_result'),info.get('category','unexpected'),info.get('http_status'))
        return data['response'],data['headers']
    except (EOFError,OSError) as exc:
        if stage=='send_grant':raise
        expired=time.monotonic()>=deadline
        raise TransportFailure('MODEL_TIMEOUT' if expired else 'MODEL_TIMEOUT_OR_WORKER_FAILED',
                               stage,'timeout' if expired else 'worker_closed') from None
    except ModelError as exc:
        if type(exc) is TransportFailure or stage=='send_grant':raise
        info=failure_diagnostic(exc,stage)
        raise TransportFailure(exc.code,stage,info['category']) from None
    finally:
        timer.cancel();reader.close()
        if worker.is_alive():worker.terminate()
        worker.join(timeout=1)
        if worker.is_alive():worker.kill();worker.join(timeout=1)
        worker.close()


class DirectTransport:
    mode='live'
    def __init__(self,key):
        check_environment()
        require(isinstance(key,str) and bool(key.strip()) and '\n' not in key and '\r' not in key,'W06_CREDENTIAL_REQUIRED')
        self.__key=key
        self.send_attempts=0
        self.parsed_success_responses=0

    def clear_credential(self):
        self.__key=None

    def send(self, body, timeout, *, authorize):
        check_environment()
        self.send_attempts+=1
        response,headers=isolated_https(body,self.__key,timeout,authorize)
        self.parsed_success_responses+=1
        return response,headers


def create_permit(home, mode, tasks, *, attestations=None):
    """Creates one bounded local batch. Live evidence is operator supplied, never inferred."""
    home=Path(home).resolve(strict=True)
    check_environment()
    require(mode in {'recording','live'}, 'W06_BATCH_MODE')
    require(isinstance(tasks,list) and 0<len(tasks)<=30,'W06_TASKS_REQUIRED')
    seen=set()
    for t in tasks:
        require(isinstance(t,dict) and set(t)<={'id','text','account_id','session_id','plan','metric_plan','responses'}
                and all(isinstance(t.get(k),str) and t[k] for k in ('id','text','account_id','session_id')),
                'W06_TASK_SPEC')
        require(t['id'] not in seen and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',t['session_id'])
                and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',t['id']), 'W06_TASK_SPEC')
        seen.add(t['id'])
    validate_live_tasks(home, [{k: t[k] for k in ('id','account_id','text','session_id')} for t in tasks])
    require_unused_sessions(home, tasks)
    binding_hashes={n:sha(home/n) for n in BINDINGS}
    root=home/'controlled'
    require(not root.is_symlink(),'W06_BATCH_PATH')
    root.mkdir(mode=0o700,exist_ok=True)
    require(root.stat().st_mode&0o077==0,'W06_BATCH_DIRECTORY_PRIVATE')
    batch_id=uuid.uuid4().hex;folder=root/batch_id;folder.mkdir(mode=0o700)
    now=datetime.now(timezone.utc)
    if mode=='live':
        validate_attestations(attestations,home);validate_live_tasks(home,tasks);require_unused_sessions(home,tasks)
    private_write(folder/'tasks.json',encoded(tasks))
    permit={'version':'w06-controlled-1','batch_id':batch_id,'mode':mode,'home':str(home),
            'policy':POLICY,'endpoint':ENDPOINT,'model':MODEL,'budget_cny':None,'dataset':'course_synthetic_w05_v6.1',
            'created_at':now.isoformat(),'valid_until':(now+timedelta(hours=2)).isoformat(),
            'run_deadline':(now+timedelta(hours=1)).isoformat(),'bindings':binding_hashes,
            'tasks_sha256':sha(folder/'tasks.json'),'attestations':attestations if mode=='live' else None}
    private_write(folder/'permit.json',encoded(permit))
    ledger=BudgetLedger(folder/'budget.sqlite',batch_id,create=True);ledger.close()
    return folder/'permit.json'


class ControlledModel(CompatibleModel):
    def __init__(self,permit_path,transport):
        self.permit_path=Path(permit_path)
        require(not self.permit_path.is_symlink(),'W06_BATCH_PATH')
        self.permit_path=self.permit_path.resolve(strict=True)
        self.folder=self.permit_path.parent
        self.permit=plain_json(self.permit_path);self.permit_digest=sha(self.permit_path)
        require(self.permit.get('mode') in {'recording','live'} and self.permit.get('version') == 'w06-controlled-1',
                'W06_EXPERIMENT_RECORDING_ONLY')
        self.interactive=self.permit.get('version')=='w06-interactive-1'
        require(type(transport) in {RecordingTransport,DirectTransport}
                and self.permit.get('mode')==transport.mode,'W06_TRANSPORT_MODE_MISMATCH')
        self.transport=transport;self.mode='controlled_'+transport.mode
        # Real credentials belong only to DirectTransport. The inherited adapter never uses this placeholder.
        super().__init__(url=ENDPOINT,key='controlled-transport-not-a-credential',model=MODEL,
            request_profile='deepseek-low',max_tokens=8192,retry_max_tokens=MAX_COMPLETION_TOKENS,retry_timeout=180,
            token_limit_field='max_tokens',wire_format='legacy-top-level',gateway_cache_bypass=False)
        self.timeout=90;self.cache_bypass=False
        self.context=None;self.task=None
        self.failure_code=None
        self.diagnostic_failure_code=None
        self.monotonic_deadline=time.monotonic()+max(0,(datetime.fromisoformat(self.permit['run_deadline'])-datetime.now(timezone.utc)).total_seconds())
        self.ledger=BudgetLedger(self.folder/'budget.sqlite',self.permit['batch_id'])
        if self.interactive:
            from .interaction_runtime import InteractionLedger
            self.ledger=InteractionLedger(self.ledger,self.permit['budget_root'],self.permit['budget_group_sha256'])
        try:self._check_permit()
        except BaseException:self.ledger.close();raise

    def _check_permit(self):
        if self.interactive:
            from .interaction_runtime import check_permit
            return check_permit(self)
        p=self.permit
        require(sha(self.permit_path)==self.permit_digest and not self.permit_path.is_symlink(),'W06_BATCH_CHANGED')
        require(set(p)=={'version','batch_id','mode','home','policy','endpoint','model','budget_cny','dataset',
                         'created_at','valid_until','run_deadline','bindings','tasks_sha256','attestations'},'W06_BATCH_INVALID')
        require(p['version']=='w06-controlled-1' and p['policy']==POLICY and p['endpoint']==ENDPOINT
                and p['model']==MODEL and p['budget_cny'] is None
                and p['dataset']=='course_synthetic_w05_v6.1','W06_BATCH_INVALID')
        require(self.folder==Path(p['home'])/'controlled'/p['batch_id'] and re.fullmatch('[0-9a-f]{32}',p['batch_id']), 'W06_BATCH_PATH')
        start,end,deadline=[datetime.fromisoformat(p[n]) for n in ('created_at','valid_until','run_deadline')]
        now=datetime.now(timezone.utc)
        require(all(v.utcoffset() is not None for v in (start,end,deadline)) and start<=now<min(end,deadline)
                and 0<(end-start).total_seconds()<=7200 and 0<(deadline-start).total_seconds()<=3600,'W06_BATCH_EXPIRED')
        require(time.monotonic()<self.monotonic_deadline,'W06_BATCH_EXPIRED')
        require(set(p['bindings'])==set(BINDINGS) and all(sha(Path(p['home'])/n)==h for n,h in p['bindings'].items()),'W06_BATCH_BINDING_CHANGED')
        require(sha(self.folder/'tasks.json')==p['tasks_sha256'],'W06_BATCH_TASKS_CHANGED')
        require(not (Path(p['home'])/'w06-retired.json').exists(),'W06_HOME_RETIRED_NEW_HOME_REQUIRED')
        status=self.ledger.snapshot()
        require(not status['stopped'],'W06_BATCH_STOPPED')
        tasks = plain_json(self.folder/'tasks.json')
        if p['mode']=='live':
            validate_attestations(p['attestations'],p['home'])
            validate_live_tasks(p['home'],tasks)
        validate_live_tasks(p['home'], [{k: t.get(k) for k in ('id','account_id','text','session_id')} for t in tasks])

    def select_task(self, task_id):
        require(not self.interactive,'W06_INTERACTION_DYNAMIC_TURN_REQUIRED')
        try:
            self._check_permit()
            tasks=plain_json(self.folder/'tasks.json');matches=[t for t in tasks if t['id']==task_id]
            require(len(matches)==1,'W06_TASK_NOT_ALLOWED')
            require(not (self.folder/(task_id+'.task-completion.json')).exists(),'W06_TASK_ALREADY_FINISHED')
            if self.permit['mode']=='live':
                index=tasks.index(matches[0])
                require(all((self.folder/(t['id']+'.task-completion.json')).is_file() for t in tasks[:index]),'W06_TASK_ORDER')
            if task_id=='W05-MODEL-A2':
                p=self.folder/'W05-MODEL-A1.task-completion.json'
                require(p.is_file(),'W06_A1_SUCCESS_REQUIRED');prior=plain_json(p)
                require(prior.get('status')=='completed' and prior.get('validation_passed') is True
                        and prior.get('permit_sha256')==self.permit_digest
                        and prior.get('session_sha256')==hashlib.sha256(matches[0]['session_id'].encode()).hexdigest(),
                        'W06_A1_SUCCESS_REQUIRED')
            self.task=matches[0];return deepcopy(self.task)
        except BaseException as exc:self.abort(error_code(exc));raise

    def finish_task(self,result):
        """Called by the Agent after its audit boundary, before releasing the local result."""
        try:
            require(self.failure_code is None,self.failure_code or 'W06_BATCH_STOPPED')
            self._check_permit()
            require(self.task is not None,'W06_TASK_NOT_ALLOWED')
            record={'task_id':self.task['id'],'status':result.get('status'),
                    'validation_passed':result.get('result',{}).get('validation_passed') is True,
                    'session_sha256':hashlib.sha256(self.task['session_id'].encode()).hexdigest(),
                    'permit_sha256':self.permit_digest,'context_sha256':result.get('context_sha256'),
                    'audit_event':result.get('audit_event')}
            private_write(self.folder/(self.task['id']+'.task-completion.json'),encoded(record))
            self.task=None
        except BaseException as exc:self.abort(error_code(exc));raise

    def validate_task(self,text,session,account_id,action_mode=False,resume=None,time_choice=None):
        try:
            self._check_permit()
            require(self.task is not None and self.task['text']==text and self.task['session_id']==session
                    and self.task['account_id']==account_id and action_mode is False and resume is None
                    and (time_choice==self.task.get('time_choice') if self.interactive else time_choice is None),'W06_TASK_NOT_ALLOWED')
        except BaseException as exc:
            self.abort(error_code(exc));raise

    def abort(self,code):
        if self.failure_code is None:self.failure_code=code
        try:self.ledger.stop(code)
        except BudgetError:pass

    def complete(self,messages,tools):
        raise ModelError('W06_EGRESS_WITHOUT_AGENT')

    def complete_guarded(self,messages,tools,agent,identity,kind):
        require(self.context is None,'W06_CONCURRENT_MODEL_REQUEST')
        self.context=(agent,deepcopy(identity),kind)
        try:
            self._check_context()
            return super().complete(messages,tools)
        except BaseException as exc:
            self.abort(error_code(exc))
            raise
        finally:self.context=None

    def _check_context(self):
        check_environment()
        self._check_permit();require(self.context is not None,'W06_EGRESS_WITHOUT_AGENT')
        require(type(self.transport) is (RecordingTransport if self.permit['mode']=='recording' else DirectTransport),
                'W06_TRANSPORT_MODE_MISMATCH')
        agent,identity,kind=self.context
        require(Path(agent.home).resolve()==Path(self.permit['home']) and self.task is not None
                and identity.get('account_id')==self.task['account_id']
                and agent.current_session==self.task['session_id']
                and agent.current_identity==identity,'W06_EGRESS_IDENTITY_CHANGED')
        policy=agent.member_service.policy_for(identity)
        require(policy.stamp()['ref']==POLICY and getattr(policy,'runtime_security_enabled',False)
                and getattr(policy,'controlled_egress_required',False),'W06_EGRESS_POLICY_REQUIRED')
        problem=agent.runtime_problem(identity)
        if problem:raise ModelError(problem['code'])
        if hasattr(agent,'connection'):
            owner=agent.connection.execute('select batch_id from w06_session_batch where session_id=?',
                                           [agent.current_session]).fetchone()
            require(owner==(self.permit['batch_id'],),'W06_SESSION_BATCH_MISMATCH')
        from ..observability import FileExporter
        processors=agent.provider._active_span_processor._span_processors
        require(bool(processors) and all(type(getattr(p,'span_exporter',None)) is FileExporter
                and p.span_exporter.path.resolve()==Path(agent.home).resolve()/'trace.jsonl' for p in processors),
                'W06_REMOTE_TELEMETRY_FORBIDDEN')
        return agent,identity,policy,kind

    def _send(self,payload,timeout):
        attempt=uuid.uuid4().hex;reserved=False;settled=False
        diagnostic=None;stage='request_admission';request_saved=False;response_parsed=False
        send_granted=False;transport_invoked=False;started=time.monotonic()
        try:
            agent,identity,policy,kind=self._check_context()
            require(self.url==ENDPOINT and self.model==MODEL and self.request_profile=='deepseek-low'
                    and self.timeout==90 and self.retry_timeout==180 and self.max_tokens==8192
                    and self.retry_max_tokens==MAX_COMPLETION_TOKENS and self.token_limit_field=='max_tokens'
                    and not self.cache_bypass and not self.gateway_cache_bypass,'W06_MODEL_CONFIG_CHANGED')
            validate_body(payload)
            messages,tools=policy.before_model(identity,deepcopy(payload['messages']),deepcopy(payload.get('tools',[])),agent.current_session,kind)
            require(messages==payload['messages'] and tools==payload.get('tools',[]),'W06_UNPROCESSED_WIRE_BODY')
            wire=encoded(payload);digest=hashlib.sha256(wire).hexdigest()
            stage='budget_reservation'
            self.ledger.reserve(attempt,digest);reserved=True
            stage='request_evidence'
            private_write(self.folder/(attempt+'.request.json'),wire)
            request_saved=True;stage='request_metadata'
            private_write(self.folder/(attempt+'.meta.json'),encoded({'attempt_id':attempt,'body_sha256':digest,
                'batch_id':self.permit['batch_id'],'task_id':self.task['id'],'policy':POLICY,
                'account_sha256':hashlib.sha256(identity['account_id'].encode()).hexdigest(),
                'session_sha256':hashlib.sha256(agent.current_session.encode()).hexdigest(),
                'bindings':self.permit['bindings'],'permit_sha256':self.permit_digest,
                'event':'request_admitted_before_transport',
                'mode':self.transport.mode,'endpoint':ENDPOINT,'max_tokens':payload['max_tokens']}))
            stage='pre_transport_context'
            self._check_context()
            # The exact immutable bytes written above are the bytes given to the transport.
            remaining=(min(datetime.fromisoformat(self.permit['valid_until']),datetime.fromisoformat(self.permit['run_deadline']))-datetime.now(timezone.utc)).total_seconds()
            allowance=min(timeout,180,remaining,self.monotonic_deadline-time.monotonic())
            require(allowance>0,'W06_BATCH_EXPIRED')
            if type(self.transport) is DirectTransport:
                def grant():
                    nonlocal stage,send_granted
                    stage='send_grant'
                    self._check_context()
                    private_write(self.folder/(attempt+'.grant.json'),encoded({'event':'worker_ready_send_granted',
                        'attempt_id':attempt,'body_sha256':digest,'permit_sha256':self.permit_digest}))
                    send_granted=True;stage='transport'
                stage='transport';transport_invoked=True
                response,headers=self.transport.send(wire,allowance,authorize=grant)
            else:
                stage='transport';transport_invoked=True
                response,headers=self.transport.send(wire,allowance)
            response_parsed=True;stage='response_contract'
            diagnostic=response_diagnostic(response,headers)
            response=canonical_response(response,TOOLS)
            usage = response.get('usage')
            completion = usage.get('completion_tokens') if isinstance(usage, dict) else None
            if type(completion) is int and completion > payload['max_tokens']:
                raise ResponseContractError('W06_INVALID_MODEL_RESPONSE','usage_above_request_limit')
            reply=response['choices'][0]['message']
            # The provider-only index has been checked and removed. The original
            # outgoing body validator still validates every canonical field.
            probe={k:v for k,v in payload.items() if k not in ('tools','tool_choice')}
            probe['messages']=[reply];validate_body(probe)
            stage='usage_settlement'
            self.ledger.settle(attempt,response.get('usage'))
            settled=True
            response['usage']={k:response['usage'][k] for k in ('prompt_tokens','completion_tokens','total_tokens')}
            identifiers=provider_identifiers(response,headers) or {}
            response.pop('id',None)
            stage='response_receipt'
            private_write(self.folder/(attempt+'.receipt.json'),encoded({'attempt_id':attempt,'status':'response_received',
                'body_sha256':digest,'usage':response['usage'],'finish_reason':response['choices'][0].get('finish_reason'),
                'provider_identifiers_sha256':identifiers or None,
                'response_sha256':hashlib.sha256(encoded(response)).hexdigest()}))
            stage='post_response_context'
            self._check_context()
            safe_headers={k:'sha256:'+v for k,v in identifiers.items()}
            return response,safe_headers
        except BaseException as exc:
            code=error_code(exc)
            if self.failure_code is None:self.failure_code=code
            try:
                if reserved and not settled:self.ledger.fail(attempt,str(code))
                else:self.ledger.stop(str(code))
            except BudgetError:pass
            try:
                private_write(self.folder/(attempt+'.failure.json'),encoded({
                    'schema':'w06-attempt-failure-1','attempt_id':attempt,'batch_id':self.permit['batch_id'],
                    'task_id':self.task['id'] if self.task else None,'code':code,
                    **failure_diagnostic(exc,stage), 'elapsed_ms':max(0,min(int((time.monotonic()-started)*1000),3_600_000)),
                    'request_evidence_saved':request_saved,'transport_invoked':transport_invoked,
                    'send_granted':send_granted,'response_parsed':response_parsed,
                    'ledger_reserved':reserved,'ledger_settled':settled,
                    'actual_provider_charge':'unknown','mode':self.transport.mode}))
            except Exception:
                self.diagnostic_failure_code='W06_FAILURE_DIAGNOSTIC_WRITE_FAILED'
            if diagnostic is not None:
                try:
                    private_write(self.folder/(attempt+'.response-failure.json'),encoded({
                        'schema':'w06-response-failure-1','attempt_id':attempt,'batch_id':self.permit['batch_id'],
                        'task_id':self.task['id'],'code':code,'stage':stage,
                        'reason':exc.reason if type(exc) is ResponseContractError else 'validation_or_evidence_failed',
                        'call_position':exc.position if type(exc) is ResponseContractError else None,
                        'ledger_settled':settled,**diagnostic}))
                except Exception:
                    # Evidence failures must not replace the original rejection or unlock the batch.
                    self.diagnostic_failure_code='W06_RESPONSE_DIAGNOSTIC_WRITE_FAILED'
            if isinstance(exc,BudgetError):raise ModelError(exc.code) from None
            raise

    def close(self):
        self.ledger.close()
        if type(self.transport) is DirectTransport:self.transport.clear_credential()
