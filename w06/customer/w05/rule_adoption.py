"""Versioned identity corrections and DNC channel clarification; no source writes."""
from pathlib import Path
from datetime import date
import copy,importlib.util,shutil,json,hashlib
_path=Path(__file__).with_name('transaction_adoption.py');_spec=importlib.util.spec_from_file_location('rule_adoption_transaction_base',_path);t=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(t)
from fde_product.w05.records import read_json,read_csv,write_csv,dump,sha,public_materials
from fde_product.w05.prepare import customer,norm
from fde_product.w05.identity import resolve
from fde_product.w05.versioning import verify_inputs
def append_table(path,rows):
 import csv
 with path.open(encoding='utf-8-sig') as f:fields=next(csv.reader(f))
 write_csv(path,rows,fields)
def mapping_for(raw,code):
 material=public_materials(raw);sources=[]
 for system,file,key,store in [('CRM','crm_member_export.csv','hy_id','reg_shop'),('POS','pos_member_export.csv','pos_member_id',None)]:
  for i,r in enumerate(material[file],1):sources.append({'source_id':system+':'+r[key],'system':system,'source_file':file,'source_row':i,'raw':r,'registered_store':norm(r[store]) if store else None})
 evidence=customer(Path(code)).identity_evidence(sources,material)
 return resolve([x['source_id'] for x in sources],evidence['evidence'],mapping_version=evidence['rule_version'],verified_singletons=evidence['verified_singletons'])
