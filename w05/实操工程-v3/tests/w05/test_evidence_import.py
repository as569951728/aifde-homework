"""Independent input/expected cases for local evidence intake, never business proof."""
from pathlib import Path
from tempfile import TemporaryDirectory
import copy,csv,hashlib,importlib.util,json,unittest
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('evidence_import',ROOT/'customer/w05/evidence_import.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
EvidenceInbox=module.EvidenceInbox
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,d):p.write_text(json.dumps(d,ensure_ascii=False));return p
class EvidenceImportTests(unittest.TestCase):
 def setUp(self):
  self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.p=Path(self.temp.name)
  self.proof=self.p/'synthetic-proof.txt';self.proof.write_text('Synthetic evidence only, not a Qinghe business confirmation.')
  self.baseline=self.p/'review.csv'
  with self.baseline.open('w',newline='') as f:
   w=csv.writer(f);w.writerow(['问题号','原文','业务结论','证据位置','确认人','确认日期','填写状态']);w.writerow(['TXN-001','原始值保持','', '', '', '', '=IF(1,1,0)'])
  self.issue={'issue_id':'TXN-001','kind':'隔离订单','source_ids':['CRM:T1'],'original_reference':'source.csv 第1数据行；CRM:O1','original_sha256':'a'*64,'target_record_ids':['CRM:O1'],'current_handling':'quarantined'}
  self.config={'reference_date':'2026-09-01','base_snapshot':'batch-fixture-1','issues':[self.issue], 'templates':[{'id':'review','path':str(self.baseline),'sheet':None,'header_row':1,'id_column':'问题号','editable':['业务结论','证据位置','确认人','确认日期'],'ignored':['填写状态']} ]}
  self.box=EvidenceInbox.initialize(self.p/'inbox',self.config)
 def payload(self,**changes):
  d={'record_type':'transaction_correction','issue_id':'TXN-001','record_id':'E-001','record_version':'1','source_account_ids':['CRM:T1'],'original_reference':self.issue['original_reference'],'original_sha256':'a'*64,'evidence_location':str(self.proof),'evidence_sha256':sha(self.proof),'provided_by':'synthetic-provider','confirmed_by':'synthetic-business-reviewer','confirmed_at':'2026-08-31T12:00:00+08:00','valid_from':'2026-08-31','valid_until':'2026-09-02','confirmation_status':'current','scope':{'accounts':['CRM:T1'],'purpose':'synthetic correction'},'conclusion':'Fixture corrects refund to 10 cents; not applied.','replaces_record_id':'CRM:O1','replaces_version':'a'*64,'proposed_values':{'paid_cents':100,'refund_cents':10}}
  d.update(changes);return d
 def intake(self,rows=None,name='input.json',**args):
  p=write(self.p/name,rows if rows is not None else [self.payload()]);return self.box.intake(p,**args)
 def returned(self,values,filename='returned.csv'):
  with self.baseline.open(newline='') as f:rows=list(csv.DictReader(f));headers=list(rows[0])
  rows[0].update(values);p=self.p/filename
  with p.open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=headers);w.writeheader();w.writerows(rows)
  return p
 def review_args(self,**changes):
  d={'event_id':'review-1','record_id':'E-001','record_version':'1','decision':'verified','reviewer':'synthetic-project-reviewer','reviewed_at':'2026-09-01T12:00:00+08:00','basis_location':str(self.proof),'basis_sha256':sha(self.proof),'reason':'Synthetic case only'};d.update(changes);return d
 def test_receipt_never_adopts_or_closes(self):
  r=self.intake();self.assertEqual(r['counts']['received'],1);s=self.box.summary();self.assertEqual(s['records'][0]['state'],'received');self.assertEqual(s['adopted'],0);self.assertEqual(s['closed'],0)
 def test_same_file_idempotent(self):
  a=self.intake();b=self.box.intake(self.p/'input.json');self.assertTrue(b['replayed']);self.assertEqual(a['batch_id'],b['batch_id']);self.assertEqual(self.box.summary()['record_count'],1)
 def test_same_record_in_different_file_idempotent(self):
  self.intake();p=self.p/'pretty.json';p.write_text(json.dumps([self.payload()],indent=4));r=self.box.intake(p);self.assertEqual(r['counts']['duplicate'],1);self.assertEqual(self.box.summary()['record_count'],1)
 def test_record_version_conflict_blocks_issue(self):
  self.intake();r=self.intake([self.payload(conclusion='conflicting')],name='conflict.json');self.assertEqual(r['rows'][0]['code'],'RECORD_VERSION_CONFLICT');self.assertEqual(self.box.summary()['conflicted_issues'],['TXN-001'])
 def test_unknown_issue_rejected(self):self.assertEqual(self.intake([self.payload(issue_id='TXN-999')])['rows'][0]['code'],'UNKNOWN_ISSUE')
 def test_wrong_original_rejected(self):self.assertEqual(self.intake([self.payload(original_sha256='b'*64)])['rows'][0]['code'],'ORIGINAL_REFERENCE_MISMATCH')
 def test_wrong_account_rejected(self):self.assertEqual(self.intake([self.payload(source_account_ids=['CRM:OTHER'])])['rows'][0]['code'],'SOURCE_ACCOUNTS_MISMATCH')
 def test_wrong_hash_rejected(self):self.assertEqual(self.intake([self.payload(evidence_sha256='0'*64)])['rows'][0]['code'],'EVIDENCE_HASH_MISMATCH')
 def test_missing_proof_received_pending(self):
  r=self.intake([self.payload(evidence_location='missing.txt')]);self.assertEqual(r['counts']['pending'],1);self.assertEqual(self.box.summary()['records'][0]['state'],'pending')
 def test_unknown_confirmer_not_fabricated(self):
  r=self.intake([self.payload(confirmed_by='')]);self.assertEqual(r['counts']['pending'],1);self.assertIn('confirmed_by',r['rows'][0]['missing'])
 def test_expired_proof_not_eligible(self):self.assertIn('NOT_EFFECTIVE_AT_REFERENCE',self.intake([self.payload(valid_until='2026-09-01')])['rows'][0]['missing'])
 def test_failed_material_cannot_be_verified(self):
  self.intake([self.payload(confirmation_status='failed')])
  with self.assertRaisesRegex(ValueError,'MATERIAL_NOT_READY'):self.box.review(self.review_args())
 def test_correction_requires_explicit_target(self):self.assertIn('replacement',self.intake([self.payload(replaces_record_id='',replaces_version='')])['rows'][0]['missing'])
 def test_wrong_replacement_rejected(self):self.assertEqual(self.intake([self.payload(replaces_record_id='CRM:OTHER')])['rows'][0]['code'],'REPLACEMENT_TARGET_MISMATCH')
 def test_mixed_input_preserves_row_report(self):
  r=self.intake([self.payload(),self.payload(record_id='E-002',issue_id='NO'),self.payload(record_id='E-003',confirmed_by='')]);self.assertEqual(r['counts'],{'received':1,'pending':1,'rejected':1,'blank':0,'unchanged':0,'duplicate':0});self.assertEqual([x['row'] for x in r['rows']],[1,2,3])
 def test_blank_return_is_not_confirmation(self):
  r=self.box.intake(self.baseline,template_id='review');self.assertEqual(r['counts']['blank'],1);self.assertEqual(self.box.summary()['record_count'],0)
 def test_source_column_edit_rejected(self):
  p=self.returned({'原文':'modified','业务结论':'agree'});self.assertEqual(self.box.intake(p,template_id='review')['rows'][0]['code'],'PROTECTED_CELL_CHANGED')
 def test_missing_row_reported(self):
  p=self.p/'missing.csv';p.write_text(self.baseline.read_text().splitlines()[0]+'\n');r=self.box.intake(p,template_id='review');self.assertEqual(r['missing_issue_ids'],['TXN-001']);self.assertEqual(self.box.summary()['closed'],0)
 def test_return_is_untrusted_business_claim(self):
  p=self.returned({'业务结论':'通过','证据位置':str(self.proof),'确认人':'claimed','确认日期':'2026-09-01'});r=self.box.intake(p,template_id='review');self.assertEqual(r['counts']['pending'],1);self.assertIn('STRUCTURED_EVIDENCE_REQUIRED',r['rows'][0]['missing'])
 def test_formula_in_business_field_rejected(self):
  p=self.returned({'业务结论':'=HYPERLINK("http://example.invalid")'});self.assertEqual(self.box.intake(p,template_id='review')['rows'][0]['code'],'BUSINESS_FORMULA_NOT_ALLOWED')
 def test_original_formula_not_executed(self):
  r=self.box.intake(self.baseline,template_id='review');self.assertEqual(r['counts']['blank'],1)
 def test_csv_quoted_newlines_and_bom(self):
  p=self.returned({'业务结论':'继续待核\n需要新依据'});p.write_bytes(b'\xef\xbb\xbf'+p.read_bytes());r=self.box.intake(p,template_id='review');self.assertEqual(r['counts']['pending'],1)
 def test_template_snapshot_independent_of_original_file(self):
  self.baseline.write_text('modified after registration');p=self.p/'returns.csv';p.write_text('问题号,原文,业务结论,证据位置,确认人,确认日期,填写状态\nTXN-001,原始值保持,待核,,,,\n');self.assertEqual(self.box.intake(p,template_id='review')['counts']['pending'],1)
 def test_changed_template_snapshot_detected(self):
  p=next((self.p/'inbox/templates').glob('*'));p.write_text('tamper')
  with self.assertRaisesRegex(ValueError,'TEMPLATE_CHANGED'):self.box.intake(self.baseline,template_id='review')
 def test_verified_is_separate_from_adopted(self):
  self.intake();r=self.box.review(self.review_args());self.assertEqual(r['state'],'verified');self.assertEqual(self.box.summary()['adopted'],0)
 def test_review_needs_evidence(self):
  self.intake()
  with self.assertRaisesRegex(ValueError,'REVIEW_BASIS_REQUIRED'):self.box.review(self.review_args(basis_location=''))
 def test_repeated_review_event_idempotent(self):
  self.intake();a=self.box.review(self.review_args());b=self.box.review(self.review_args());self.assertEqual(a,b)
 def test_review_event_id_conflict_rejected(self):
  self.intake();self.box.review(self.review_args())
  with self.assertRaisesRegex(ValueError,'EVENT_ID_CONFLICT'):self.box.review(self.review_args(reason='changed'))
 def test_pending_cannot_export_adoption_plan(self):
  self.intake()
  with self.assertRaisesRegex(ValueError,'NOT_VERIFIED'):self.box.plan([['E-001','1']],self.p/'plan')
 def test_plan_is_new_immutable_handoff_not_activation(self):
  self.intake();self.box.review(self.review_args());r=self.box.plan([['E-001','1']],self.p/'plan');self.assertEqual(r['state'],'proposed_change_package');self.assertFalse(r['runtime_activated']);self.assertEqual(self.box.summary()['closed'],0)
  with self.assertRaisesRegex(ValueError,'NEW_OUTPUT_REQUIRED'):self.box.plan([['E-001','1']],self.p/'plan')
 def test_conflicting_evidence_blocks_plan(self):
  self.intake();self.box.review(self.review_args());self.intake([self.payload(conclusion='conflict')],name='conflict.json')
  with self.assertRaisesRegex(ValueError,'ISSUE_CONFLICT_PENDING'):self.box.plan([['E-001','1']],self.p/'plan')
 def test_adopt_and_close_are_not_review_decisions(self):
  self.intake()
  for value in ['adopted','reconciled','closed']:
   with self.assertRaisesRegex(ValueError,'UNSUPPORTED_REVIEW_DECISION'):self.box.review(self.review_args(decision=value))
 def test_all_raw_receipts_retained(self):
  p=write(self.p/'bad.json',[self.payload(evidence_sha256='0'*64)]);data=p.read_bytes();r=self.box.intake(p);self.assertEqual(Path(r['source_archive']).read_bytes(),data)
 def test_newer_date_never_overwrites_existing(self):
  self.intake();r=self.intake([self.payload(record_version='2',confirmed_at='2026-12-01')],name='newer.json');self.assertEqual(r['rows'][0]['code'],'VERSION_REPLACEMENT_REQUIRED');self.assertEqual(self.box.summary()['record_count'],1)
 def test_initialize_existing_refused(self):
  with self.assertRaisesRegex(ValueError,'NEW_INBOX_REQUIRED'):EvidenceInbox.initialize(self.p/'inbox',self.config)
 def test_input_does_not_change_live_business_files(self):
  before=self.baseline.read_bytes();self.intake();self.assertEqual(self.baseline.read_bytes(),before);self.assertEqual(self.box.summary()['runtime_activated'],False)
