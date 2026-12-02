"""Qinghe S2: sourceful contact policy, without orders, contact actions or writes.

Materials from public_materials are an immutable batch snapshot. A new batch must
pass a new materials object (including after corrections); the bounded cache owns
a copy and never changes the caller's data. Source groupings come from S1.
"""
from collections import defaultdict
from datetime import date
from pathlib import Path
import copy,csv,hashlib,json,re

RULE_VERSION='qinghe-w05-contact-20261201.2'
FILES=('crm_member_export.csv','pos_member_export.csv','operational_verification.csv',
       'contact_scope_confirmation.csv','business_basis.csv','小林工作账_勿扰名单.csv','小林工作账_回访名单.csv')
CHANNELS=('telephone','sms')
MISSING={'','-','NULL','无'}
_CACHE=None
NOTE_FINDINGS={'formal_tag','service_or_relationship_or_attempt','card_reference_not_verified_purchase','known_ban',
 'contact_target','contact_condition','known_ban_with_scope_hint','financial_reconciliation_hint','unknown'}
NOTE_PENDING={
 'contact_target':('CONTACT_TARGET_REQUIRES_REVIEW','operational',True),
 'contact_condition':('CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW','operational',True),
 'known_ban_with_scope_hint':('CONTACT_SCOPE_HINT_REQUIRES_REVIEW','operational',True),
 'financial_reconciliation_hint':('FINANCIAL_NOTE_REQUIRES_RECONCILIATION','source_record_reconciliation',False),
 'unknown':('NOTE_MEANING_REQUIRES_REVIEW','project_semantic_review',True)}
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def load_note_review():
 # Deployment-owned, immutable for this run. New review/data versions require a
 # fresh materials snapshot (and a new batch); never infer a business decision.
 path=Path(__file__).with_name('contact_note_review.json')
 try:
  data=path.read_bytes();return json.loads(data),hashlib.sha256(data).hexdigest()
 except (OSError,ValueError,UnicodeDecodeError):return None,None
def day(value):return date.fromisoformat(str(value).replace('/','-'))
def at(rows,number):
 try:
  n=int(number)
  return rows[n-1] if n>0 else None
 except (ValueError,TypeError,IndexError):return None
def sid(row):
 if row.get('pos_member_id'):return 'POS:'+row['pos_member_id']
 n=row.get('hy_id') or row.get('会员号')
 return 'CRM:'+n if n else None
def event_after(row,key,ref):
 try:return day(row[key])>ref
 except (KeyError,ValueError,TypeError):return False
def active_error(row,ref):
 if row.get('status')!='current':return 'RECORD_NOT_CURRENT'
 try:
  if not day(row['valid_from'])<=ref<day(row['valid_until']):return 'OUTSIDE_EFFECTIVE_INTERVAL'
  if day(row['confirmed_at'])>ref:return 'CONFIRMATION_AFTER_REFERENCE'
 except (ValueError,KeyError,TypeError):return 'INVALID_RECORD_DATE'
 return None

