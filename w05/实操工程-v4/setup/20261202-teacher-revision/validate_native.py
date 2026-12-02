"""Verify the new implementation against frozen pre-fix, independent expectations."""
from pathlib import Path
import hashlib,json,sys
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.runtime import MemberService
from fde_product.w05.versioning import verify_inputs
from fde_product.metrics.engine import query_worker
read=lambda p:json.loads(p.read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
P=ROOT/'work/prepared-v4';H=ROOT/'work/home-v4'
expected=read(ROOT/'setup/20261202-gap-fixes-acceptance/expected-before-fix.json');checks={}
def ck(name,value):
 checks[name]=bool(value)
 if not value:print('FAIL',name,flush=True)
def save(name,value):
 p=HERE/name
 if p.exists():raise ValueError('NEW_OUTPUT_REQUIRED:'+str(p))
 p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
ck('native_project_valid',read(P/'project/validation.json')['passed'])
for name,digest in expected['state_files'].items():ck('state_unchanged:'+name,sha(P/'state'/name)==digest)
ck('reconciliation_unchanged',read(P/'reconciliation.json')==expected['reconciliation'])
inputs=verify_inputs(P);binding=read(H/'member-binding.json')
ck('new_runtime_inputs_only',all((P/n).resolve().is_relative_to(ROOT) for n in inputs['files']))
ck('new_runtime_binding_only',all((H/n).resolve().is_relative_to(ROOT) for n in binding['module_dependencies']))
ck('binding_hashes',all(sha((H/n).resolve())==v for n,v in binding['module_dependencies'].items()))
ck('new_raw_path',read(P/'state/manifest.json')['raw_path']==str(ROOT/'data/w05-v2'))
service=MemberService(H/'member-binding.json')
fields={'member_cohort':['member_ids','unknown_members','blocked_members','registration_unknown_members','condition_hit_member_ids','review_totals','query','actual_contact_authorized'], 'get_member':['attributes','policy','last_effective_purchase','actual_contact_authorized','recommendation_allowed'], 'member_relations':['accounts','registered_stores','orders','cards','coverage','page']}
for request in sorted((ROOT/'evidence/course-ae/requests').glob('*.json')):
 q=read(request);actual=service.call(q['name'],q['args']);old=read(ROOT/'evidence/course-ae/direct'/request.name)
 save('direct/'+request.name,actual);ck(request.stem+':status',actual['status']==old['status'])
 for field in fields[q['name']]:ck(request.stem+':'+field,actual.get(field)==old.get(field))
 if q['name']=='member_cohort':
  ck(request.stem+':page_semantics',{k:v for k,v in actual['page'].items() if k!='snapshot_token'}=={k:v for k,v in old['page'].items() if k!='snapshot_token'})
  ck(request.stem+':new_snapshot',len(actual['page']['snapshot_token'])==64 and actual['page']['snapshot_token']!=old['page']['snapshot_token'])
 print('direct',request.stem,actual['status'],flush=True)
query=read(ROOT/'evidence/course-ae/requests/B-1203.json')['args'];query['store_id']=None
actual=service.call('member_cohort',query);save('direct/main.json',actual)
for name,value in expected['expected_main_partitions'].items():ck('main:'+name,actual['review_totals']['unassigned_batch_gap_orders' if name=='unassigned_gap_orders' else name]==value)
for metric in ['net_sales_cents','buyer_count']:
 actual=query_worker(P/'project',{'metrics':[metric],'start':'2025-09-01','end':'2026-09-01','group_by':[],'filters':[]})
 save('direct/metric-'+metric+'.json',actual);ck('metric:'+metric,actual.get('status')=='ok' and actual.get('rows')==[[expected['course_expected'][metric]]])
result={'success':all(checks.values()),'checks':checks,'failed':[k for k,v in checks.items() if not v],'prepared_inputs':len(inputs['files']),'binding_dependencies':len(binding['module_dependencies']),'runtime':str(ROOT),'new_prepare_and_binding':True,'dependencies_reused':True,'formal_acceptance':False}
save('native-validation.json',result);print(json.dumps({k:v for k,v in result.items() if k!='checks'},ensure_ascii=False));sys.exit(not result['success'])
