"""Small synthetic source batch; no actual Qinghe records are edited."""
from pathlib import Path
import csv,json,hashlib,importlib.util,sys,shutil
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.identity import resolve
from fde_product.w05.records import dump,write_csv,sha

def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
intake=load('fixture_inbox',ROOT/'customer/w05/evidence_import.py')
def make(root):
 root=Path(root);root.mkdir(parents=True,exist_ok=True);raw=root/'raw';clean=root/'clean';raw.mkdir();clean.mkdir()
 def header(name):
  with (ROOT/'data/w05-v2'/name).open(encoding='utf-8-sig',newline='') as f:return next(csv.reader(f))
 tables={n:[] for n in ['crm_member_export.csv','pos_member_export.csv','crm_order_export.csv','pos_order_export.csv','crm_card_export.csv','crm_shop.csv','migration_records.csv','account_review_records.csv','operational_verification.csv','business_basis.csv','contact_scope_confirmation.csv','小林工作账_勿扰名单.csv','小林工作账_回访名单.csv']}
 for account in ['SYN-A','SYN-B','SYN-C']:
  tables['crm_member_export.csv'].append({'hy_id':account,'nm':'合成-'+account,'mobile':'','birth':'','join_dt':'2025-01-01','create_tm':'2025-01-01','lv':'金卡','stat':'1','src_ch':'门店','reg_shop':'SYN-S1','reg_dev':'','tag':'-'})
 def order(oid,sid,paid,refund,when):return {'ord_no':oid,'hy_id':sid,'shop_cd':'SYN-S1','ord_tm':when+' 10:00:00','ord_stat':'已完成','amt_total':f'{paid/100:.2f}','amt_pay':f'{paid/100:.2f}','amt_rfd':f'{refund/100:.2f}','qty':'1','ch':'门店'}
 tables['crm_order_export.csv']=[order('SYN-O1','SYN-A',400000,0,'2026-05-01'),order('SYN-O2','SYN-B',150000,0,'2026-06-01'),order('SYN-O3','SYN-C',400000,0,'2026-05-01'),order('SYN-O4','SYN-A',10000,12000,'2026-08-31'),order('SYN-O5','SYN-MISSING',10000,12000,'2026-08-31')]
 for name,rows in tables.items():write_csv(raw/name,rows,header(name))
 shutil.copytree(ROOT/'data/w05-v2/knowledge',raw/'knowledge')
 hashes={p.relative_to(raw).as_posix():sha(p) for p in raw.rglob('*') if p.is_file()}
 coverage={'reference_date':'2026-09-01','account_review':{'scope_files':['crm_member_export.csv','pos_member_export.csv'],'file_sha256':{n:hashes[n] for n in ['crm_member_export.csv','pos_member_export.csv']},'exceptions_file':'operational_verification.csv','reviewed_at':'2026-08-31','statement':'Synthetic coverage only.'},'operational_verification':{'scope_files':['crm_member_export.csv','pos_member_export.csv'],'file_sha256':{n:hashes[n] for n in ['crm_member_export.csv','pos_member_export.csv']},'reviewed_at':'2026-08-31','statement':'Synthetic coverage only.','checked_topics':['employee','abnormal_identity']},'orders':{s:{'complete':True,'start':'2024-09-01','end_exclusive':'2026-09-01'} for s in ['CRM','POS']}}
 dump(raw/'coverage.json',coverage);hashes['coverage.json']=sha(raw/'coverage.json')
 base_names=['crm_member_export.csv','crm_order_export.csv','crm_card_export.csv','crm_shop.csv','小林工作账_勿扰名单.csv','小林工作账_回访名单.csv']
 manifest={'id':'SYNTHETIC-ADOPTION-BASE','synthetic':True,'base':{'id':'SYNTHETIC-W04','sha256':{n:hashes[n] for n in base_names}},'sha256':hashes,'counts':{n:len(rows) for n,rows in tables.items()},'reference_date':'2026-09-01','coverage':['2024-09-01','2026-09-01']};dump(raw/'manifest.json',manifest)
 fields=['order_id','member_id','store_id','ordered_at','status','gross_cents','paid_cents','refund_cents','quantity','channel']
 orders=[dict(zip(fields,[r['ord_no'],r['hy_id'],'SYN-S1',r['ord_tm'][:10],'paid',int(float(r['amt_total'])*100),int(float(r['amt_pay'])*100),0,1,'门店'])) for r in tables['crm_order_export.csv'][:3]]
 write_csv(clean/'orders.csv',orders,fields);write_csv(clean/'stores.csv',[{'store_id':'SYN-S1','region':'合成地区','store_name':'合成店'}],['store_id','region','store_name']);write_csv(clean/'members.csv',[],['member_id','registered_at','home_store_id','tier']);write_csv(clean/'cards.csv',[],['card_id','member_id','card_type','valid_from','valid_until','ended_at','card_paid_cents'])
 mapping=resolve(['CRM:'+r['hy_id'] for r in tables['crm_member_export.csv']],[],mapping_version='qinghe-w05-rules-20261130.1',verified_singletons=['CRM:'+r['hy_id'] for r in tables['crm_member_export.csv']]);mapped={r['source_id']:r['member_id'] for r in mapping}
 quarantine=[];cases=[];issues=[]
 for rownum in [4,5]:
  r=tables['crm_order_export.csv'][rownum-1];iid='SYN-TXN-00'+str(rownum-3);sid='CRM:'+r['hy_id'];oid='CRM:'+r['ord_no'];reason='REFUND_EXCEEDS_PAID' if rownum==4 else 'UNLINKED_ACCOUNT'
  q={'system':'CRM','source_file':'crm_order_export.csv','source_row':rownum,'source_id':sid,'order_id':oid,'paid_cents':10000,'refund_cents':12000,'status':'paid','member_id':mapped.get(sid,''),'processing':'quarantined','reason':reason,'retained_source_row':'','raw':r};quarantine.append(q)
  case={'id':iid,'source_file':q['source_file'],'source_row':rownum,'source_id':sid,'order_id':oid,'raw':r,'reason':reason};cases.append(case)
  issues.append({'issue_id':iid,'kind':'隔离订单','source_ids':[sid],'original_reference':q['source_file']+' 第'+str(rownum)+'数据行；'+oid,'original_sha256':intake.digest(case),'original_payload':case,'target_record_ids':[oid],'current_handling':'synthetic_quarantine'})
 write_csv(clean/'quarantine.csv',[{'record_type':'order','source_file':q['source_file'],'source_row':q['source_row'],'reason_code':q['reason'],'raw_json':json.dumps(q['raw'])} for q in quarantine],['record_type','source_file','source_row','reason_code','raw_json'])
 cm={'id':manifest['base']['id'],'source_sha256':manifest['base']['sha256'],'sha256':{p.name:sha(p) for p in clean.glob('*.csv')},'counts':{'members':3,'orders':3,'stores':1,'cards':0,'quarantine':2},'record_counts':{'order':{'read':5,'accepted':3,'quarantined':2,'deduplicated':0},'card':{'quarantined':0}},'coverage_notes':{'quarantined':{'order':2}}};dump(clean/'manifest.json',cm)
 dump(root/'quarantine.json',quarantine);dump(root/'cases.json',{'technical':cases});dump(root/'review.json',{'source_hashes':hashes,'outputs':{'quarantine.json':sha(root/'quarantine.json')}})
 code=root/'code';shutil.copytree(ROOT/'customer/w05',code,ignore=shutil.ignore_patterns('__pycache__'));library=root/'library';shutil.copytree(ROOT/'work/library',library)
 request={'raw':str(raw),'w04_cleaned':str(clean),'library':str(library),'code':str(code/'solution.py'),'service_inputs':{'review_manifest':str(root/'review.json'),'quarantine':str(root/'quarantine.json'),'case_register':str(root/'cases.json')}}
 dump(root/'prepare-request.json',request)
 # Unit fixtures use a minimal frozen input manifest. CLI demonstration replaces this
 # with the actual canonical prepare/bind outputs before initializing its inbox.
 prepared=root/'base-prepared';(prepared/'state').mkdir(parents=True);(prepared/'project').mkdir();dump(prepared/'state/manifest.json',{'synthetic_fixture':True});dump(prepared/'project/dataset.json',{'synthetic_fixture':True})
 import os
 inputs={os.path.relpath(p,prepared):sha(p) for folder in [raw,clean,code,library] for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts};inputs.update({os.path.relpath(Path(p),prepared):sha(p) for p in request['service_inputs'].values()});dump(prepared/'prepared-inputs.json',{'version':'w05-prepared-inputs-1','files':inputs})
 return {'root':root,'request':request,'prepared':prepared,'issues':issues,'mapping':mapping}

