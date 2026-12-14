"""Dynamic, read-only turns through the original ControlledModel boundary.

The new permit purpose never accepts or edits a seven-question batch. User text
is held only in memory here; turn records contain hashes, not raw free text.
"""
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from pathlib import Path
from threading import RLock
import fcntl,hashlib,json,os,re,sqlite3,time,uuid
from ..actions import ActionError
from .egress import (BINDINGS,ENDPOINT,MODEL,POLICY,encoded,plain_json,private_write,
                     require,sha,check_environment)
from .budget import BudgetLedger,RESERVE_MICRO_CNY

ACCOUNTS=('hq-ops-01','region-east-01','region-north-01','store-1203-01','store-9895-01','store-1004-01','exec-01')
PRIOR_IDS=('a314e259751a48adbaeb32488beed59b','bd50868073d749d294c84df09c2eb3ec','20323ec4836d4c15b98ccf1f21822d88','f6749bddaba640ff9c016bc1fb753701','b1778f643e07419ba4a5370f715e6997')
VERSION='w06-interactive-1'

def digest(value):return hashlib.sha256(encoded(value)).hexdigest()
def private_dir(path):
    p=Path(path);require(not p.is_symlink(),'W06_INTERACTION_PATH');p.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(p.stat().st_mode&0o077==0,'W06_INTERACTION_DIRECTORY_PRIVATE');return p.resolve()

def ledger_total(path,expected_id=None):
    path=Path(path);require(path.is_file() and not path.is_symlink(),'W06_INTERACTION_LEDGER_MISSING')
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        db.execute('pragma trusted_schema=OFF')
        meta=db.execute('select batch_id,cap_micro_cny,reserve_micro_cny,physical_requests from metadata').fetchall()
        rows=db.execute('select status,cost_micro_cny from attempts').fetchall()
    require(len(meta)==1 and meta[0][1:3]==(30_000_000,RESERVE_MICRO_CNY) and meta[0][3]==len(rows),'W06_INTERACTION_LEDGER_INVALID')
    if expected_id:require(meta[0][0]==expected_id,'W06_INTERACTION_LEDGER_INVALID')
    require(all(s in ('settled','unknown','pending') and (type(v) is int and v>=0 if s=='settled' else v is None) for s,v in rows),'W06_INTERACTION_LEDGER_INVALID')
    return {'spent_micro_cny':sum(v for s,v in rows if s=='settled'),
            'reserved_micro_cny':sum(RESERVE_MICRO_CNY for s,v in rows if s!='settled'),'requests':len(rows)}

def validate_prior(group):
    prior=group['prior'];require(isinstance(prior,list),'W06_INTERACTION_PRIOR_REQUIRED')
    independent=group.get('origin')=='separate_course_installation'
    require('origin' not in group or independent,'W06_INTERACTION_ORIGIN_INVALID')
    if independent:
        require(group['mode']=='live' and prior==[],'W06_INSTALLATION_PRIOR_MUST_BE_EMPTY')
    elif group['mode']=='live':require([r['batch_id'] for r in prior]==list(PRIOR_IDS),'W06_INTERACTION_PRIOR_REQUIRED')
    else:require(prior==[],'W06_RECORDING_PRIOR_MUST_BE_EMPTY')
    totals={'spent_micro_cny':0,'reserved_micro_cny':0,'requests':0}
    for item in prior:
        p=Path(item['ledger']);require(p.is_absolute() and sha(p)==item['sha256'],'W06_INTERACTION_PRIOR_CHANGED')
        require(not any(p.with_name(p.name+s).exists() for s in ('-wal','-journal')),'W06_INTERACTION_PRIOR_ACTIVE')
        total=ledger_total(p,item['batch_id']);require(total==item['totals'],'W06_INTERACTION_PRIOR_CHANGED')
        for k,v in total.items():totals[k]+=v
    if group['mode']=='live' and not independent:require(totals=={'spent_micro_cny':3554936,'reserved_micro_cny':4460000,'requests':72},'W06_INTERACTION_PRIOR_TOTAL')
    return totals

def open_budget_group(path,mode,prior):
    # Legacy author entry retains the exact prior-ledger requirement.
    desired={'version':VERSION,'mode':mode,'cap_micro_cny':30_000_000,'additional_budget_micro_cny':0,'prior':prior}
    return _open_budget_group(path,desired)