class EvidenceImportEdgeTests(EvidenceImportTests):
 # Run only additional methods here; shared setup/helpers are reused below.
 def test_plan_carries_review_evidence(self):
  self.intake();self.box.review(self.review_args());d=self.box.plan([['E-001','1']],self.p/'plan');self.assertEqual(len(d['review_events']),1)
  event=d['review_events'][0];self.assertEqual(event['request']['reviewer'],'synthetic-project-reviewer');self.assertEqual(sha(self.p/'plan'/event['basis_file']),sha(self.proof))
 def test_structured_csv_bad_row_does_not_drop_valid_row(self):
  records=[self.payload(),self.payload(record_id='E-002')];headers=list(records[0]);p=self.p/'structured.csv'
  with p.open('w',newline='') as f:
   w=csv.DictWriter(f,fieldnames=headers);w.writeheader()
   for i,r in enumerate(records):
    row={k:json.dumps(v) if isinstance(v,(dict,list)) else v for k,v in r.items()}
    if i==1:row['source_account_ids']='invalid-json'
    w.writerow(row)
  d=self.box.intake(p);self.assertEqual(d['counts']['received'],1);self.assertEqual(d['counts']['rejected'],1)
 def test_malformed_source_ids_rejected_per_row(self):
  d=self.intake([self.payload(source_account_ids=['CRM:T1',4]),self.payload(record_id='E-002')]);self.assertEqual(d['counts']['rejected'],1);self.assertEqual(d['counts']['received'],1)
 def test_unknown_scope_cannot_verify(self):
  self.assertIn('SCOPE_REQUIRED',self.intake([self.payload(scope='unknown')])['rows'][0]['missing'])
 def test_invalid_confirmation_date_cannot_verify(self):
  self.assertIn('VALID_DATES_REQUIRED',self.intake([self.payload(confirmed_at='2026-08-31garbage')])['rows'][0]['missing'])
 def test_xlsx_return_preserves_dates_and_formula(self):
  import openpyxl
  from datetime import datetime
  p=self.p/'base.xlsx';w=openpyxl.Workbook();s=w.active;s.title='核对';s.append(['title']);s.append(['问题号','原日期','业务结论','填写状态']);s.append(['TXN-001',datetime(2026,8,31),'','=IF(1,1,0)']);w.save(p);w.close()
  config=copy.deepcopy(self.config);config['templates']=[{'id':'xlsx','path':str(p),'sheet':'核对','header_row':2,'id_column':'问题号','editable':['业务结论'],'ignored':['填写状态']}]
  box=EvidenceInbox.initialize(self.p/'xlsx-inbox',config);self.assertEqual(box.intake(p,template_id='xlsx')['counts']['blank'],1)
  w=openpyxl.load_workbook(p);w['核对']['C3']='继续待核';ret=self.p/'returned.xlsx';w.save(ret);w.close();self.assertEqual(box.intake(ret,template_id='xlsx')['counts']['pending'],1)
 def test_explicit_next_version_not_auto_superseded(self):
  self.intake();self.box.review(self.review_args());r=self.intake([self.payload(record_version='2',replaces_record_id='E-001',replaces_version='1')],name='v2.json');self.assertEqual(r['counts']['received'],1)
  self.assertEqual([x['state'] for x in self.box.summary()['records']],['verified','received'])
  with self.assertRaisesRegex(ValueError,'MULTIPLE_MATERIALS_REQUIRE_REVIEW'):self.box.plan([['E-001','1']],self.p/'old-plan')
 def test_edited_config_detected(self):
  p=self.p/'inbox/config.json';d=json.loads(p.read_text());d['reference_date']='2099-01-01';write(p,d)
  with self.assertRaisesRegex(ValueError,'CONFIG_CHANGED'):EvidenceInbox(self.p/'inbox')
 def test_bad_json_archived_as_rejected_batch(self):
  p=self.p/'broken.json';p.write_text('{broken');r=self.box.intake(p);self.assertEqual(r['counts']['rejected'],1);self.assertEqual(Path(r['source_archive']).read_text(),'{broken')
 def test_archive_tamper_blocks_verified_export(self):
  self.intake();self.box.review(self.review_args());(self.p/'inbox/archive'/sha(self.proof)).write_text('tampered')
  with self.assertRaisesRegex(ValueError,'ARCHIVE_CHANGED'):self.box.plan([['E-001','1']],self.p/'plan')
 def test_concurrent_imports_count_once(self):
  from concurrent.futures import ThreadPoolExecutor
  p=write(self.p/'concurrent.json',[self.payload()])
  with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(lambda _:EvidenceInbox(self.p/'inbox').intake(p),range(2)))
  self.assertEqual(self.box.summary()['record_count'],1);self.assertEqual(sum(x['replayed'] for x in r),1)
 def test_import_parses_archived_bytes_not_changed_source(self):
  p=write(self.p/'race.json',[self.payload()]);original=self.box.archive
  def archive_then_change(path):
   result=original(path)
   if Path(path).resolve()==p.resolve():write(p,[self.payload(issue_id='UNKNOWN')])
   return result
  self.box.archive=archive_then_change;r=self.box.intake(p);self.assertEqual(r['counts']['received'],1)
 def test_evidence_hash_checked_on_archived_content(self):
  original=self.box.archive
  def change_before_archive(path):
   if Path(path)==self.proof:self.proof.write_text('changed after initial hash')
   return original(path)
  self.box.archive=change_before_archive;self.assertEqual(self.intake()['rows'][0]['code'],'EVIDENCE_HASH_MISMATCH')
 def test_existing_baseline_followup_not_new_evidence(self):
  p=self.returned({'业务结论':'历史访谈：未掌握新增凭据'},'historical.csv');config=copy.deepcopy(self.config);config['templates'][0]['path']=str(p)
  box=EvidenceInbox.initialize(self.p/'history-inbox',config);r=box.intake(p,template_id='review');self.assertEqual(r['counts']['unchanged'],1);self.assertEqual(box.summary()['record_count'],0)
 def test_changed_return_after_historical_baseline_is_new_claim(self):
  p=self.returned({'业务结论':'历史记录'},'historical.csv');config=copy.deepcopy(self.config);config['templates'][0]['path']=str(p);box=EvidenceInbox.initialize(self.p/'history-inbox',config)
  r=box.intake(self.returned({'业务结论':'补充新说明'}),template_id='review');self.assertEqual(r['counts']['pending'],1)
# Move additional cases onto the original class so inherited tests are not counted twice.
for name,method in list(EvidenceImportEdgeTests.__dict__.items()):
 if name.startswith('test_'):setattr(EvidenceImportTests,name,method)
del EvidenceImportEdgeTests
if __name__=='__main__':unittest.main()
