"""Adopt reviewed CRM excess-refund corrections into new immutable W05 inputs.

Identity/channel/source-account evidence is deliberately not translated by this
transaction adapter. Old batches and bindings are never overwritten. Activation
selects this run's separate binding; it does not mutate a source business system.
"""
from pathlib import Path
from datetime import datetime,date,timezone
from contextlib import contextmanager
import copy,csv,fcntl,hashlib,importlib.util,json,os,shutil,subprocess,sys,tempfile
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.records import read_json,read_csv,write_csv,sha,dump
from fde_product.w05.versioning import verify_inputs
from fde_product.w05.prepare import cents,date_value,norm

def digest(v):return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
def timestamp():return datetime.now(timezone.utc).isoformat()
def atomic(path,value):
 fd,tmp=tempfile.mkstemp(prefix='state-',dir=path.parent)
 try:
  with os.fdopen(fd,'w') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
  os.replace(tmp,path)
 finally:Path(tmp).unlink(missing_ok=True)
def snapshot(prepared):
 prepared=Path(prepared);verify_inputs(prepared)
 return digest({'inputs':sha(prepared/'prepared-inputs.json'),'state':sha(prepared/'state/manifest.json'),'dataset':sha(prepared/'project/dataset.json')})
def inbox_class():
 p=Path(__file__).with_name('evidence_import.py');s=importlib.util.spec_from_file_location('adoption_inbox_'+sha(p),p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m.EvidenceInbox

def verified_package(package,inbox):
 package=Path(package);plan=read_json(package/'manifest.json')
 for r in plan.get('records',[]):
  p=(package/r['evidence_archive']).resolve()
  if package.resolve() not in p.parents or sha(p)!=r['evidence_sha256']:raise ValueError('PACKAGE_EVIDENCE_CHANGED')
 for event in plan.get('review_events',[]):
  p=(package/event['basis_file']).resolve()
  if package.resolve() not in p.parents or sha(p)!=event['request']['basis_sha256']:raise ValueError('PACKAGE_EVIDENCE_CHANGED')
 with tempfile.TemporaryDirectory(prefix='verify-proposed-plan-') as tmp:
  fresh=inbox_class()(inbox).plan([[r['record_id'],r['record_version']] for r in plan['records']],Path(tmp)/'plan')
 if plan!=fresh:raise ValueError('PACKAGE_NOT_CURRENT_VERIFIED_PLAN')
 return plan

def normalized_order(r):
 return {'order_id':r['ord_no'],'member_id':r['hy_id'],'store_id':norm(r['shop_cd']),'ordered_at':date_value(r['ord_tm']),
 'status':{'已取消':'cancelled','已支付':'paid','已完成':'paid','部分退款':'paid','全额退款':'paid'}[r['ord_stat']],
 'gross_cents':cents(r['amt_total']),'paid_cents':cents(r['amt_pay']),'refund_cents':cents(r['amt_rfd']),'quantity':int(r['qty']),'channel':r['ch']}

class AdoptionRun:
 @classmethod
 def create(cls,package,inbox,base,expectation,output):
  package,inbox,output=map(lambda x:Path(x).resolve(),(package,inbox,output));base=copy.deepcopy(base)
  for k in ['raw','w04_cleaned','library','code','prepared','binding']:base[k]=str(Path(base[k]).resolve())
  base['service_inputs']={k:str(Path(v).resolve()) for k,v in base['service_inputs'].items()}
  expectation=Path(expectation).resolve();expected=read_json(expectation)
  if not {'query','expected'}<=set(expected) or set(expected['expected'])!={'before','after'}:raise ValueError('INDEPENDENT_EXPECTATION_REQUIRED')
  plan=verified_package(package,inbox);version=snapshot(base['prepared'])
  if plan['base_snapshot']!=version:raise ValueError('BASE_SNAPSHOT_MISMATCH')
  run_id=digest({'plan':sha(package/'manifest.json'),'base':base,'expectation':sha(expectation)})
  if output.exists():
   if not (output/'run.json').is_file() or read_json(output/'run.json')['run_id']!=run_id:raise ValueError('OUTPUT_CONFLICT')
   existing=cls(output);existing.check_inputs();return existing
  raw=Path(base['raw']);clean=Path(base['w04_cleaned']);rm=read_json(raw/'manifest.json');cm=read_json(clean/'manifest.json')
  for n,h in rm['sha256'].items():
   if sha(raw/n)!=h:raise ValueError('SOURCE_MANIFEST_MISMATCH')
  for n,h in cm['sha256'].items():
   if sha(clean/n)!=h:raise ValueError('CLEAN_MANIFEST_MISMATCH')
  # Every supplied base file must belong to the frozen prepared version.
  parent=Path(base['prepared']);bound={(parent/n).resolve():h for n,h in read_json(parent/'prepared-inputs.json')['files'].items()}
  for folder in [raw,clean,Path(base['library']),Path(base['code']).parent]:
   for p in folder.rglob('*'):
    if p.is_file() and '__pycache__' not in p.parts and p.suffix in ['.py','.json','.yaml','.yml','.sql','.csv','.md','.txt']:
     if bound.get(p.resolve())!=sha(p):raise ValueError('BASE_INPUT_NOT_IN_PREPARED_VERSION')
  for p in base['service_inputs'].values():
   if bound.get(Path(p).resolve())!=sha(p):raise ValueError('BASE_INPUT_NOT_IN_PREPARED_VERSION')
  accounts={'CRM:'+r['hy_id'] for r in read_csv(raw/'crm_member_export.csv')};orders=read_csv(raw/'crm_order_export.csv');accepted=read_csv(clean/'orders.csv');qrows=read_json(base['service_inputs']['quarantine']);cases=read_json(base['service_inputs']['case_register']);case_by={x['id']:x for x in cases['technical']}
  all_ids=[r['ord_no'] for r in orders];changes=[];selected=set();ref=date.fromisoformat(plan['reference_date']);registry=inbox_class()(inbox).issues
  for material in plan['records']:
   if material['record_type']!='transaction_correction':raise ValueError('UNSUPPORTED_ADOPTION_TYPE')
   values=material.get('proposed_values',{})
   if set(values)!={'paid_cents','refund_cents'} or any(type(v)is not int or v<0 for v in values.values()):raise ValueError('MONEY_FIELDS_ONLY')
   if values['refund_cents']>values['paid_cents']:raise ValueError('CORRECTION_STILL_INVALID')
   if date.fromisoformat(material['confirmed_at'][:10])>ref:raise ValueError('CONFIRMATION_AFTER_REFERENCE')
   issue=material['issue_id'];case=case_by.get(issue);reg=registry[issue]
   if not case or reg.get('original_payload')!=case:raise ValueError('CASE_REGISTER_MISMATCH')
   sid=case['source_id'];oid=case['order_id']
   if sid not in accounts:raise ValueError('SOURCE_ACCOUNT_MISSING')
   if case['source_file']!='crm_order_export.csv' or not oid.startswith('CRM:'):raise ValueError('CRM_CORRECTIONS_ONLY')
   n=case['source_row'];original=orders[n-1]
   if original!=case['raw'] or oid!='CRM:'+original['ord_no'] or sid!='CRM:'+original['hy_id']:raise ValueError('ORIGINAL_ROW_MISMATCH')
   if all_ids.count(original['ord_no'])!=1:raise ValueError('DUPLICATE_SOURCE_ORDER_REQUIRES_REVIEW')
   if material['replaces_record_id']!=oid or material['replaces_version']!=reg['original_sha256']:raise ValueError('EXPLICIT_ORIGINAL_REPLACEMENT_REQUIRED')
   matches=[q for q in qrows if q['source_file']==case['source_file'] and q['source_row']==n]
   if len(matches)!=1 or matches[0]['reason']!='REFUND_EXCEEDS_PAID' or matches[0]['raw']!=original:raise ValueError('EXCESS_REFUND_QUARANTINE_REQUIRED')
   if any(x['order_id']==original['ord_no'] for x in accepted) or oid in selected:raise ValueError('TARGET_ALREADY_ACCEPTED_OR_DUPLICATE')
   after={**original,'amt_pay':f"{values['paid_cents']//100}.{values['paid_cents']%100:02d}",'amt_rfd':f"{values['refund_cents']//100}.{values['refund_cents']%100:02d}"};new=normalized_order(after)
   changes.append({'issue_id':issue,'order_id':oid,'source_id':sid,'source_file':case['source_file'],'source_row':n,'before':original,'after':after,'normalized':new,'record_id':material['record_id'],'record_version':material['record_version']});selected.add(oid)
  if not changes:raise ValueError('NO_CHANGES')
  output.mkdir(parents=True,exist_ok=False)
  try:
   inp=output/'inputs';inp.mkdir();shutil.copytree(raw,inp/'raw');shutil.copytree(clean,inp/'cleaned');shutil.copytree(base['library'],inp/'library');shutil.copytree(Path(base['code']).parent,inp/'code',ignore=shutil.ignore_patterns('__pycache__'));shutil.copytree(package,output/'package');shutil.copy2(expectation,output/'expected.json')
   changed_orders=copy.deepcopy(orders)
   for change in changes:changed_orders[change['source_row']-1]=change['after'];accepted.append(change['normalized'])
   write_csv(inp/'raw/crm_order_export.csv',changed_orders,list(orders[0]));write_csv(inp/'cleaned/orders.csv',accepted,list(accepted[0]))
   remaining=[q for q in qrows if q['order_id'] not in selected];dump(inp/'quarantine.json',remaining);dump(inp/'cases.json',cases)
   qcsv=read_csv(clean/'quarantine.csv');positions={(c['source_file'],str(c['source_row'])) for c in changes};kept=[q for q in qcsv if not(q['record_type']=='order' and (q['source_file'],q['source_row']) in positions)]
   if len(qcsv)-len(kept)!=len(changes):raise ValueError('QUARANTINE_LEDGER_MISMATCH')
   write_csv(inp/'cleaned/quarantine.csv',kept,['record_type','source_file','source_row','reason_code','raw_json'])
   parent_meta={'base_snapshot':version,'package_sha256':sha(package/'manifest.json'),'run_id':run_id,'source_manifest_sha256':sha(raw/'manifest.json'),'meaning':'Versioned derived input; original source files retained, no source-system write.'}
   rm=copy.deepcopy(rm);rm['derived_from']=parent_meta;rm['id']=rm['id']+'-adopt-'+run_id[:12];rm['sha256']['crm_order_export.csv']=sha(inp/'raw/crm_order_export.csv');rm['base']['id']=rm['base']['id']+'-adopt-'+run_id[:12];rm['base']['sha256']['crm_order_export.csv']=rm['sha256']['crm_order_export.csv'];dump(inp/'raw/manifest.json',rm)
   cm=copy.deepcopy(cm);cm['id']=rm['base']['id'];cm['source_sha256']=rm['base']['sha256'];cm['counts']['orders']=len(accepted);cm['counts']['quarantine']=len(kept);cm['record_counts']['order']['accepted']=len(accepted);cm['record_counts']['order']['quarantined']-=len(changes);cm['coverage_notes']['quarantined']['order']-=len(changes);cm['adaptation']=parent_meta;cm['sha256']={n:sha(inp/'cleaned'/n) for n in cm['sha256']};dump(inp/'cleaned/manifest.json',cm)
   if cm['record_counts']['order']['read']!=cm['record_counts']['order']['accepted']+cm['record_counts']['order']['quarantined']+cm['record_counts']['order']['deduplicated']:raise ValueError('ORDER_CONSERVATION_FAILED')
   dump(inp/'review.json',{'source_hashes':rm['sha256'],'outputs':{'quarantine.json':sha(inp/'quarantine.json')},'adoption':parent_meta})
   request={'raw':str(inp/'raw'),'w04_cleaned':str(inp/'cleaned'),'library':str(inp/'library'),'code':str(inp/'code/solution.py'),'service_inputs':{'review_manifest':str(inp/'review.json'),'quarantine':str(inp/'quarantine.json'),'case_register':str(inp/'cases.json')}}
   frozen={str(p.relative_to(output)):sha(p) for folder in [inp,output/'package'] for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts};frozen['expected.json']=sha(output/'expected.json')
   snapshot(base['prepared'])
   state={'version':'qinghe-transaction-adoption-1','run_id':run_id,'created_at':timestamp(),'state':'staged','base':base,'base_snapshot':version,'inbox':str(inbox),'package_origin':str(package),'changes':changes,'request':request,'input_hashes':frozen,'attempts':[],'events':[],'cases':{c['issue_id']:'pending' for c in changes},'active':False,'suspended':False,'actual_contact_authorized':False}
   atomic(output/'run.json',state)
  except BaseException as exc:
   dump(output/'stage-failed.json',{'state':'failed','reason':str(exc),'active':False});raise
  return cls(output)

 def __init__(self,path):self.path=Path(path).resolve()
 def status(self):return read_json(self.path/'run.json')
 @contextmanager
 def locked(self):
  with (self.path/'run.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX)
   try:yield
   finally:fcntl.flock(lock,fcntl.LOCK_UN)
 def check_inputs(self):
  s=self.status()
  for rel,h in s['input_hashes'].items():
   if sha(self.path/rel)!=h:raise ValueError('STAGED_INPUT_CHANGED:'+rel)
  if snapshot(s['base']['prepared'])!=s['base_snapshot']:raise ValueError('BASE_SNAPSHOT_CHANGED')
  verified_package(self.path/'package',s['inbox']);return s
 def execute(self):
  with self.locked():
   s=self.check_inputs()
   if s['state'] in ['prepared_bound','reconciled','active']:return s
   attempt=self.path/'attempts'/f"a{len(s['attempts'])+1:03d}";attempt.mkdir(parents=True);s['state']='running';s['attempts'].append({'path':str(attempt),'state':'running'});atomic(self.path/'run.json',s)
   dump(attempt/'prepare-request.json',s['request']);prepared=attempt/'prepared';home=attempt/'home'
   def invoke(command,input_path,output_path):
    with (attempt/(command+'.log')).open('w') as log:
     p=subprocess.run([sys.executable,str(ROOT/'tools/w05.py'),command,'--input',str(input_path),'--output',str(output_path)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=1200)
    if p.returncode:raise ValueError('NATIVE_'+command.upper()+'_FAILED')
   try:
    invoke('prepare',attempt/'prepare-request.json',prepared)
    dump(attempt/'bind-request.json',{'prepared':str(prepared),'home':str(home),'customer_code':s['request']['code']});invoke('bind',attempt/'bind-request.json',attempt/'bind-result.json')
    self.check_inputs();s.update(state='prepared_bound',prepared=str(prepared),binding=str(home/'member-binding.json'));s['attempts'][-1]['state']='prepared_bound'
   except BaseException as exc:
    s.update(state='execution_failed',last_error=str(exc));s['attempts'][-1].update(state='failed',error=str(exc));atomic(self.path/'run.json',s);raise
   atomic(self.path/'run.json',s);return s

 def _observe(self,binding,query):
  from fde_product.w05.runtime import MemberService
  from fde_product.w05.contracts import CohortRequest
  service=MemberService(binding);impl=service.implementation
  result=service.call('member_cohort',{**query,'page':{'offset':0,'limit':1000}})
  if result['status'] not in ('ok','partial'):raise ValueError('COHORT_OBSERVATION_FAILED')
  aggregate=impl.run_aggregate(impl.aggregate_intent(CohortRequest.model_validate(query)),[])
  if aggregate['status']!='ok':raise ValueError('NATIVE_AGGREGATION_FAILED')
  i=aggregate['columns'].index('member');values={r[i]:dict(zip(aggregate['columns'],r)) for r in aggregate['rows']};last=impl.last_dates(query['reference_date']);groups={k:sorted([sorted(x['source_ids']) for x in rows]) for k,rows in result['review_records'].items()}
  dispositions={x['member_id']:kind for kind,rows in result['review_records'].items() for x in rows};by_source={}
  for a in impl.members.values():
   mid=a['member_id']
   for sid in a['source_ids']:by_source[sid]={'net_sales_cents':values.get(mid,{}).get('net_sales_cents'),'last_effective_purchase':str(last[mid]) if mid in last else None,'disposition':dispositions.get(mid,'outside_conditions')}
  rows=read_csv(impl.state.parent/'cleaned/orders.csv');total=impl.manifest['reconciliation']['orders']
  observed={'accepted_orders':len(rows),'quarantined_orders':total['CRM_quarantined']+total['POS_quarantined'],'paid_cents':sum(int(x['paid_cents']) for x in rows),'net_paid_cents':sum(int(x['paid_cents'])-int(x['refund_cents']) for x in rows if x['status']=='paid'),'by_source':by_source,'partitions':groups,'unassigned_batch_gaps':result['review_totals']['unassigned_batch_gap_orders']}
  return observed,result
 def reconcile(self):
  with self.locked():
   s=self.check_inputs()
   if s['state'] in ['reconciled','active']:return read_json(self.path/'reconciliation.json')
   if s['state']!='prepared_bound':raise ValueError('PREPARE_BIND_REQUIRED')
   before=Path(s['base']['prepared']);after=Path(s['prepared']);verify_inputs(after)
   a={x['order_id']:x for x in read_csv(before/'cleaned/orders.csv')};b={x['order_id']:x for x in read_csv(after/'cleaned/orders.csv')};ids={x['order_id'] for x in s['changes']}
   checks={'only_expected_orders_added':set(b)-set(a)==ids,'no_orders_removed':not(set(a)-set(b)),'old_accepted_rows_unchanged':all(b.get(k)==v for k,v in a.items()),'identity_mapping_unchanged':sha(before/'state/mapping.json')==sha(after/'state/mapping.json'),'policies_unchanged':sha(before/'state/policies.jsonl')==sha(after/'state/policies.jsonl')}
   expected=read_json(self.path/'expected.json');old,old_call=self._observe(s['base']['binding'],expected['query']);new,new_call=self._observe(s['binding'],expected['query']);actual={'before':old,'after':new}
   dump(self.path/'before-query.json',old_call);dump(self.path/'after-query.json',new_call)
   checks['independent_expectation_matches']=actual==expected['expected'];passed=all(checks.values());report={'passed':passed,'checks':checks,'actual':actual,'expected':expected['expected'],'expectation_sha256':s['input_hashes']['expected.json'],'run_id':s['run_id'],'actual_contact_authorized':False}
   dump(self.path/'reconciliation.json',report);s['state']='reconciled' if passed else 'reconciliation_failed';s['reconciliation_sha256']=sha(self.path/'reconciliation.json');s['binding_sha256']=sha(s['binding']);atomic(self.path/'run.json',s);return report
 def _review_event(self,s,action,request,issue=None):
  for k in ['event_id','reviewer','reviewed_at','reason','basis_location','basis_sha256']:
   if not request.get(k):raise ValueError('REVIEW_METADATA_REQUIRED:'+k)
  date.fromisoformat(request['reviewed_at'][:10]);basis=Path(request['basis_location'])
  if not basis.is_file() or sha(basis)!=request['basis_sha256']:raise ValueError('REVIEW_BASIS_CHANGED')
  if request.get('run_id')!=s['run_id']:raise ValueError('REVIEW_RUN_MISMATCH')
  payload={'action':action,'issue_id':issue,'request':request};key=digest(payload)
  for event in s['events']:
   if event['event_id']==request['event_id']:
    if event['request_sha256']!=key:raise ValueError('EVENT_ID_CONFLICT')
    return event,True
  directory=self.path/'review-evidence';directory.mkdir(exist_ok=True);target=directory/request['basis_sha256']
  if target.exists() and sha(target)!=request['basis_sha256']:raise ValueError('REVIEW_ARCHIVE_CHANGED')
  if not target.exists():shutil.copyfile(basis,target)
  return {'event_id':request['event_id'],'at':timestamp(),'request_sha256':key,'action':action,'issue_id':issue,'request':request,'basis_archive':str(target)},False
 def _check_ready(self,s):
  if s['state'] not in ['reconciled','active']:raise ValueError('RECONCILIATION_REQUIRED')
  report=self.path/'reconciliation.json'
  if sha(report)!=s['reconciliation_sha256'] or not read_json(report)['passed']:raise ValueError('RECONCILIATION_CHANGED')
  if sha(s['binding'])!=s['binding_sha256']:raise ValueError('BINDING_CHANGED')
  from fde_product.w05.runtime import MemberService
  MemberService(s['binding'])
 def activate(self,request):
  with self.locked():
   s=self.status();self._check_ready(s);self.check_inputs()
   if s['suspended']:raise ValueError('REOPENED_CASE_REQUIRES_NEW_BATCH')
   if request.get('decision')!='approve' or request.get('all_required_differences_explained') is not True:raise ValueError('REVIEW_APPROVAL_REQUIRED')
   event,replay=self._review_event(s,'activate',request)
   if replay:return event
   s['events'].append(event);s.update(state='active',active=True);s['activation']={'binding':s['binding'],'run_id':s['run_id'],'event_id':event['event_id'],'scope':'this_adoption_run_only_old_homes_unchanged'};atomic(self.path/'run.json',s);return event
 def close(self,issue,request):
  with self.locked():
   s=self.status()
   if not s['active'] or s['suspended']:raise ValueError('ACTIVATION_REQUIRED')
   self._check_ready(s);self.check_inputs()
   if issue not in s['cases']:raise ValueError('UNKNOWN_ADOPTION_ISSUE')
   if request.get('all_gaps_resolved') is not True:raise ValueError('ALL_GAPS_REVIEW_REQUIRED')
   event,replay=self._review_event(s,'close',request,issue)
   if replay:return event
   s['events'].append(event);s['cases'][issue]='closed';atomic(self.path/'run.json',s);return event
 def reopen(self,issue,request):
  with self.locked():
   s=self.status()
   if issue not in s['cases']:raise ValueError('UNKNOWN_ADOPTION_ISSUE')
   event,replay=self._review_event(s,'reopen',request,issue)
   if replay:return event
   s['events'].append(event);s['cases'][issue]='reopened_pending';s['suspended']=True;atomic(self.path/'run.json',s);return event
 def call(self,name,args):
  s=self.status()
  if not s['active'] or s['suspended']:raise ValueError('ACTIVE_RUN_REQUIRED')
  self.check_inputs();self._check_ready(s)
  from fde_product.w05.runtime import MemberService
  return MemberService(s['binding']).call(name,args)
