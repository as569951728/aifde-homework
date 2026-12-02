"""Independent synthetic rule cases, derived from the reusable tiny source fixture."""
from pathlib import Path
import importlib.util,json,os,hashlib
ROOT=Path(__file__).resolve().parents[2]
def load(n,p):
 s=importlib.util.spec_from_file_location(n,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
base=load('rule_fixture_base',Path(__file__).with_name('adoption_fixture.py'));intake=base.intake
from fde_product.w05.records import read_json,read_csv,write_csv,dump,sha
def table(p,rows):
 import csv
 with p.open(encoding='utf-8-sig') as stream:fields=next(csv.reader(stream))
 write_csv(p,rows,fields)
def freeze(f):
 root=f['root'];raw=root/'raw';clean=root/'clean';rm=read_json(raw/'manifest.json')
 coverage=read_json(raw/'coverage.json')
 for k in ['account_review','operational_verification']:
  coverage[k]['file_sha256']={n:sha(raw/n) for n in coverage[k]['scope_files']}
 dump(raw/'coverage.json',coverage)
 rm['sha256']={p.relative_to(raw).as_posix():sha(p) for p in raw.rglob('*') if p.is_file() and p.name!='manifest.json'}
 rm['base']['sha256']={n:rm['sha256'][n] for n in rm['base']['sha256']};rm['counts']={n:len(read_csv(raw/n)) for n in rm['counts']};dump(raw/'manifest.json',rm)
 cm=read_json(clean/'manifest.json');cm['source_sha256']=rm['base']['sha256'];cm['sha256']={p.name:sha(p) for p in clean.glob('*.csv')};n=len(read_csv(clean/'orders.csv'));cm['counts'].update(orders=n,quarantine=0);cm['record_counts']['order']={'read':n,'accepted':n,'quarantined':0,'deduplicated':0};cm['coverage_notes']['quarantined']['order']=0;dump(clean/'manifest.json',cm)
 dump(root/'quarantine.json',[]);dump(root/'cases.json',{'technical':[]});dump(root/'review.json',{'source_hashes':rm['sha256'],'outputs':{'quarantine.json':sha(root/'quarantine.json')}})
 prepared=f['prepared'];inputs={os.path.relpath(p,prepared):sha(p) for folder in [raw,clean,root/'code',root/'library'] for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts};inputs.update({os.path.relpath(Path(p),prepared):sha(p) for p in f['request']['service_inputs'].values()});dump(prepared/'prepared-inputs.json',{'version':'w05-prepared-inputs-1','files':inputs})
def make(root,kind='identity',missing=False,conflict=False):
 f=base.make(root);f['kind']=kind;raw=f['root']/'raw';clean=f['root']/'clean'
 orders=read_csv(raw/'crm_order_export.csv')[:3];accepted=read_csv(clean/'orders.csv')
 if kind=='identity':
  # CRM 1500 + old POS 1600 must become 3100; no amount changes are authorized.
  for row,amount,when in zip(orders,[150000,160000,400000],['2026-06-01','2026-07-01','2026-05-01']):row.update(amt_total=f'{amount/100:.2f}',amt_pay=f'{amount/100:.2f}',ord_tm=when+' 10:00:00')
  for row,amount,when in zip(accepted,[150000,160000,400000],['2026-06-01','2026-07-01','2026-05-01']):row.update(paid_cents=amount,gross_cents=amount,ordered_at=when)
  members=read_csv(raw/'crm_member_export.csv');table(raw/'crm_member_export.csv',[x for x in members if x['hy_id']!='SYN-B'])
  table(raw/'pos_member_export.csv',[] if missing else [{'pos_member_id':'SYN-B','name':'合成老卡','mobile':''}]);table(raw/'pos_order_export.csv',[orders[1]])
  orders=[orders[0],orders[2]];accepted=[accepted[0],accepted[2]];right='POS:SYN-B'
 else:
  right='CRM:SYN-B';members=read_csv(raw/'crm_member_export.csv');members[0]['tag']='勿打电话';table(raw/'crm_member_export.csv',members)
  table(raw/'小林工作账_勿扰名单.csv',[{'会员号':'SYN-A','原因':'勿扰，范围待核','登记日期':'2026-08-01'}])
 table(raw/'crm_order_export.csv',orders);table(clean/'orders.csv',accepted);table(clean/'quarantine.csv',[])
 basis={'document_id':'SYN-BASIS-OLD','kind':'ACCOUNT_REVIEW','source_accounts':'CRM:SYN-A|'+right,'checked_at':'2026-08-01','checked_material':'Synthetic old identity check','issuer':'synthetic-reviewer'}
 relation={'record_id':'SYN-ID-OLD','left_source_id':'CRM:SYN-A','right_source_id':right,'conclusion':'different' if kind=='identity' else 'unresolved','status':'current','confirmed_at':'2026-08-01','valid_from':'2026-08-01','valid_until':'2026-09-02','basis_file':'business_basis.csv','basis_row':'1','basis_document_id':basis['document_id'],'scope':'specified_accounts','summary':'Synthetic identity only','replaces_record_id':''}
 relations=[relation]
 if conflict:relations.append({**relation,'record_id':'SYN-ID-CONFLICT'})
 table(raw/'business_basis.csv',[basis]);table(raw/'account_review_records.csv',relations)
 file='account_review_records.csv' if kind=='identity' else '小林工作账_勿扰名单.csv';original=read_csv(raw/file)[0];sid=['CRM:SYN-A',right] if kind=='identity' else ['CRM:SYN-A']
 payload={'source_file':file,'source_row':1,'raw':original};issue={'issue_id':'SYN-'+kind.upper(),'kind':'历史账户引用' if kind=='identity' else '客户意愿','source_ids':sid,'original_reference':file+' 第1数据行','original_sha256':intake.digest(payload),'original_payload':payload,'target_record_ids':['SYN-ID-OLD' if kind=='identity' else 'SYN-DNC-1'],'current_handling':'synthetic_pending'}
 f['issues']=[issue];freeze(f);return f
def package(f,name='package',changes=None):
 root=f['root'];prepared=f['prepared'];snapshot=hashlib.sha256(json.dumps({'inputs':sha(prepared/'prepared-inputs.json'),'state':sha(prepared/'state/manifest.json'),'dataset':sha(prepared/'project/dataset.json')},ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
 inbox=root/('inbox-'+name);box=intake.EvidenceInbox.initialize(inbox,{'reference_date':'2026-09-01','base_snapshot':snapshot,'issues':f['issues'],'templates':[]});issue=f['issues'][0]
 proof=root/(name+'-SYNTHETIC.txt');proof.write_text('Synthetic only: reviewed identity correction or DNC telephone-only scope. Not customer evidence.')
 record={'record_type':'identity_review' if f['kind']=='identity' else 'contact_confirmation','issue_id':issue['issue_id'],'record_id':'SYN-NEW-'+name,'record_version':'1','source_account_ids':issue['source_ids'],'original_reference':issue['original_reference'],'original_sha256':issue['original_sha256'],'provided_by':'synthetic-provider','confirmed_by':'synthetic-reviewer','confirmed_at':'2026-08-31','valid_from':'2026-08-31','valid_until':'2026-09-02','confirmation_status':'current','scope':{'accounts':issue['source_ids']},'conclusion':'Synthetic only; see structured proposed values','evidence_location':str(proof),'evidence_sha256':sha(proof),'proposed_values':{'conclusion':'same'} if f['kind']=='identity' else {'channel_scope':'telephone'}}
 if f['kind']=='identity':record.update(replaces_record_id='SYN-ID-OLD',replaces_version=issue['original_sha256'])
 if changes:record.update(changes)
 dump(root/(name+'-input.json'),[record]);box.intake(root/(name+'-input.json'));box.review({'event_id':'SYN-VERIFY','record_id':record['record_id'],'record_version':'1','decision':'verified','reviewer':'synthetic-project-reviewer','reviewed_at':'2026-09-01','basis_location':str(proof),'basis_sha256':sha(proof),'reason':'Synthetic verification only'});box.plan([[record['record_id'],'1']],root/name)
 return {'package':str(root/name),'inbox':str(inbox),'base':{**f['request'],'prepared':str(prepared),'binding':str(root/'base-home/member-binding.json')}}
