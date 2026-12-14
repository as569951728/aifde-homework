"""Local, append-only evidence intake. Receipt/review/plan never activate runtime data.

SQLite transactions make repeated imports and event IDs idempotent. Files are
content-addressed and retained byte-for-byte. Original business tables are only
read; returned claims remain pending until separately recorded project review.
"""
from pathlib import Path
from datetime import datetime,date,timezone
import csv,hashlib,json,os,shutil,sqlite3,tempfile
from contextlib import contextmanager

VERSION='qinghe-evidence-intake-1'
def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(value):return hashlib.sha256(canonical(value).encode()).hexdigest()
def file_hash(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
def cell(value):
 if value is None:return ''
 if isinstance(value,(datetime,date)):return value.isoformat()
 return str(value)
def date_value(value):
 value=str(value)
 return datetime.fromisoformat(value).date() if 'T' in value or ' ' in value else date.fromisoformat(value)
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
def table(path,sheet=None,header_row=1,file_format=None):
 path=Path(path)
 if (file_format or path.suffix.lower())=='.xlsx':
  import openpyxl
  stream=path.open('rb');book=openpyxl.load_workbook(stream,read_only=True,data_only=False)
  try:
   if sheet not in book.sheetnames:raise ValueError('SHEET_NOT_FOUND')
   rows=[[cell(v) for v in r] for r in book[sheet].iter_rows(values_only=True)]
  finally:book.close();stream.close()
 else:
  with path.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.reader(f))
 if len(rows)<header_row:raise ValueError('HEADER_MISSING')
 header=rows[header_row-1]
 while header and not header[-1]:header.pop()
 if not header or len(header)!=len(set(header)) or '' in header:raise ValueError('HEADER_INVALID')
 result=[]
 for n,row in enumerate(rows[header_row:],header_row+1):
  if not any(row):continue
  if len(row)>len(header) and any(row[len(header):]):raise ValueError('EXTRA_CELLS')
  result.append((n,dict(zip(header,(row+['']*len(header))[:len(header)]))))
 return header,result