class Snapshot:
 def __init__(self,materials):
  self.ref=day(materials['reference_date'])
  self.root=Path(materials.get('raw_dir','')).resolve()
  self.hashes=copy.deepcopy(materials.get('manifest',{}).get('sha256',{}))
  self.tables={n:copy.deepcopy(materials.get(n,[])) for n in FILES}
  self.coverage=copy.deepcopy(materials.get('coverage',{}))
  self.file_ok={n:self.verify_file(n) for n in FILES}
  self.basis={};self.sources={};self.by_source=defaultdict(lambda:{'restrictions':[],'exclusions':[],'pending':[],'details':[]})
  for n,r in enumerate(self.tables['business_basis.csv'],1):
   key=r.get('document_id')
   if not key or key in self.basis:raise ValueError('MISSING_OR_DUPLICATE_BASIS_DOCUMENT_ID')
   self.basis[key]=(n,r)
  for file in ('crm_member_export.csv','pos_member_export.csv'):
   for n,r in enumerate(self.tables[file],1):
    key=sid(r)
    if not key or key in self.sources:raise ValueError('INVALID_OR_DUPLICATE_SOURCE_ACCOUNT')
    self.sources[key]=(file,n,r)
  review_path=Path(__file__).with_name('contact_intent_review.json')
  review=json.loads(review_path.read_text())
  self.review_version=review['version'];self.review_hash=digest(review_path)
  self.formal_tags=sorted(review['formal_tags'],key=len,reverse=True)
  self.review={}
  for r in review['records']:
   file,n=r['source_file'],r['source_row'];raw=at(self.tables.get(file,[]),n)
   if self.file_ok.get(file) and self.hashes.get(file)==r['source_sha256'] and raw==r['original_record']:
    self.review[(file,n)]=r
  notes,self.note_review_hash=load_note_review()
  self.note_review_version=None;self.note_review_state='unavailable_or_invalid'
  self.note_review=self.index_note_review(notes)
  self.covered=self.check_coverage()
  self.read_crm()
  self.read_contacts()
  self.read_operations()

 def index_note_review(self,document):
  if not isinstance(document,dict):return {}
  if document.get('kind')!='project_note_semantic_review' or document.get('reference_date')!=str(self.ref):return {}
  if not isinstance(document.get('version'),str) or not document['version'].strip() or not isinstance(document.get('records'),list):return {}
  indexed={};positions=set();review_ids=set();invalid=0
  for r in document['records']:
   if not isinstance(r,dict):invalid+=1;continue
   file,n,rid=r.get('source_file'),r.get('source_row'),r.get('review_id')
   if file!='crm_member_export.csv' or type(n) is not int or n<1 or not isinstance(rid,str) or not rid.strip():invalid+=1;continue
   key=(file,n)
   # Never let a later annotation silently replace an earlier interpretation.
   if key in positions or rid in review_ids:return {}
   positions.add(key);review_ids.add(rid)
   raw=at(self.tables[file],n);findings=r.get('findings')
   if not isinstance(findings,list) or not findings or any(not isinstance(x,str) or x not in NOTE_FINDINGS for x in findings):invalid+=1;continue
   if not self.file_ok[file] or self.hashes.get(file)!=r.get('source_sha256') or raw is None or raw!=r.get('original_record') or sid(raw)!=r.get('source_id') or raw.get('tag')!=r.get('quote'):invalid+=1;continue
   if not isinstance(r.get('review_note'),str) or not r['review_note'].strip():invalid+=1;continue
   indexed[key]=copy.deepcopy(r)
  self.note_review_version=document['version'];self.note_review_state='partial' if invalid else 'source_bound'
  return indexed

 def add_note_review(self,file,n,source,quote):
  review=self.note_review.get((file,n))
  if not review:return None
  findings=sorted(set(review['findings']));pending=[x for x in findings if x in NOTE_PENDING]
  self.detail(source,file,n,self.tables[file][n-1],'pending' if pending else 'reference_only',
   'PROJECT_NOTE_SEMANTIC_REVIEW',review_id=review['review_id'],findings=findings,
   review_note=review['review_note'],note_review_version=self.note_review_version,
   note_review_sha256=self.note_review_hash,business_confirmed=False)
  for finding in pending:
   reason,route,channel_unknown=NOTE_PENDING[finding]
   self.pending(source,file,n,quote,reason,review_id=review['review_id'],followup_route=route,review_note=review['review_note'])
   if channel_unknown:self.restriction(source,file,n,quote,'unknown')
  return review

 def verify_file(self,name):
  p=self.root/name
  if not p.is_file() or p.resolve().parent!=self.root:return False
  if not self.hashes.get(name) or digest(p)!=self.hashes[name]:return False
  with p.open(encoding='utf-8-sig',newline='') as f:
   reader=csv.DictReader(f);fields=reader.fieldnames or [];disk=list(reader)
  supplied=self.tables[name]
  # DictWriter fills omitted optional CSV cells with empty values.
  return len(disk)==len(supplied) and all(set(r)<=set(fields) and d=={k:r.get(k,'') for k in fields} for d,r in zip(disk,supplied))

 def detail(self,source,file,n,raw,state,reason,**extra):
  d={'source_id':source,'source_file':file,'source_row':n,'raw':copy.deepcopy(raw),'state':state,'reason':reason,'rule_version':RULE_VERSION,**extra}
  self.by_source[source]['details'].append(d)
  return d

 def pending(self,source,file,n,quote,reason,**extra):
  d={'source_id':source,'source_file':file,'source_row':n,'quote':quote or '依据缺失','reason':reason,'rule_version':RULE_VERSION,**extra}
  if d not in self.by_source[source]['pending']:self.by_source[source]['pending'].append(d)

 def restriction(self,source,file,n,quote,scope):
  r={'source_id':source,'scope':scope,'source_file':file,'source_row':n,'quote':quote or '原文缺失','rule_version':RULE_VERSION}
  if r not in self.by_source[source]['restrictions']:self.by_source[source]['restrictions'].append(r)

 def check_coverage(self):
  c=self.coverage.get('operational_verification',{})
  try:valid=(day(self.coverage['reference_date'])==self.ref and day(c['reviewed_at'])<=self.ref)
  except (ValueError,KeyError,TypeError):valid=False
  common=(valid and bool(c.get('statement','').strip()) and {'employee','abnormal_identity'}<=set(c.get('checked_topics',[])) and self.file_ok['operational_verification.csv'] and self.file_ok['business_basis.csv'])
  return {file:bool(common and file in c.get('scope_files',[]) and c.get('file_sha256',{}).get(file)==self.hashes.get(file) and self.file_ok[file]) for file in ('crm_member_export.csv','pos_member_export.csv')}

 def basis_error(self,r,kind):
  if not self.file_ok['business_basis.csv']:return 'BASIS_FILE_UNVERIFIED'
  entry=self.basis.get(r.get('basis_document_id'))
  if not entry:return 'BASIS_DOCUMENT_NOT_FOUND'
  _,b=entry
  if b.get('kind')!=kind:return 'BASIS_KIND_MISMATCH'
  if r.get('source_id') not in b.get('source_accounts','').split('|'):return 'BASIS_ACCOUNT_MISMATCH'
  if not b.get('issuer','').strip() or not b.get('checked_material','').strip():return 'BASIS_DESCRIPTION_MISSING'
  try:
   if day(b['checked_at'])>self.ref:return 'BASIS_AFTER_REFERENCE'
  except (ValueError,KeyError,TypeError):return 'INVALID_BASIS_DATE'
  file=r.get('basis_file');cited=at(self.tables.get(file,[]),r.get('basis_row'))
  if not self.file_ok.get(file) or cited is None:return 'BASIS_POSITION_NOT_VERIFIED'
  if file=='business_basis.csv':
   if cited!=b:return 'BASIS_POSITION_MISMATCH'
  elif file in ('crm_member_export.csv','小林工作账_回访名单.csv','小林工作账_勿扰名单.csv'):
   if sid(cited)!=r['source_id']:return 'BASIS_ACCOUNT_MISMATCH'
  else:return 'UNSUPPORTED_BASIS_SOURCE'
  return None

 def direct_scopes(self,text):
  remaining=text.strip()
  for tag in self.formal_tags:remaining=remaining.replace(tag,'')
  # Preserve hyphens inside the official tag vocabulary; after removing those
  # tags, surrounding slash/separator residue follows the existing W04 parser.
  remaining=remaining.strip(' -\u3000\t\r\n/,，;；')
  scopes=set();unrecognized=[]
  for part in re.split(r'[,，;；]',remaining):
   part=part.strip()
   if part in MISSING:continue
   m=re.match(r'^(请勿再联系|勿打电话|勿发短信)(?=$|[-—:：\s])',part)
   if m:scopes.add({'请勿再联系':'all','勿打电话':'telephone','勿发短信':'sms'}[m[1]])
   else:unrecognized.append(part)
  return scopes,unrecognized

 def add_review(self,file,n,source,quote):
  review=self.review.get((file,n))
  if review and review.get('question_id'):
   self.pending(source,file,n,quote,'INTENT_BUSINESS_REVIEW_PENDING',issue_id=review['question_id'],group_id=review['group_id'],review_note=review['review_note'])
   # Known prohibitions are retained; unknown scope may coexist with them.
   self.restriction(source,file,n,quote,'unknown')
  return review

 def read_crm(self):
  file='crm_member_export.csv'
  for n,row in enumerate(self.tables[file],1):
   source=sid(row);text=(row.get('tag') or '').strip()
   if text in MISSING:continue
   if not self.file_ok[file]:continue
   scopes,unknown=self.direct_scopes(text)
   for scope in sorted(scopes):self.restriction(source,file,n,row['tag'],scope)
   review=self.add_review(file,n,source,row['tag'])
   note_review=self.add_note_review(file,n,source,row['tag'])
   if scopes:self.detail(source,file,n,row,'adopted','EXPLICIT_ORIGINAL_RESTRICTION',scope=sorted(scopes))
   if unknown and not review and not note_review:
    self.pending(source,file,n,row['tag'],'UNREVIEWED_FREE_TEXT',scope='unknown')
    self.restriction(source,file,n,row['tag'],'unknown')

 def read_contacts(self):
  confirmations=defaultdict(list);ids=set();file='contact_scope_confirmation.csv'
  for n,r in enumerate(self.tables[file],1):
   rid=r.get('record_id');source=r.get('source_id')
   if not rid or rid in ids:raise ValueError('MISSING_OR_DUPLICATE_CONTACT_RECORD_ID')
   ids.add(rid)
   if source not in self.sources:continue
   err=None if self.file_ok[file] else 'CONFIRMATION_FILE_UNVERIFIED'
   err=err or active_error(r,self.ref) or self.basis_error(r,'CONTACT_SCOPE_REVIEW')
   original_file=r.get('original_file');original=at(self.tables.get(original_file,[]),r.get('original_row'))
   quote=original.get('原因') if original_file=='小林工作账_勿扰名单.csv' and original else None
   if (original_file!='小林工作账_勿扰名单.csv' or not self.file_ok.get(original_file) or original is None or sid(original)!=source or quote!=r.get('original_quote')):err=err or 'ORIGINAL_POSITION_ACCOUNT_OR_QUOTE_MISMATCH'
   if r.get('scope')!='member_after_verified_identity':err=err or 'CONTACT_PROPAGATION_SCOPE_UNKNOWN'
   if r.get('channel_scope') not in ('all','telephone','sms'):err=err or 'CONTACT_CHANNEL_UNKNOWN'
   # A CRM quote must actually support the claimed channel, not merely name its account.
   if not err and r.get('basis_file')=='crm_member_export.csv':
    cited=at(self.tables['crm_member_export.csv'],r['basis_row']);scopes,_=self.direct_scopes(cited.get('tag',''))
    if r['channel_scope'] not in scopes and 'all' not in scopes:err='CLAIMED_SCOPE_NOT_IN_CRM_BASIS'
   self.detail(source,file,n,r,'pending' if err else 'adopted',err or 'VALID_SCOPE_CONFIRMATION',original_file=original_file,original_row=r.get('original_row'),original_quote=r.get('original_quote'))
   if not err:confirmations[(original_file,int(r['original_row']))].append((n,r))
   elif err not in ('RECORD_NOT_CURRENT','OUTSIDE_EFFECTIVE_INTERVAL','CONFIRMATION_AFTER_REFERENCE'):
    self.pending(source,file,n,r.get('original_quote'),err)
   if r.get('replaces_record_id'):
    # No automatic lifting/narrowing policy has been authorized for contact bans.
    self.pending(source,file,n,r.get('original_quote'),'CONTACT_REPLACEMENT_REQUIRES_REVIEW',replaces_record_id=r['replaces_record_id'])
  file='小林工作账_勿扰名单.csv'
  for n,row in enumerate(self.tables[file],1):
   source=sid(row)
   if source not in self.sources or event_after(row,'登记日期',self.ref):continue
   quote=row.get('原因','');scopes=[]
   for cn,c in confirmations.get((file,n),[]):
    if self.file_ok[file]:
     self.restriction(source,file,n,quote,c['channel_scope']);scopes.append(c['channel_scope'])
   direct,_=self.direct_scopes(quote)
   if self.file_ok[file]:
    for scope in direct:self.restriction(source,file,n,quote,scope);scopes.append(scope)
   if not scopes:
    self.restriction(source,file,n,quote,'unknown');self.pending(source,file,n,quote,'DNC_SCOPE_UNCONFIRMED')
   if len(set(scopes))>1:
    self.pending(source,file,n,quote,'CONTACT_SCOPE_EVIDENCE_CONFLICT')
   self.add_review(file,n,source,quote)
  file='小林工作账_回访名单.csv'
  for n,row in enumerate(self.tables[file],1):
   source=sid(row)
   if source not in self.sources or event_after(row,'回访日期',self.ref):continue
   quote='回访结果：'+row.get('回访结果','')+'\n备注：'+row.get('备注','')
   review=self.add_review(file,n,source,quote)
   if not review and (row.get('备注','').strip() not in MISSING or row.get('回访结果','').strip() not in MISSING):
    self.pending(source,file,n,quote,'UNREVIEWED_CALLBACK_MEANING');self.restriction(source,file,n,quote,'unknown')
   self.detail(source,file,n,row,'reference_only','CALLBACK_IS_NOT_VERIFIED_PURCHASE_OR_CONTACT_AUTHORIZATION')

 def read_operations(self):
  file='operational_verification.csv';ids=set()
  for n,r in enumerate(self.tables[file],1):
   rid=r.get('record_id');source=r.get('source_id')
   if not rid or rid in ids:raise ValueError('MISSING_OR_DUPLICATE_OPERATIONAL_RECORD_ID')
   ids.add(rid)
   if source not in self.sources:continue
   temporal=active_error(r,self.ref)
   if temporal in ('OUTSIDE_EFFECTIVE_INTERVAL','CONFIRMATION_AFTER_REFERENCE') or r.get('status') in ('revoked','expired','failed'):
    self.detail(source,file,n,r,'historical',temporal or 'INACTIVE_RECORD');continue
   kind=r.get('kind');basis_kind={'employee':'STAFF_REGISTER','abnormal_identity':'REGISTRATION_AUDIT'}.get(kind)
   err=None if self.file_ok[file] else 'OPERATIONAL_FILE_UNVERIFIED'
   err=err or temporal or (None if basis_kind else 'UNKNOWN_OPERATIONAL_KIND')
   err=err or self.basis_error(r,basis_kind)
   if r.get('scope') not in ('member','account'):err=err or 'OPERATIONAL_SCOPE_UNKNOWN'
   if r.get('conclusion')!='confirmed':err=err or 'OPERATIONAL_CONCLUSION_PENDING'
   self.detail(source,file,n,r,'pending' if err else 'adopted',err or 'CONFIRMED_OPERATIONAL_EXCLUSION')
   if err:self.pending(source,file,n,r.get('summary'),err,kind=kind,scope=r.get('scope'));continue
   e={'source_id':source,'kind':kind,'verification':'confirmed','source_file':file,'source_row':n,'quote':r.get('summary') or '已核验排除','rule_version':RULE_VERSION}
   self.by_source[source]['exclusions'].append((e,r['scope']))

 def policy(self,member_id,accounts,channel):
  if not member_id or not accounts:raise ValueError('MEMBER_SOURCE_RECORDS_REQUIRED')
  ids=[a.get('source_id') for a in accounts]
  if len(set(ids))!=len(ids):raise ValueError('DUPLICATE_SOURCE_ACCOUNT')
  restrictions=[];confirmed=[];excluded=[];pending=[];details=[];member_excluded=False;covered=True
  unresolved=member_id.startswith('X')
  for a in accounts:
   source=a['source_id'];entry=self.sources.get(source)
   if not entry or a.get('source_file')!=entry[0] or type(a.get('source_row')) is not int or a['source_row']!=entry[1] or a.get('raw')!=entry[2]:raise ValueError('SOURCE_ACCOUNT_PROVENANCE_MISMATCH')
   file=entry[0];state=self.by_source[source]
   restrictions.extend(state['restrictions']);pending.extend(state['pending']);details.extend(state['details'])
   if not self.covered[file]:
    covered=False;pending.append({'source_id':source,'source_file':'coverage.json','reason':'OPERATIONAL_COVERAGE_NOT_VERIFIED','rule_version':RULE_VERSION})
   # Missing contact inputs must not silently look like an empty restriction list.
   if file=='crm_member_export.csv':
    for name in ['crm_member_export.csv','小林工作账_勿扰名单.csv','小林工作账_回访名单.csv','contact_scope_confirmation.csv']:
     if not self.file_ok[name]:
      pending.append({'source_id':source,'source_file':name,'reason':'CONTACT_MATERIAL_NOT_VERIFIED','rule_version':RULE_VERSION})
   for e,scope in state['exclusions']:
    if scope=='member' and unresolved:
     pending.append({**e,'verification':'unknown','reason':'MEMBER_SCOPE_REQUIRES_VERIFIED_IDENTITY'});continue
    confirmed.append(e)
    if scope=='member':member_excluded=True
    else:excluded.append(source)
  if unresolved:pending.append({'reason':'IDENTITY_UNRESOLVED','source_ids':ids,'rule_version':RULE_VERSION})
  scopes={e['scope'] for e in restrictions}
  channels={c:'blocked' if 'all' in scopes or c in scopes else 'unknown' if 'unknown' in scopes else 'no_known_restriction' for c in CHANNELS}
  # Technical and operational gaps remain explicit even if channel text is known.
  result={'status':'unknown' if pending or 'unknown' in scopes else 'ok','member_id':member_id,'channels':channels,'channel':channel,
          'member_excluded':member_excluded,'account_exclusions':sorted(set(excluded)),'all_source_accounts_excluded':set(excluded)==set(ids),
          'excluded_from_recommendation':member_excluded or set(excluded)==set(ids),'confirmed_exclusions':confirmed,
          'pending_verifications':pending,'restriction_evidence':restrictions,'verification_coverage_complete':covered,
          'verification_coverage_notice':'无记录只表示本批未发现相应排除，不证明永非员工或异常。',
          'evidence_details':details,'reference_date':str(self.ref),'rule_version':RULE_VERSION,
          'intent_review_version':self.review_version,'intent_review_sha256':self.review_hash,
          'note_review_version':self.note_review_version,'note_review_sha256':self.note_review_hash,'note_review_state':self.note_review_state,
          'result_scope':'contact_and_operational_constraints_only; no_financial_quarantine_assessment',
          'actual_contact_authorized':False}
  return copy.deepcopy(result)

def contact_constraints(member_id,source_records,materials,channel):
 if channel not in (None,'telephone','sms'):raise ValueError('UNSUPPORTED_CONTACT_CHANNEL')
 global _CACHE
 # Immutable per-run materials from public_materials: a new object/version creates
 # a fresh index. Never cache by reference date or member_id alone.
 token=(materials.get('reference_date'),tuple(sorted(materials.get('manifest',{}).get('sha256',{}).items())),tuple((n,id(materials.get(n)),len(materials.get(n,[]))) for n in FILES))
 if _CACHE is None or _CACHE[0] is not materials or _CACHE[1]!=token:
  _CACHE=(materials,token,Snapshot(materials))
 return _CACHE[2].policy(member_id,source_records,channel)