def open_installation_budget_group(path):
    # Explicit separate operator installation, never an automatic fallback for
    # missing author ledgers. Every later home joins this persistent pool.
    desired={'version':VERSION,'mode':'live','cap_micro_cny':30_000_000,
             'additional_budget_micro_cny':0,'prior':[], 'origin':'separate_course_installation'}
    return _open_budget_group(path,desired)

def _open_budget_group(path,desired):
    validate_prior(desired)
    root=private_dir(path);private_dir(root/'runs')
    with group_lock(root):
        p=root/'group.json'
        validate_prior(desired)
        if p.exists():
            require(plain_json(p)==desired and (root/'registry.sqlite').is_file() and not (root/'registry.sqlite').is_symlink(),'W06_INTERACTION_BUDGET_GROUP_CHANGED')
        else:
            registry=root/'registry.sqlite';private_write(registry,b'')
            with sqlite3.connect(registry) as db:db.execute('create table runs(batch_id text primary key,ledger text not null unique)')
            private_write(p,encoded(desired))
    return root

@contextmanager
def group_lock(root):
    p=Path(root)/'group.lock';require(not p.is_symlink(),'W06_INTERACTION_PATH')
    fd=os.open(p,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:fcntl.flock(fd,fcntl.LOCK_EX);yield
    finally:fcntl.flock(fd,fcntl.LOCK_UN);os.close(fd)

def group_total(root):
    root=Path(root);g=plain_json(root/'group.json');require(g['cap_micro_cny']==30_000_000 and g['additional_budget_micro_cny']==0,'W06_INTERACTION_BUDGET_GROUP_CHANGED')
    totals=validate_prior(g)
    registry=root/'registry.sqlite';require(registry.is_file() and not registry.is_symlink(),'W06_INTERACTION_REGISTRY_MISSING')
    with sqlite3.connect(registry.as_uri()+'?mode=ro',uri=True) as db:entries=db.execute('select batch_id,ledger from runs order by batch_id').fetchall()
    require({p.stem for p in (root/'runs').glob('*.json')}=={i for i,_ in entries},'W06_INTERACTION_REGISTRY_CHANGED')
    for batch,ledger in entries:
        p=root/'runs'/(batch+'.json');r=plain_json(p);require(p.stem==r['batch_id'] and r['ledger']==ledger and re.fullmatch('[a-f0-9]{32}',p.stem),'W06_INTERACTION_LEDGER_INVALID')
        values=ledger_total(Path(r['ledger']),r['batch_id'])
        for k,v in values.items():totals[k]+=v
    return {**totals,'cap_micro_cny':30_000_000,'remaining_micro_cny':30_000_000-totals['spent_micro_cny']-totals['reserved_micro_cny']}

class InteractionLedger:
    def __init__(self,inner,root,group_sha):self.inner=inner;self.root=Path(root);self.group_sha=group_sha
    def reserve(self,attempt,body_sha):
        with group_lock(self.root):
            require(sha(self.root/'group.json')==self.group_sha,'W06_INTERACTION_BUDGET_GROUP_CHANGED')
            total=group_total(self.root)
            require(total['remaining_micro_cny']>=RESERVE_MICRO_CNY,'W06_CUMULATIVE_BUDGET_EXHAUSTED')
            return self.inner.reserve(attempt,body_sha)
    def settle(self,*args):return self.inner.settle(*args)
    def fail(self,*args):return self.inner.fail(*args)
    def stop(self,*args):return self.inner.stop(*args)
    def snapshot(self):return self.inner.snapshot()
    def close(self):return self.inner.close()

def check_admission(value,home):
    root=Path(home).parents[1];manifest=plain_json(root/'source-manifest.json')
    require(isinstance(value,dict) and set(value)=={'checked_at','candidate_sha256','offline_evidence','offline_sha256','price_evidence','price_sha256','official_auth','direct_https','balance_available','model_available'},'W06_INTERACTION_ADMISSION_REQUIRED')
    checked=datetime.fromisoformat(value['checked_at']);age=(datetime.now(timezone.utc)-checked).total_seconds()
    require(checked.utcoffset() is not None and 0<=age<=7200,'W06_INTERACTION_ADMISSION_EXPIRED')
    require(value['candidate_sha256']==manifest['candidate_sha256'] and all(value[k] is True for k in ['official_auth','direct_https','balance_available','model_available']),'W06_INTERACTION_ADMISSION_REQUIRED')
    for key in ['offline','price']:require(sha(value[key+'_evidence'])==value[key+'_sha256'],'W06_INTERACTION_EVIDENCE_CHANGED')
    offline=plain_json(value['offline_evidence'])
    require(offline.get('schema')=='w06-interaction-offline-1' and offline.get('candidate_sha256')==manifest['candidate_sha256'] and offline.get('decision')=='passed','W06_INTERACTION_OFFLINE_REQUIRED')
    price=plain_json(value['price_evidence']);stamp=datetime.fromisoformat(price['checked_at'])
    require(price.get('source')=='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/' and price.get('model')==MODEL and price.get('input_cny_per_million')==2 and price.get('output_cny_per_million')==8 and price.get('context_window_tokens')==1048576 and 0<=(datetime.now(timezone.utc)-stamp).total_seconds()<=7200,'W06_INTERACTION_PRICE_RECHECK_REQUIRED')

def create_interactive_permit(home,mode,budget_root,*,admission=None):
    check_environment();home=Path(home).resolve(strict=True);group=plain_json(Path(budget_root)/'group.json')
    require(group['mode']==mode and mode in ('recording','live'),'W06_TRANSPORT_MODE_MISMATCH')
    validate_prior(group)
    if mode=='live':check_admission(admission,home)
    root=private_dir(home/'controlled');batch=uuid.uuid4().hex;folder=private_dir(root/batch);now=datetime.now(timezone.utc)
    p={'version':VERSION,'purpose':'natural_readonly_interaction','batch_id':batch,'mode':mode,'home':str(home),
       'policy':POLICY,'endpoint':ENDPOINT,'model':MODEL,'budget_cny':30,'dataset':'course_synthetic_w05_v6.1',
       'created_at':now.isoformat(),'valid_until':(now+timedelta(hours=2)).isoformat(),'run_deadline':(now+timedelta(hours=2)).isoformat(),
       'bindings':{n:sha(home/n) for n in BINDINGS},'accounts':list(ACCOUNTS),'budget_root':str(Path(budget_root).resolve()),'budget_group_sha256':sha(Path(budget_root)/'group.json'),'admission':admission}
    private_write(folder/'permit.json',encoded(p));ledger=BudgetLedger(folder/'budget.sqlite',batch,create=True);ledger.close()
    with group_lock(budget_root):
        private_write(Path(budget_root)/'runs'/(batch+'.json'),encoded({'batch_id':batch,'ledger':str(folder/'budget.sqlite')}))
        with sqlite3.connect(Path(budget_root)/'registry.sqlite') as db:db.execute('insert into runs values(?,?)',(batch,str(folder/'budget.sqlite')))
    return folder/'permit.json'

def check_permit(model):
    p=model.permit
    require(set(p)=={'version','purpose','batch_id','mode','home','policy','endpoint','model','budget_cny','dataset','created_at','valid_until','run_deadline','bindings','accounts','budget_root','budget_group_sha256','admission'},'W06_BATCH_INVALID')
    require(p['version']==VERSION and p['purpose']=='natural_readonly_interaction' and p['accounts']==list(ACCOUNTS) and p['policy']==POLICY and p['endpoint']==ENDPOINT and p['model']==MODEL and type(p['budget_cny']) is int and p['budget_cny']==30 and p['dataset']=='course_synthetic_w05_v6.1','W06_BATCH_INVALID')
    require(sha(model.permit_path)==model.permit_digest and not model.permit_path.is_symlink(),'W06_BATCH_CHANGED')
    require(model.folder==Path(p['home'])/'controlled'/p['batch_id'] and re.fullmatch('[a-f0-9]{32}',p['batch_id']),'W06_BATCH_PATH')
    start,end,deadline=[datetime.fromisoformat(p[k]) for k in ['created_at','valid_until','run_deadline']];now=datetime.now(timezone.utc)
    require(all(v.utcoffset() is not None for v in [start,end,deadline]) and start<=now<min(end,deadline) and 0<(end-start).total_seconds()<=7200 and 0<(deadline-start).total_seconds()<=7200 and time.monotonic()<model.monotonic_deadline,'W06_BATCH_EXPIRED')
    require(set(p['bindings'])==set(BINDINGS) and all(sha(Path(p['home'])/n)==h for n,h in p['bindings'].items()),'W06_BATCH_BINDING_CHANGED')
    require(not (Path(p['home'])/'w06-retired.json').exists(),'W06_HOME_RETIRED_NEW_HOME_REQUIRED')
    require(sha(Path(p['budget_root'])/'group.json')==p['budget_group_sha256'],'W06_INTERACTION_BUDGET_GROUP_CHANGED')
    require(plain_json(Path(p['budget_root'])/'group.json')['mode']==p['mode'],'W06_TRANSPORT_MODE_MISMATCH')
    registration=plain_json(Path(p['budget_root'])/'runs'/(p['batch_id']+'.json'))
    require(registration=={'batch_id':p['batch_id'],'ledger':str(model.folder/'budget.sqlite')},'W06_INTERACTION_REGISTRY_CHANGED')
    require(not model.ledger.snapshot()['stopped'],'W06_BATCH_STOPPED')
    if p['mode']=='live':check_admission(p['admission'],p['home'])

def begin_turn(model,text,session,account_id,time_choice=None):
    model._check_permit();require(model.interactive and model.task is None,'W06_INTERACTION_TURN_ACTIVE')
    require(account_id in model.permit['accounts'] and re.fullmatch('[a-zA-Z0-9_-]{1,80}',session),'W06_TASK_NOT_ALLOWED')
    require((isinstance(text,str) and bool(text.strip()) and len(text)<=6000 and time_choice is None) or (text is None and isinstance(time_choice,dict) and set(time_choice)=={'id','token'}),'W06_TASK_NOT_ALLOWED')
    task={'id':'turn-'+uuid.uuid4().hex,'text':text,'account_id':account_id,'session_id':session,'time_choice':time_choice}
    private_write(model.folder/(task['id']+'.turn.json'),encoded({'task_id':task['id'],'account_id':account_id,'session_sha256':digest(session),'input_sha256':digest({'text':text,'time_choice':time_choice}),'permit_sha256':model.permit_digest}))
    model.task=task

def fail_turn(model,code):
    if model.task:
        private_write(model.folder/(model.task['id']+'.turn-failure.json'),encoded({'task_id':model.task['id'],'code':code if re.fullmatch('[A-Z][A-Z0-9_]{0,99}',code) else 'W06_INTERACTION_FAILED','permit_sha256':model.permit_digest}))
        model.task=None

class InteractiveApplication:
    interactive_mode=True
    """Web-facing coordinator; identity is still resolved by SecureMemberAgent."""
    def __init__(self,agent,model):
        require(model.interactive,'W06_INTERACTION_PERMIT_REQUIRED');self.agent=agent;self.model=model
        self.member_service=agent.member_service;self.customer_label=agent.customer_label;self.lock=RLock()
    def accounts_public(self):return self.agent.accounts_public()
    def check_response(self,*args):return self.agent.check_response(*args)
    def run(self,text=None,session=None,action_mode=False,resume=None,time_choice=None,identity=None):
        require(action_mode is False and resume is None,'W06_READ_ONLY')
        with self.lock:
            self.agent.member_service.identity(identity);session=session or uuid.uuid4().hex
            begin_turn(self.model,text,session,identity,time_choice)
            try:return self.agent.run(text,session,False,None,time_choice,identity)
            except BaseException as exc:fail_turn(self.model,getattr(exc,'code','W06_INTERACTION_FAILED'));raise
    def runtime_public(self):
        return {'mode':self.model.permit['mode'],'model':MODEL,'candidate':plain_json(Path(self.agent.home).parents[1]/'source-manifest.json')['candidate_version'],'read_only':True,'reference_date':'2026-09-01','budget':group_total(self.model.permit['budget_root'])}
    def close(self):
        try:self.agent.close()
        finally:
            self.model.ledger.stop('INTERACTIVE_SERVER_CLOSED');self.model.close()