class EvidenceInbox:
 @classmethod
 def initialize(cls,directory,config):
  directory=Path(directory).resolve()
  if directory.exists():raise ValueError('NEW_INBOX_REQUIRED')
  config=json.loads(canonical(config));issues=config['issues'];ids=[x['issue_id'] for x in issues]
  if len(ids)!=len(set(ids)):raise ValueError('DUPLICATE_ISSUE')
  date_value(config['reference_date'])
  if not config['base_snapshot']:raise ValueError('BASE_SNAPSHOT_REQUIRED')
  for issue in issues:
   for key in ['issue_id','kind','source_ids','original_reference','original_sha256','target_record_ids']:
    if key not in issue:raise ValueError('INCOMPLETE_ISSUE:'+key)
  templates=[]
  for t in config.get('templates',[]):
   source=Path(t['path']);header,rows=table(source,t.get('sheet'),t.get('header_row',1))
   if t['id_column'] not in header or not set(t['editable']).issubset(header):raise ValueError('TEMPLATE_COLUMNS_INVALID')
   row_ids=[r[t['id_column']] for _,r in rows]
   if len(row_ids)!=len(set(row_ids)) or not set(row_ids).issubset(ids):raise ValueError('TEMPLATE_ISSUES_INVALID')
   templates.append((t,source.read_bytes(),header))
  if len({t['id'] for t,_,_ in templates})!=len(templates):raise ValueError('DUPLICATE_TEMPLATE_ID')
  directory.parent.mkdir(parents=True,exist_ok=True)
  staging=Path(tempfile.mkdtemp(prefix=directory.name+'-init-',dir=directory.parent))
  try:
   (staging/'templates').mkdir();(staging/'archive').mkdir()
   config['version']=VERSION;config['created_at']=now()
   for n,(t,raw,header) in enumerate(templates):
    suffix=Path(t['path']).suffix.lower();rel='templates/'+str(n)+suffix
    (staging/rel).write_bytes(raw);t.update(original_path=t['path'],path=rel,sha256=hashlib.sha256(raw).hexdigest(),headers=header)
   con=sqlite3.connect(staging/'inbox.sqlite3')
   con.executescript('''
    CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    CREATE TABLE batches(id TEXT PRIMARY KEY,input_sha TEXT NOT NULL,report TEXT NOT NULL);
    CREATE TABLE records(record_id TEXT,version TEXT,issue_id TEXT,payload_sha TEXT,payload TEXT,state TEXT,missing TEXT,PRIMARY KEY(record_id,version));
    CREATE TABLE events(id TEXT PRIMARY KEY,request_sha TEXT NOT NULL,request TEXT NOT NULL,result TEXT NOT NULL);
    CREATE TABLE conflicts(issue_id TEXT,record_id TEXT,version TEXT,batch_id TEXT,reason TEXT,UNIQUE(issue_id,record_id,version,batch_id));
   ''')
   con.execute('INSERT INTO meta VALUES (?,?)',('config_sha',digest(config)));con.commit();con.close();save(staging/'config.json',config)
   staging.rename(directory)
  except BaseException:
   shutil.rmtree(staging,ignore_errors=True);raise
  return cls(directory)

 def __init__(self,directory):
  self.directory=Path(directory).resolve();self.config=json.loads((self.directory/'config.json').read_text())
  with self.connect() as con:
   if con.execute('SELECT value FROM meta WHERE key=?',('config_sha',)).fetchone()[0]!=digest(self.config):raise ValueError('CONFIG_CHANGED')
  self.issues={i['issue_id']:i for i in self.config['issues']};self.templates={t['id']:t for t in self.config.get('templates',[])}
 @contextmanager
 def connect(self):
  con=sqlite3.connect(self.directory/'inbox.sqlite3',timeout=30);con.row_factory=sqlite3.Row
  try:
   with con:yield con
  finally:con.close()
 def archive(self,path):
  raw=Path(path).read_bytes();key=hashlib.sha256(raw).hexdigest();target=self.directory/'archive'/key
  fd,temp=tempfile.mkstemp(prefix='archive-',dir=self.directory/'archive')
  try:
   with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
   try:os.link(temp,target)
   except FileExistsError:
    if target.read_bytes()!=raw:raise ValueError('ARCHIVE_CHANGED')
  finally:Path(temp).unlink(missing_ok=True)
  return str(target),key
 def _proof(self,location,expected,base):
  if not location:return None,'EVIDENCE_MISSING'
  if '://' in str(location):return None,'LOCAL_EVIDENCE_REQUIRED'
  p=Path(location);p=p if p.is_absolute() else base/p
  if not p.is_file():return None,'EVIDENCE_MISSING'
  if not expected:return None,'EVIDENCE_HASH_REQUIRED'
  if file_hash(p)!=expected:return None,'EVIDENCE_HASH_MISMATCH'
  archived,actual=self.archive(p)
  if actual!=expected:return None,'EVIDENCE_HASH_MISMATCH'
  return archived,None
 def _returned(self,path,template_id,file_format=None):
  t=self.templates.get(template_id)
  if t is None:raise ValueError('UNKNOWN_TEMPLATE')
  original=self.directory/t['path']
  if file_hash(original)!=t['sha256']:raise ValueError('TEMPLATE_CHANGED')
  headers,base=table(original,t.get('sheet'),t.get('header_row',1))
  # CSV exports contain their header on row 1; XLSX uses the original header row.
  fmt=file_format or Path(path).suffix.lower()
  rh,rows=table(path,t.get('sheet'),t.get('header_row',1) if fmt=='.xlsx' else 1,fmt)
  if rh!=headers:raise ValueError('RETURN_COLUMNS_MISMATCH')
  baseline={r[t['id_column']]:r for _,r in base};seen=set();result=[]
  for row_num,row in rows:
   issue_id=row[t['id_column']];error=None
   if issue_id not in baseline:error='UNKNOWN_ISSUE'
   elif issue_id in seen:error='DUPLICATE_RETURN_ISSUE'
   elif any(row[k]!=baseline[issue_id][k] for k in headers if k not in t['editable']+t.get('ignored',[])):error='PROTECTED_CELL_CHANGED'
   elif any(row[k].lstrip().startswith('=') for k in t['editable']):error='BUSINESS_FORMULA_NOT_ALLOWED'
   seen.add(issue_id)
   if error:result.append((row_num,None,error));continue
   returned={k:row[k] for k in t['editable']}
   if not any(returned.values()):result.append((row_num,None,'BLANK_RETURN'));continue
   if returned=={k:baseline[issue_id][k] for k in t['editable']}:result.append((row_num,None,'UNCHANGED_BASELINE'));continue
   issue=self.issues[issue_id]
   d={'record_type':'business_review','issue_id':issue_id,'record_id':'RETURN-'+digest([template_id,issue_id])[:24],
    'record_version':digest(returned),'source_account_ids':issue['source_ids'],'original_reference':issue['original_reference'],
    'original_sha256':issue['original_sha256'],'returned_fields':returned,'template_id':template_id}
   result.append((row_num,d,None))
  return result,sorted(set(baseline)-seen)
 def _validate(self,record,base,con):
  if not isinstance(record,dict):return 'INVALID_RECORD',[],None
  d=json.loads(canonical(record));iid=d.get('issue_id');issue=self.issues.get(iid)
  if not issue:return 'UNKNOWN_ISSUE',[],None
  if any(k in d for k in ['state','adopted','closed','runtime_activated']):return 'STATE_FIELD_NOT_ALLOWED',[],None
  if not all(isinstance(d.get(k),str) and 0<len(d[k])<=200 for k in ['record_id','record_version']):return 'RECORD_KEY_REQUIRED',[],None
  if d.get('original_reference')!=issue['original_reference'] or d.get('original_sha256')!=issue['original_sha256']:return 'ORIGINAL_REFERENCE_MISMATCH',[],None
  if not isinstance(d.get('source_account_ids'),list) or not all(isinstance(x,str) and x for x in d['source_account_ids']) or sorted(d['source_account_ids'])!=sorted(issue['source_ids']):return 'SOURCE_ACCOUNTS_MISMATCH',[],None
  kinds={'客户意愿':{'contact_confirmation'},'客户备注':{'contact_confirmation'},'隔离订单':{'transaction_correction','source_account_evidence'},'历史账户引用':{'identity_review','source_account_evidence'}}
  typ=d.get('record_type')
  if typ not in kinds.get(issue['kind'],set())|{'business_review'}:return 'RECORD_TYPE_MISMATCH',[],None
  if typ=='business_review':return None,['STRUCTURED_EVIDENCE_REQUIRED'],d
  missing=[k for k in ['provided_by','confirmed_by','confirmed_at','valid_from','scope','conclusion'] if not d.get(k)]
  if not isinstance(d.get('scope'),dict) or not d['scope']:missing.append('SCOPE_REQUIRED')
  if d.get('confirmation_status') not in ['current','success']:missing.append('STATUS_NOT_EFFECTIVE')
  ref=date_value(self.config['reference_date'])
  try:
   if d.get('confirmed_at'):date_value(d['confirmed_at'])
   start=date_value(d.get('valid_from',''))
   end=date_value(d['valid_until']) if d.get('valid_until') else None
   if start>ref or (end is not None and (ref>=end or end<=start)):missing.append('NOT_EFFECTIVE_AT_REFERENCE')
  except (ValueError,TypeError):missing.append('VALID_DATES_REQUIRED')
  replacement=d.get('replaces_record_id');replaced_version=d.get('replaces_version')
  prior=con.execute('SELECT * FROM records WHERE record_id=? AND version<>?',(d['record_id'],d['record_version'])).fetchall()
  if prior and typ!='business_review':
   if replacement!=d['record_id'] or not any(r['version']==replaced_version for r in prior):return 'VERSION_REPLACEMENT_REQUIRED',[],None
  if typ=='transaction_correction' and (not replacement or not replaced_version):missing.append('replacement')
  if replacement and replaced_version:
   known=con.execute('SELECT issue_id FROM records WHERE record_id=? AND version=?',(replacement,replaced_version)).fetchone()
   original_ok=replacement in issue['target_record_ids'] and replaced_version==issue['original_sha256']
   if not original_ok and (not known or known['issue_id']!=iid):return 'REPLACEMENT_TARGET_MISMATCH',[],None
  evidence,error=self._proof(d.get('evidence_location'),d.get('evidence_sha256'),base)
  if error=='EVIDENCE_HASH_MISMATCH':return error,[],None
  if error:missing.append(error)
  else:d['evidence_archive']=evidence
  # Content is retained as a claim, not converted into runtime Restriction/order/identity records.
  if typ=='transaction_correction':
   values=d.get('proposed_values',{})
   if not isinstance(values,dict) or not all(type(values.get(k)) is int and values[k]>=0 for k in ['paid_cents','refund_cents']):missing.append('CORRECTED_CENTS_REQUIRED')
   elif values['refund_cents']>values['paid_cents']:missing.append('CORRECTION_STILL_INVALID')
  return None,sorted(set(missing)),d

 def intake(self,path,template_id=None):
  path=Path(path).resolve();archive,input_sha=self.archive(path);batch_id=digest([input_sha,template_id or 'structured',digest(self.config)])
  with self.connect() as con:
   con.execute('BEGIN IMMEDIATE')
   previous=con.execute('SELECT report FROM batches WHERE id=?',(batch_id,)).fetchone()
   if previous:
    out=json.loads(previous['report']);out['replayed']=True;return out
   try:
    if template_id:incoming,missing_ids=self._returned(Path(archive),template_id,path.suffix.lower())
    elif path.suffix.lower()=='.json':
     data=json.loads(Path(archive).read_text(encoding='utf-8-sig'))
     if not isinstance(data,list):raise ValueError('JSON_ARRAY_REQUIRED')
     incoming=[(i,d,None) for i,d in enumerate(data,1)];missing_ids=[]
    elif path.suffix.lower()=='.csv':
     _,rows=table(Path(archive),file_format='.csv');incoming=[];missing_ids=[]
     for i,row in rows:
      try:
       for k in ['source_account_ids','scope','proposed_values']:
        if row.get(k):row[k]=json.loads(row[k])
       incoming.append((i,row,None))
      except (ValueError,TypeError):incoming.append((i,None,'ROW_JSON_INVALID'))
    else:raise ValueError('FORMAT_OR_TEMPLATE_REQUIRED')
   except (ValueError,KeyError,TypeError,csv.Error) as exc:
    if str(exc)=='TEMPLATE_CHANGED':raise
    incoming=[(0,None,'FILE_INVALID:'+str(exc))];missing_ids=[]
   counts={k:0 for k in ['received','pending','rejected','blank','unchanged','duplicate']};rows=[]
   for row_num,record,error in incoming:
    result={'row':row_num,'issue_id':record.get('issue_id') if isinstance(record,dict) else None};d=None;missing=[]
    if error in ['BLANK_RETURN','UNCHANGED_BASELINE']:status='blank' if error=='BLANK_RETURN' else 'unchanged';code=error
    else:
     if not error:
      try:error,missing,d=self._validate(record,path.parent,con)
      except (ValueError,TypeError,KeyError):error='INVALID_RECORD_FIELDS'
     if error:status='rejected';code=error
     else:
      payload_sha=digest(d);prior=con.execute('SELECT * FROM records WHERE record_id=? AND version=?',(d['record_id'],d['record_version'])).fetchone()
      if prior:
       if prior['payload_sha']==payload_sha:status='duplicate';code='SAME_RECORD_VERSION'
       else:
        status='rejected';code='RECORD_VERSION_CONFLICT'
        con.execute('INSERT OR IGNORE INTO conflicts VALUES (?,?,?,?,?)',(prior['issue_id'],d['record_id'],d['record_version'],batch_id,code))
      else:
       status='pending' if missing else 'received';code='AWAITING_EVIDENCE' if missing else 'AWAITING_PROJECT_REVIEW'
       con.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?)',(d['record_id'],d['record_version'],d['issue_id'],payload_sha,canonical(d),status,canonical(missing)))
      result.update(record_id=d['record_id'],record_version=d['record_version'])
    counts[status]+=1;result.update(status=status,code=code,missing=missing);rows.append(result)
   report={'version':VERSION,'batch_id':batch_id,'received_at':now(),'input_path':str(path),'input_sha256':input_sha,'source_archive':archive,'template_id':template_id,'rows_total':len(rows),'counts':counts,'rows':rows,'missing_issue_ids':missing_ids,'replayed':False,'runtime_activated':False,'business_cases_closed':0}
   con.execute('INSERT INTO batches VALUES (?,?,?)',(batch_id,input_sha,canonical(report)))
  return report

 def review(self,request):
  request=json.loads(canonical(request));decision=request.get('decision')
  if decision not in ['verified','pending','rejected']:raise ValueError('UNSUPPORTED_REVIEW_DECISION')
  if not all(request.get(k) for k in ['event_id','reviewer','reviewed_at','reason']):raise ValueError('REVIEW_METADATA_REQUIRED')
  date_value(request['reviewed_at']);event=request['event_id'];request_sha=digest(request)
  with self.connect() as con:
   con.execute('BEGIN IMMEDIATE');prior=con.execute('SELECT * FROM events WHERE id=?',(event,)).fetchone()
   if prior:
    if prior['request_sha']!=request_sha:raise ValueError('EVENT_ID_CONFLICT')
    return json.loads(prior['result'])
   row=con.execute('SELECT * FROM records WHERE record_id=? AND version=?',(request['record_id'],request['record_version'])).fetchone()
   if not row:raise ValueError('RECORD_NOT_FOUND')
   evidence,error=self._proof(request.get('basis_location'),request.get('basis_sha256'),Path.cwd())
   if error:raise ValueError('REVIEW_BASIS_REQUIRED:'+error)
   if decision=='verified':
    if json.loads(row['missing']):raise ValueError('MATERIAL_NOT_READY')
    if con.execute('SELECT 1 FROM conflicts WHERE issue_id=?',(row['issue_id'],)).fetchone():raise ValueError('ISSUE_CONFLICT_PENDING')
    payload=json.loads(row['payload']);p=Path(payload['evidence_archive'])
    if file_hash(p)!=payload['evidence_sha256']:raise ValueError('ARCHIVE_CHANGED')
   result={'record_id':row['record_id'],'record_version':row['version'],'issue_id':row['issue_id'],'state':decision,'reviewer':request['reviewer'],'reviewed_at':request['reviewed_at'],'basis_archive':evidence,'event_id':event,'runtime_activated':False,'case_closed':False}
   con.execute('UPDATE records SET state=? WHERE record_id=? AND version=?',(decision,row['record_id'],row['version']))
   con.execute('INSERT INTO events VALUES (?,?,?,?)',(event,request_sha,canonical(request),canonical(result)))
  return result

 def plan(self,keys,output):
  output=Path(output).resolve()
  if output.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
  if not keys or len({tuple(k) for k in keys})!=len(keys):raise ValueError('UNIQUE_SELECTION_REQUIRED')
  selected=[]
  with self.connect() as con:
   con.execute('BEGIN IMMEDIATE')
   for rid,version in keys:
    row=con.execute('SELECT * FROM records WHERE record_id=? AND version=?',(rid,version)).fetchone()
    if not row or row['state']!='verified':raise ValueError('NOT_VERIFIED')
    if con.execute('SELECT 1 FROM conflicts WHERE issue_id=?',(row['issue_id'],)).fetchone():raise ValueError('ISSUE_CONFLICT_PENDING')
    payload=json.loads(row['payload']);prior=con.execute('SELECT * FROM records WHERE issue_id=? AND NOT (record_id=? AND version=?) AND state<>?',(row['issue_id'],rid,version,'rejected')).fetchall()
    # A prior version may be replaced explicitly, never by timestamp alone.
    if any((p['record_id'],p['version'])!=(payload.get('replaces_record_id'),payload.get('replaces_version')) for p in prior):raise ValueError('MULTIPLE_MATERIALS_REQUIRE_REVIEW')
    if file_hash(payload['evidence_archive'])!=payload['evidence_sha256']:raise ValueError('ARCHIVE_CHANGED')
    selected.append(payload)
   if len({d['issue_id'] for d in selected})!=len(selected):raise ValueError('ONE_ACTIVE_MATERIAL_PER_ISSUE_REQUIRED')
   review_events=[]
   for event in con.execute('SELECT * FROM events ORDER BY rowid'):
    req=json.loads(event['request']);res=json.loads(event['result'])
    if [req['record_id'],req['record_version']] in keys:
     if file_hash(res['basis_archive'])!=req['basis_sha256']:raise ValueError('REVIEW_ARCHIVE_CHANGED')
     review_events.append({'request':req,'result':res,'request_sha256':event['request_sha'],'basis_file':'evidence/'+req['basis_sha256']})
   output.parent.mkdir(parents=True,exist_ok=True);staging=Path(tempfile.mkdtemp(prefix=output.name+'-staging-',dir=output.parent))
   try:
    (staging/'evidence').mkdir()
    for d in selected:
     target='evidence/'+d['evidence_sha256'];shutil.copyfile(d['evidence_archive'],staging/target);d['evidence_archive']=target
    for event in review_events:shutil.copyfile(event['result']['basis_archive'],staging/event['basis_file'])
    manifest={'review_events':review_events,'version':VERSION,'state':'proposed_change_package','base_snapshot':self.config['base_snapshot'],'reference_date':self.config['reference_date'],'inbox_config_sha256':digest(self.config),'records':selected,'runtime_activated':False,'adopted':False,'recomputed':False,'reconciled':False,'cases_closed':False,'next_required':['type_specific_business_contract_review','new_source_or_rule_snapshot','fresh_prepare_and_bind','independent_recompute_and_reconciliation','record_adoption_and_business_review'],'meaning':'Project review is recorded; this package alone is not a runtime input and does not supersede live facts.'}
    save(staging/'manifest.json',manifest);staging.rename(output)
   except BaseException:shutil.rmtree(staging,ignore_errors=True);raise
  return manifest

 def summary(self):
  with self.connect() as con:
   records=[{'record_id':r['record_id'],'record_version':r['version'],'issue_id':r['issue_id'],'state':r['state'],'missing':json.loads(r['missing'])} for r in con.execute('SELECT * FROM records ORDER BY issue_id,record_id,version')]
   return {'version':VERSION,'registered_issues':len(self.issues),'record_count':len(records),'batch_count':con.execute('SELECT COUNT(*) FROM batches').fetchone()[0],'review_event_count':con.execute('SELECT COUNT(*) FROM events').fetchone()[0],'records':records,'conflicted_issues':[r[0] for r in con.execute('SELECT DISTINCT issue_id FROM conflicts ORDER BY issue_id')],'adopted':0,'closed':0,'runtime_activated':False}