def package(f,package_name='package',issue=0,changes=None):
 prepared=f['prepared'];snapshot=hashlib.sha256(json.dumps({'inputs':sha(prepared/'prepared-inputs.json'),'state':sha(prepared/'state/manifest.json'),'dataset':sha(prepared/'project/dataset.json')},sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
 root=f['root'];inbox=root/('inbox-'+package_name);box=intake.EvidenceInbox.initialize(inbox,{'reference_date':'2026-09-01','base_snapshot':snapshot,'issues':f['issues'],'templates':[]});c=f['issues'][issue]
 proof=root/(package_name+'-SYNTHETIC.txt');proof.write_text('Synthetic exercise only; no actual customer correction.')
 d={'record_type':'transaction_correction','issue_id':c['issue_id'],'record_id':'SYN-E1','record_version':'1','source_account_ids':c['source_ids'],'original_reference':c['original_reference'],'original_sha256':c['original_sha256'],'evidence_location':str(proof),'evidence_sha256':sha(proof),'provided_by':'synthetic-provider','confirmed_by':'synthetic-business-reviewer','confirmed_at':'2026-08-31','valid_from':'2026-08-31','valid_until':'2026-09-02','confirmation_status':'current','scope':{'accounts':c['source_ids']},'conclusion':'Synthetic refund correction, 2000 cents.','replaces_record_id':c['target_record_ids'][0],'replaces_version':c['original_sha256'],'proposed_values':{'paid_cents':10000,'refund_cents':2000}}
 if changes:d.update(changes)
 input_path=root/(package_name+'-input.json');dump(input_path,[d]);box.intake(input_path)
 req={'event_id':'SYN-VERIFY','record_id':'SYN-E1','record_version':'1','decision':'verified','reviewer':'synthetic-project-reviewer','reviewed_at':'2026-09-01','basis_location':str(proof),'basis_sha256':sha(proof),'reason':'Synthetic only'};box.review(req);box.plan([['SYN-E1','1']],root/package_name)
 base={**f['request'],'prepared':str(prepared),'binding':str(root/'base-home/member-binding.json')};return {'package':str(root/package_name),'inbox':str(inbox),'base':base}
