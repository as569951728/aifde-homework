"""Persistent local demonstration runs and manual reviews, never business decisions."""
import sqlite3, json, uuid, hashlib, re
from datetime import datetime, timezone
from data import catalog, issues

def now(): return datetime.now(timezone.utc).isoformat()
def dump(x): return json.dumps(x,ensure_ascii=False)
def classify_run(r):
    """Keep the original model response; distinguish transport failure from data gaps.

    Also normalizes old rows on read without rewriting historical evidence.
    """
    response=r.get('response') or {}
    result=response.get('result') or {}
    # Business 'incomplete' / 'refused' may be the correct grounded answer.
    # A fallback generated after validation failure is never acceptance evidence.
    valid=(isinstance(result,dict) and result.get('validation_passed') is True
           and result.get('validation_code')=='GROUNDED' and 'model_claim' not in result
           and response.get('status') in ['completed','incomplete','refused']
           and result.get('status') in ['completed','incomplete','refused'])
    r={**r,'acceptance_eligible':bool(r['state']=='completed' and valid and r.get('original_prompt'))}
    code=result.get('summary','')
    if r['state']=='completed' and isinstance(code,str) and re.fullmatch(r'MODEL_[A-Z0-9_]+',code):
        r={**r,'state':'failed','error_code':code}
        if code in ['MODEL_NETWORK_ERROR','MODEL_TIMEOUT','MODEL_TURN_TIMEOUT']:
            r['error']='DeepSeek 连接失败或请求超时（'+code+'）。本次没有形成可验收结果。请先重试；若持续失败，请在启动终端运行 ./start.command --restart，刷新页面后重跑。原始记录已保留。'
        else:
            r['error']='DeepSeek 调用未完成（'+code+'），本次不能记录通过。请检查模型配置后重跑；原始记录已保留。'
    elif r['state']=='completed' and not valid:
        r={**r,'state':'failed','acceptance_eligible':False,
           'error_code':result.get('validation_code') or 'VALIDATION_MISSING',
           'error':'本次答案未通过依据与格式校验，不能记录通过。原始答复及拦截原因已保留，请检查后重跑。'}
    return r
