"""Interactive synthetic adoption using the existing W05 implementation and CLI."""
from pathlib import Path
import json, importlib.util, subprocess, sys, uuid, copy, threading
from data import ROOT,APP
STEPS=['prepare','stage','execute','reconcile','activate','close','reopen']
LABELS=['准备合成数据与核验证据','暂存更正包','准备并绑定新批次','独立预期对账','启用本练习批次','关闭已解决问题','发现新冲突并重开']
LOCK=threading.Lock()
def load(name,path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def write(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(x,ensure_ascii=False,indent=2));tmp.replace(p)
class Lab:
    def __init__(self,work): self.work=Path(work);self.path=self.work/'lab-status.json'
    def status(self):
        if not self.path.exists(): return {'state':'new','completed':[],'busy':False,'synthetic':True,'steps':LABELS}
        return json.loads(self.path.read_text())
    def recover(self):
        s=self.status()
        if s.get('busy'):s.update(busy=False,state='interrupted',error='服务中断，请新建练习。');write(self.path,s)
    def start(self,reset=False):
        with LOCK:
            s=self.status()
            if s['busy']: raise ValueError('合成练习正在执行')
            if reset:
                s={'id':str(uuid.uuid4()),'state':'new','completed':[],'busy':False,'synthetic':True,'steps':LABELS}
            if s['state'] in ['failed','interrupted']:raise ValueError('请新建练习后再运行')
            if len(s['completed'])>=len(STEPS):raise ValueError('练习已完成，可新建练习重做')
            if 'id' not in s:s['id']=str(uuid.uuid4())
            s.update(busy=True,current=LABELS[len(s['completed'])]);write(self.path,s)
            threading.Thread(target=self.perform,args=(s,),daemon=True).start()
            return s
    def perform(self,s):
        directory=self.work/'labs'/s['id'];directory.mkdir(parents=True,exist_ok=True)
        sys.path.insert(0,str(ROOT/'platform'))
        try:
            fixture=load('console_synthetic_fixture',ROOT/'tests/w05/adoption_fixture.py')
            adoption=load('console_synthetic_adoption',ROOT/'customer/w05/transaction_adoption.py')
            step=STEPS[len(s['completed'])]
            def command(label,args):
                with (directory/(label+'.log')).open('w') as f:
                    p=subprocess.run([sys.executable,str(ROOT/'tools/w05.py'),*args],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,timeout=1200)
                if p.returncode:raise ValueError('NATIVE_'+label.upper()+'_FAILED')
            if step=='prepare':
                f=fixture.make(directory/'fixture');prepared=directory/'base-prepared';home=directory/'base-home'
                command('prepare',['prepare','--input',str(f['root']/'prepare-request.json'),'--output',str(prepared)])
                f['prepared']=prepared
                write(directory/'bind-request.json',{'prepared':str(prepared),'home':str(home),'customer_code':f['request']['code']})
                command('bind',['bind','--input',str(directory/'bind-request.json'),'--output',str(directory/'bind-result.json')])
                args=fixture.package(f);args['base']['binding']=str(home/'member-binding.json')
                query={'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'dormant_days':60,'channel':'telephone'}
                def entry(net,last,disposition):return {'net_sales_cents':net,'last_effective_purchase':last,'disposition':disposition}
                before={'accepted_orders':3,'quarantined_orders':2,'paid_cents':950000,'net_paid_cents':950000,'by_source':{'CRM:SYN-A':entry(400000,'2026-05-01','pending'),'CRM:SYN-B':entry(150000,'2026-06-01','outside_conditions'),'CRM:SYN-C':entry(400000,'2026-05-01','candidate')},'partitions':{'candidate':[['CRM:SYN-C']],'pending':[['CRM:SYN-A']],'not_recommended':[]},'unassigned_batch_gaps':1}
                after=copy.deepcopy(before);after.update(accepted_orders=4,quarantined_orders=1,paid_cents=960000,net_paid_cents=958000);after['by_source']['CRM:SYN-A']=entry(408000,'2026-08-31','outside_conditions');after['partitions']['pending']=[]
                write(directory/'expected.json',{'kind':'synthetic_independent_expected','query':query,'expected':{'before':before,'after':after}})
                args['expectation']=str(directory/'expected.json');write(directory/'stage-request.json',args)
                s['expected']={'before':before,'after':after}
            else:
                runpath=directory/'adoption'
                if step=='stage':run=adoption.AdoptionRun.create(**json.loads((directory/'stage-request.json').read_text()),output=runpath)
                else:run=adoption.AdoptionRun(runpath)
                if step=='execute':run.execute()
                if step=='reconcile':
                    report=run.reconcile();s['reconciliation']=report
                    if not report['passed']:raise ValueError('RECONCILIATION_FAILED')
                if step in ['activate','close','reopen']:
                    state=run.status();proof=directory/'fixture/package-SYNTHETIC.txt'
                    from fde_product.w05.records import sha
                    review={'event_id':'SYN-'+step,'run_id':state['run_id'],'reviewer':'synthetic-demo-reviewer','reviewed_at':'2026-09-01','reason':'合成练习的演示复核，不代表业务核验。','basis_location':str(proof),'basis_sha256':sha(proof),'decision':'approve','all_required_differences_explained':True,'all_gaps_resolved':True}
                    if step=='activate':run.activate(review)
                    else:getattr(run,step)('SYN-TXN-001',review)
                    if step=='reopen':
                        try:run.call('member_cohort',json.loads((directory/'expected.json').read_text())['query'])
                        except ValueError as e:
                            if str(e)!='ACTIVE_RUN_REQUIRED':raise
                            s['reopened_query_blocked']=True
                        else:raise ValueError('REOPEN_DID_NOT_BLOCK_QUERY')
                state=run.status();s['run_status']={k:state.get(k) for k in ['run_id','state','active','suspended','cases']}
            s['completed'].append(step);s.update(busy=False,state='done' if step=='reopen' else step,error=None,directory=str(directory),real_cases_changed=0)
        except Exception as e:s.update(busy=False,state='failed',error=str(e) if isinstance(e,ValueError) else type(e).__name__)
        write(self.path,s)