class RuleAdoptionRun(t.AdoptionRun):
 @classmethod
 def create(cls,package,inbox,base,expectation,output):
  package,inbox,output,expectation=[Path(p).resolve() for p in [package,inbox,output,expectation]];base=copy.deepcopy(base)
  for k in ['raw','w04_cleaned','library','code','prepared','binding']:base[k]=str(Path(base[k]).resolve())
  base['service_inputs']={k:str(Path(p).resolve()) for k,p in base['service_inputs'].items()}
  expected=read_json(expectation)
  if not {'query','expected'}<=set(expected) or set(expected['expected'])!={'before','after'}:raise ValueError('INDEPENDENT_EXPECTATION_REQUIRED')
  plan=t.verified_package(package,inbox);version=t.snapshot(base['prepared'])
  if plan['base_snapshot']!=version:raise ValueError('BASE_SNAPSHOT_MISMATCH')
  run_id=t.digest({'adapter':'identity-contact-v1','package':sha(package/'manifest.json'),'base':base,'expectation':sha(expectation)})
  if output.exists():
   if not (output/'run.json').is_file() or read_json(output/'run.json')['run_id']!=run_id:raise ValueError('OUTPUT_CONFLICT')
   result=cls(output);result.check_inputs();return result
  raw=Path(base['raw']);clean=Path(base['w04_cleaned']);rm=read_json(raw/'manifest.json');cm=read_json(clean/'manifest.json');parent=Path(base['prepared'])
  bound={(parent/p).resolve():h for p,h in read_json(parent/'prepared-inputs.json')['files'].items()}
  for folder in [raw,clean,Path(base['library']),Path(base['code']).parent]:
   for p in folder.rglob('*'):
    if p.is_file() and '__pycache__' not in p.parts and p.suffix in ['.py','.json','.yaml','.yml','.sql','.csv','.md','.txt'] and bound.get(p.resolve())!=sha(p):raise ValueError('BASE_INPUT_NOT_IN_PREPARED_VERSION')
  for p in base['service_inputs'].values():
   if bound.get(Path(p).resolve())!=sha(p):raise ValueError('BASE_INPUT_NOT_IN_PREPARED_VERSION')
  for n,h in rm['sha256'].items():
   if sha(raw/n)!=h:raise ValueError('SOURCE_MANIFEST_MISMATCH')
  for n,h in cm['sha256'].items():
   if sha(clean/n)!=h:raise ValueError('CLEAN_MANIFEST_MISMATCH')
  source_ids={'CRM:'+r['hy_id'] for r in read_csv(raw/'crm_member_export.csv')}|{'POS:'+r['pos_member_id'] for r in read_csv(raw/'pos_member_export.csv')}
  files=['account_review_records.csv','contact_scope_confirmation.csv','business_basis.csv'];tables={n:read_csv(raw/n) for n in files};registry=t.inbox_class()(inbox).issues
  all_record_ids={r['record_id'] for n in ['account_review_records.csv','migration_records.csv','contact_scope_confirmation.csv'] for r in read_csv(raw/n)}
  basis_ids={r['document_id'] for r in tables['business_basis.csv']};changes=[];targets=set();ref=date.fromisoformat(plan['reference_date'])
  for material in plan['records']:
   typ=material['record_type'];issue=registry[material['issue_id']];original=issue.get('original_payload',{});ids=issue['source_ids'];new_id=material['record_id']
   if typ not in ('identity_review','contact_confirmation'):raise ValueError('UNSUPPORTED_RULE_ADOPTION_TYPE')
   if not set(ids)<=source_ids:raise ValueError('SOURCE_ACCOUNT_MISSING')
   if date.fromisoformat(material['confirmed_at'][:10])>ref:raise ValueError('CONFIRMATION_AFTER_REFERENCE')
   if not material.get('valid_until'):raise ValueError('FINITE_EFFECTIVE_INTERVAL_REQUIRED')
   if new_id in all_record_ids:raise ValueError('BUSINESS_RECORD_ID_ALREADY_EXISTS')
   if material.get('scope')!={'accounts':ids}:raise ValueError('EXPLICIT_ACCOUNT_SCOPE_REQUIRED')
   filename=original.get('source_file');number=original.get('source_row')
   allowed='account_review_records.csv' if typ=='identity_review' else '小林工作账_勿扰名单.csv'
   if filename!=allowed or type(number)is not int or number<1:raise ValueError('SUPPORTED_ORIGINAL_POSITION_REQUIRED')
   rows=read_csv(raw/filename)
   if number>len(rows) or rows[number-1]!=original.get('raw'):raise ValueError('ORIGINAL_ROW_MISMATCH')
   old=rows[number-1];target=(filename,number)
   if target in targets:raise ValueError('COMPETING_CHANGES_REQUIRE_REVIEW')
   values=material.get('proposed_values',{})
   if typ=='identity_review':
    if set(values)!={'conclusion'} or values['conclusion'] not in ('same','different','unresolved'):raise ValueError('IDENTITY_VALUES_INVALID')
    if set(ids)!={old['left_source_id'],old['right_source_id']} or len(ids)!=2:raise ValueError('IDENTITY_ENDPOINT_SCOPE_MISMATCH')
    if material.get('replaces_record_id')!=old['record_id'] or material.get('replaces_version')!=issue['original_sha256']:raise ValueError('EXPLICIT_REPLACEMENT_REQUIRED')
    new={**old,'record_id':new_id,'conclusion':values['conclusion'],'replaces_record_id':old['record_id'],'scope':'specified_accounts'};out_file='account_review_records.csv';basis_kind='ACCOUNT_REVIEW'
   else:
    if set(values)!={'channel_scope'} or values['channel_scope'] not in ('all','telephone','sms'):raise ValueError('CONTACT_VALUES_INVALID')
    if material.get('replaces_record_id') or material.get('replaces_version'):raise ValueError('CONTACT_REPLACEMENT_NOT_SUPPORTED')
    if ids!=['CRM:'+old['会员号']]:raise ValueError('CONTACT_SOURCE_MISMATCH')
    new={'record_id':new_id,'source_id':ids[0],'original_file':filename,'original_row':number,'original_quote':old['原因'],'channel_scope':values['channel_scope'],'scope':'member_after_verified_identity'};out_file='contact_scope_confirmation.csv';basis_kind='CONTACT_SCOPE_REVIEW'
   bid='ADOPT-BASIS-'+t.digest([material['record_id'],material['record_version'],material['evidence_sha256']])[:24]
   if bid in basis_ids:raise ValueError('BASIS_ID_ALREADY_EXISTS')
   basis={'document_id':bid,'kind':basis_kind,'source_accounts':'|'.join(ids),'checked_at':material['confirmed_at'][:10],'checked_material':json.dumps({'adoption_evidence':str(output/'package'/material['evidence_archive']),'sha256':material['evidence_sha256'],'original_reference':material['original_reference']},ensure_ascii=False),'issuer':material['confirmed_by']}
   tables['business_basis.csv'].append(basis);basis_ids.add(bid)
   new.update(status='current',confirmed_at=material['confirmed_at'][:10],valid_from=material['valid_from'],valid_until=material['valid_until'],basis_file='business_basis.csv',basis_row=len(tables['business_basis.csv']),basis_document_id=bid,summary=material['conclusion'])
   tables[out_file].append(new);all_record_ids.add(new_id);targets.add(target)
   changes.append({'issue_id':material['issue_id'],'record_type':typ,'source_ids':ids,'source_file':filename,'source_row':number,'before':old,'added_record':new,'added_file':out_file,'record_id':new_id,'record_version':material['record_version']})
  if not changes:raise ValueError('NO_CHANGES')
  output.mkdir(parents=True)
  try:
   inp=output/'inputs';inp.mkdir();shutil.copytree(raw,inp/'raw');shutil.copytree(clean,inp/'cleaned');shutil.copytree(base['library'],inp/'library');shutil.copytree(Path(base['code']).parent,inp/'code',ignore=shutil.ignore_patterns('__pycache__'));shutil.copytree(package,output/'package');shutil.copy2(expectation,output/'expected.json')
   for n,rows in tables.items():append_table(inp/'raw'/n,rows)
   lineage={'base_snapshot':version,'package_sha256':sha(package/'manifest.json'),'run_id':run_id,'source_manifest_sha256':sha(raw/'manifest.json'),'meaning':'Append reviewed evidence in derived version only; no source-system write.'}
   rm=copy.deepcopy(rm);rm['derived_from']=lineage;rm['id']+='-rules-'+run_id[:12];rm['base']['id']+='-rules-'+run_id[:12]
   for n in files:rm['sha256'][n]=sha(inp/'raw'/n);rm['counts'][n]=len(tables[n])
   dump(inp/'raw/manifest.json',rm);cm=copy.deepcopy(cm);cm['id']=rm['base']['id'];cm['adaptation']=lineage;dump(inp/'cleaned/manifest.json',cm)
   # Identity changes can change the derived owner of quarantined rows, never the raw order.
   mapping=mapping_for(inp/'raw',inp/'code/solution.py');mapped={r['source_id']:r['member_id'] or 'X'+hashlib.sha256(r['source_id'].encode()).hexdigest()[:24] for r in mapping}
   quarantine=read_json(base['service_inputs']['quarantine'])
   for row in quarantine:row['member_id']=mapped.get(row['source_id'],'')
   dump(inp/'quarantine.json',quarantine);shutil.copy2(base['service_inputs']['case_register'],inp/'cases.json');dump(inp/'review.json',{'source_hashes':rm['sha256'],'outputs':{'quarantine.json':sha(inp/'quarantine.json')},'adoption':lineage})
   request={'raw':str(inp/'raw'),'w04_cleaned':str(inp/'cleaned'),'library':str(inp/'library'),'code':str(inp/'code/solution.py'),'service_inputs':{'review_manifest':str(inp/'review.json'),'quarantine':str(inp/'quarantine.json'),'case_register':str(inp/'cases.json')}}
   frozen={str(p.relative_to(output)):sha(p) for folder in [inp,output/'package'] for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts};frozen['expected.json']=sha(output/'expected.json');t.snapshot(base['prepared'])
   t.atomic(output/'run.json',{'version':'qinghe-rule-adoption-1','run_id':run_id,'created_at':t.timestamp(),'state':'staged','base':base,'base_snapshot':version,'inbox':str(inbox),'package_origin':str(package),'changes':changes,'request':request,'input_hashes':frozen,'attempts':[],'events':[],'cases':{c['issue_id']:'pending' for c in changes},'active':False,'suspended':False,'actual_contact_authorized':False})
  except BaseException as exc:dump(output/'stage-failed.json',{'state':'failed','reason':str(exc),'active':False});raise
  return cls(output)
 def _observe(self,binding,query):
  facts,result=super()._observe(binding,query)
  from fde_product.w05.runtime import MemberService
  impl=MemberService(binding).implementation;facts['financial_objects']=len(impl.members);facts['source_groups']=sorted([sorted(a['source_ids']) for a in impl.members.values()]);facts['policies_by_source']={}
  for mid,a in impl.members.items():
   p=impl.policies[mid]
   for sid in a['source_ids']:facts['policies_by_source'][sid]={'channels':p['channels'],'pending_reasons':sorted({x['reason'] for x in p['pending_verifications']}),'identity_status':a['identity_status']}
  return facts,result
 def reconcile(self):
  with self.locked():
   s=self.check_inputs()
   if s['state'] in ['reconciled','active']:return read_json(self.path/'reconciliation.json')
   if s['state']!='prepared_bound':raise ValueError('PREPARE_BIND_REQUIRED')
   before=Path(s['base']['prepared']);after=Path(s['prepared']);verify_inputs(after)
   def financial(p):return sorted([{k:v for k,v in x.items() if k!='member_id'} for x in read_csv(p/'cleaned/orders.csv')],key=lambda x:x['order_id'])
   checks={'all_financial_facts_unchanged':financial(before)==financial(after)}
   expected=read_json(self.path/'expected.json');old,old_call=self._observe(s['base']['binding'],expected['query']);new,new_call=self._observe(s['binding'],expected['query'])
   checks['independent_expectation_matches']={'before':old,'after':new}==expected['expected']
   checks['source_accounts_preserved']=set(old['by_source'])==set(new['by_source'])
   checks['quarantine_count_unchanged']=old['quarantined_orders']==new['quarantined_orders']
   if all(c['record_type']=='contact_confirmation' for c in s['changes']):checks['identity_mapping_unchanged']=sha(before/'state/mapping.json')==sha(after/'state/mapping.json')
   dump(self.path/'before-query.json',old_call);dump(self.path/'after-query.json',new_call)
   report={'passed':all(checks.values()),'checks':checks,'actual':{'before':old,'after':new},'expected':expected['expected'],'expectation_sha256':s['input_hashes']['expected.json'],'run_id':s['run_id'],'actual_contact_authorized':False}
   dump(self.path/'reconciliation.json',report);s.update(state='reconciled' if report['passed'] else 'reconciliation_failed',reconciliation_sha256=sha(self.path/'reconciliation.json'),binding_sha256=sha(s['binding']));t.atomic(self.path/'run.json',s);return report
 def close(self,issue,request):
  s=self.status()
  if s['active'] and not s['suspended']:
   self.check_inputs();self._check_ready(s);report=read_json(self.path/'reconciliation.json');sources={sid for c in s['changes'] if c['issue_id']==issue for sid in c['source_ids']}
   for sid in sources:
    p=report['actual']['after']['policies_by_source'][sid]
    if p['identity_status']!='verified' or p['pending_reasons']:raise ValueError('OTHER_GAPS_STILL_PENDING')
   rows=read_json(self.path/'after-query.json')['review_records']['pending']
   if any(sources.intersection(r['source_ids']) for r in rows):raise ValueError('OTHER_GAPS_STILL_PENDING')
  return super().close(issue,request)