class Store:
    def __init__(self,path):
        self.path=str(path)
        with self.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, token TEXT UNIQUE, payload TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
    def db(self): return sqlite3.connect(self.path,timeout=10)
    def recover(self):
        for r in self.list_runs():
            if r['state'] in ['queued','running']: self.fail(r['id'],'进程中断，请重新运行；没有形成完整结果。','interrupted')
    def list_runs(self):
        with self.db() as c: return [classify_run(json.loads(x[0])) for x in c.execute('SELECT payload FROM runs ORDER BY rowid DESC LIMIT 200')]
    def get(self,id):
        with self.db() as c: row=c.execute('SELECT payload FROM runs WHERE id=?',(id,)).fetchone()
        if not row: raise ValueError('运行记录不存在')
        return classify_run(json.loads(row[0]))
    def update(self,r):
        with self.db() as c: c.execute('UPDATE runs SET payload=? WHERE id=?',(dump(r),r['id']))
        return r
    def create_run(self,case_id,text,token,parent=None):
        cases={x['id']:x for x in catalog()}
        if case_id not in cases or not isinstance(text,str) or not 1<=len(text.strip())<=6000: raise ValueError('案例或问题无效（问题最多 6000 字）')
        if not isinstance(token,str) or not 1<=len(token)<=100: raise ValueError('请求编号无效')
        fingerprint=hashlib.sha256(dump([case_id,text,parent]).encode()).hexdigest()
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT payload FROM runs WHERE token=?',(token,)).fetchone()
            if old:
                old=json.loads(old[0])
                if old['fingerprint']!=fingerprint: raise ValueError('同一请求编号不能更换内容')
                return old
            if any(json.loads(x[0])['state'] in ['running','queued'] for x in c.execute('SELECT payload FROM runs')): raise ValueError('已有任务正在运行，请等待完成后继续')
            session=None
            if case_id=='A2':
                p=self.get(parent) if parent else None
                if not p or p['case_id']!='A1' or not p['original_prompt'] or p['state']!='completed' or not p.get('response',{}).get('session_id'): raise ValueError('A2 需要先完成 A1 原题，并选择它的运行记录')
                session=p['response']['session_id']
            elif parent: raise ValueError('只有 A2 可以沿用 A1 会话')
            r={'id':str(uuid.uuid4()),'case_id':case_id,'prompt':text,'original_prompt':text==cases[case_id]['prompt'],'fingerprint':fingerprint,'state':'queued','created_at':now(),'session_id':session,'parent_id':parent,'response':None,'error':None,'business_signoff':False}
            c.execute('INSERT INTO runs VALUES(?,?,?)',(r['id'],token,dump(r)))
        return r
    def finish(self,id,result):
        r=self.get(id);r.update(state='completed',response=result,finished_at=now());return self.update(classify_run(r))
    def fail(self,id,error,state='failed'):
        r=self.get(id);r.update(state=state,error=error,finished_at=now());return self.update(r)
    def records(self,table):
        if table not in ['reviews','drafts']: raise ValueError('记录类型无效')
        with self.db() as c:return [json.loads(x[0]) for x in c.execute(f'SELECT payload FROM {table} ORDER BY rowid DESC')]
    def review(self,run_id,decision,reviewer,note,checked):
        r=self.get(run_id);case=next(x for x in catalog() if x['id']==r['case_id'])
        if decision not in ['通过','不通过','待确认'] or not isinstance(reviewer,str) or not reviewer.strip() or not isinstance(note,str) or len(note)>4000 or len(reviewer)>100: raise ValueError('请填写有效的验收人、结论和备注')
        if not isinstance(checked,list) or any(type(i)!=int or i<0 or i>=len(case['expected']) for i in checked): raise ValueError('核对项目无效')
        if r['state'] in ['running','queued']: raise ValueError('请等待实际运行结果后记录验收')
        if decision=='通过':
            if not r.get('acceptance_eligible'): raise ValueError('只有原题且通过 GROUNDED 校验的实际答案才能记录通过')
            response=r.get('response') or {}; result=response.get('result') or {}
            if r['state']!='completed' or response.get('status') in ['error','failed'] or result.get('status') in ['error','failed'] or not result: raise ValueError('运行失败或没有结果不能记录通过')
            if not r['original_prompt']: raise ValueError('修改后的问题不能使用原题预期验收为通过；请恢复原题重跑')
            if set(checked)!=set(range(len(case['expected']))): raise ValueError('请逐项核对预期答案后再记录通过')
        v={'id':str(uuid.uuid4()),'run_id':run_id,'case_id':r['case_id'],'decision':decision,'reviewer':reviewer.strip(),'note':note,'checked':checked,'created_at':now(),'scope':'个人试用验收','business_signoff':False,'response_sha256':hashlib.sha256(dump(r.get('response')).encode()).hexdigest()}
        with self.db() as c:c.execute('INSERT INTO reviews VALUES(?,?)',(v['id'],dump(v)))
        return v
    def draft(self,body):
        if body.get('issue_id') not in {x['id'] for x in issues()}: raise ValueError('问题编号无效')
        for k in ['evidence_location','provided_by','version','note']:
            if not isinstance(body.get(k),str) or not body[k].strip() or len(body[k])>2000: raise ValueError('请完整填写凭据位置、提交人、版本和说明')
        v={k:body[k].strip() for k in ['issue_id','evidence_location','provided_by','version','note']}
        v.update(id=str(uuid.uuid4()),created_at=now(),state='draft_pending_review',adopted=False,business_confirmed=False)
        with self.db() as c:c.execute('INSERT INTO drafts VALUES(?,?)',(v['id'],dump(v)))
        return v
