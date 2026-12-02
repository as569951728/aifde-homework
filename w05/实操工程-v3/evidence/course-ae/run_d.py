"""Real course D: isolated code change, native prepare/bind and direct evidence."""
from pathlib import Path
import json,sys,shutil,subprocess,hashlib
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.runtime import MemberService
read=lambda p:json.loads(p.read_text())
def save(p,d):
 if p.exists():raise ValueError('NEW_OUTPUT_REQUIRED:'+str(p))
 p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
out=HERE/'D-run01';out.mkdir(exist_ok=False)
code=out/'customer/w05';shutil.copytree(ROOT/'customer/w05',code,ignore=shutil.ignore_patterns('__pycache__'))
solution=code/'solution.py';text=solution.read_text();old="'display_name': names[0] if len(names) == 1 else None";assert text.count(old)==1
solution.write_text(text.replace(old,"'display_name': names[0] if len(names) == 1 else '来源姓名冲突（未统一）' if len(names)>1 else None"))
original_hash=sha(ROOT/'customer/w05/solution.py')
request=read(ROOT/'setup/20261201-service-integration/prepare-request.json');request['code']=str(solution.relative_to(ROOT));save(out/'prepare.json',request)
prepared=out/'prepared';home=out/'home'
def run(args,name):
 with (out/(name+'.log')).open('w') as f:r=subprocess.run([sys.executable,'tools/w05.py',*args],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
 print(name,r.returncode,flush=True)
 if r.returncode:raise RuntimeError(name+' failed; retained log')
run(['prepare','--input',str(out/'prepare.json'),'--output',str(prepared)],'prepare')
save(out/'bind.json',{'prepared':str(prepared.relative_to(ROOT)),'home':str(home.relative_to(ROOT)),'customer_code':str(solution.relative_to(ROOT))})
run(['bind','--input',str(out/'bind.json'),'--output',str(out/'bind-result.json')],'bind')
oldprep=ROOT/'artifacts/w05/service-integration-20261201-run01';oldsvc=MemberService(ROOT/'work/home-w05-course-ae-20261202-run01/member-binding.json');newsvc=MemberService(home/'member-binding.json')
q=read(HERE/'requests/A2-detail.json');before=oldsvc.call(q['name'],q['args']);after=newsvc.call(q['name'],q['args']);save(out/'before.json',before);save(out/'after.json',after)
expected=read(HERE/'D-expectation-before-run.json');checks={}
checks['before_null_not_missing_source_names']=before['attributes']['display_name'] is None and len(before['attributes']['conflicts']['name'])==2
checks['new_conflict_label_consumed_by_runtime']=after['attributes']['display_name']==expected['after_display_name']
checks['source_values_and_conflicts_preserved']=all(before['attributes'][k]==after['attributes'][k] for k in ['names','conflicts','source_ids','sources'])
for f in ['state/mapping.json','state/sources.jsonl','state/policies.jsonl','cleaned/orders.csv','state/order_sources.csv']:
 checks['unchanged:'+f]=sha(oldprep/f)==sha(prepared/f)
checks['financial_reconciliation_unchanged']=read(oldprep/'reconciliation.json')['orders']==read(prepared/'reconciliation.json')['orders']
checks['formal_customer_code_unchanged']=sha(ROOT/'customer/w05/solution.py')==original_hash
save(out/'validation.json',{'success':all(checks.values()),'checks':checks,'formal_rule_change':False,'original_solution_sha256':original_hash})
print(json.dumps(checks,ensure_ascii=False),flush=True)
if not all(checks.values()):raise RuntimeError('D comparison failed')
