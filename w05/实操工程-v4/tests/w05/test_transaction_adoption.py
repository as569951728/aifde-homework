from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util,json,copy,unittest
ROOT=Path(__file__).resolve().parents[2]
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
f=load('adoption_fixture',Path(__file__).with_name('adoption_fixture.py'));m=load('transaction_adoption',ROOT/'customer/w05/transaction_adoption.py')
from fde_product.w05.records import read_csv,read_json,dump,sha
class AdoptionTests(unittest.TestCase):
 def setUp(self):
  self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.fixture=f.make(self.root/'fixture');self.args=f.package(self.fixture);self.out=self.root/'run';self.expected=self.root/'expected.json';dump(self.expected,{'query':{'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'dormant_days':60,'channel':'telephone'},'expected':{'before':{},'after':{}},'kind':'synthetic_independent_expected'})
 def create(self,**changes):return m.AdoptionRun.create(**{**self.args,'expectation':str(self.expected),'output':str(self.out),**changes})
 def test_stage_restores_only_corrected_order(self):
  r=self.create();orders=read_csv(self.out/'inputs/cleaned/orders.csv');self.assertEqual(len(orders),4);a=next(x for x in orders if x['order_id']=='SYN-O4');self.assertEqual((int(a['paid_cents']),int(a['refund_cents'])),(10000,2000));self.assertEqual(r.status()['state'],'staged')
 def test_original_raw_and_cleaned_unchanged(self):
  raw=Path(self.args['base']['raw'])/'crm_order_export.csv';clean=Path(self.args['base']['w04_cleaned'])/'orders.csv';before=(sha(raw),sha(clean));self.create();self.assertEqual((sha(raw),sha(clean)),before)
 def test_existing_accepted_rows_unchanged(self):
  before=read_csv(Path(self.args['base']['w04_cleaned'])/'orders.csv');self.create();after=read_csv(self.out/'inputs/cleaned/orders.csv');self.assertEqual(after[:3],before)
 def test_remaining_quarantine_keeps_original(self):
  before=read_json(self.args['base']['service_inputs']['quarantine']);self.create();after=read_json(self.out/'inputs/quarantine.json');self.assertEqual(after,[before[1]])
 def test_new_raw_changes_only_two_money_fields(self):
  before=read_csv(Path(self.args['base']['raw'])/'crm_order_export.csv');self.create();after=read_csv(self.out/'inputs/raw/crm_order_export.csv');self.assertEqual(before[:3]+before[4:],after[:3]+after[4:]);d={k for k in before[3] if before[3][k]!=after[3][k]};self.assertEqual(d,{'amt_rfd'});self.assertEqual(after[3]['amt_rfd'],'20.00')
 def test_parent_version_and_issue_lineage(self):
  r=self.create();s=r.status();self.assertEqual(s['changes'][0]['issue_id'],'SYN-TXN-001');self.assertEqual(s['changes'][0]['before']['amt_rfd'],'120.00');self.assertEqual(s['changes'][0]['after']['amt_rfd'],'20.00')
 def test_repeated_stage_idempotent(self):
  a=self.create().status();b=self.create().status();self.assertEqual(a['run_id'],b['run_id']);self.assertEqual(len(read_csv(self.out/'inputs/cleaned/orders.csv')),4)
 def test_same_output_different_package_rejected(self):
  self.create();other=f.package(self.fixture,'other',changes={'proposed_values':{'paid_cents':10000,'refund_cents':3000}})
  with self.assertRaisesRegex(ValueError,'OUTPUT_CONFLICT'):self.create(**other)
 def test_missing_account_never_created(self):
  other=f.package(self.fixture,'missing',issue=1)
  with self.assertRaisesRegex(ValueError,'SOURCE_ACCOUNT_MISSING'):self.create(**other)
  self.assertFalse(self.out.exists())
 def test_package_tamper_rejected(self):
  p=Path(self.args['package'])/'manifest.json';d=read_json(p);d['records'][0]['proposed_values']['refund_cents']=0;dump(p,d)
  with self.assertRaisesRegex(ValueError,'PACKAGE_NOT_CURRENT_VERIFIED_PLAN'):self.create()
 def test_proof_tamper_rejected(self):
  p=Path(self.args['package']);d=read_json(p/'manifest.json');(p/d['records'][0]['evidence_archive']).write_text('tampered')
  with self.assertRaisesRegex(ValueError,'PACKAGE_EVIDENCE_CHANGED'):self.create()
 def test_base_drift_rejected(self):
  p=Path(self.args['base']['raw'])/'crm_order_export.csv';p.write_text(p.read_text()+'\n')
  with self.assertRaisesRegex(ValueError,'PREPARATION_INPUT_CHANGED'):self.create()
 def test_other_type_not_silently_applied(self):
  other=f.package(self.fixture,'unsupported',changes={'record_type':'source_account_evidence'})
  with self.assertRaisesRegex(ValueError,'UNSUPPORTED_ADOPTION_TYPE'):self.create(**other)
 def test_wrong_replacement_contract_refused(self):
  other=f.package(self.fixture,'extra',changes={'proposed_values':{'paid_cents':10000,'refund_cents':2000,'source_id':'CRM:OTHER'}})
  with self.assertRaisesRegex(ValueError,'MONEY_FIELDS_ONLY'):self.create(**other)
 def test_after_reference_confirmation_refused(self):
  other=f.package(self.fixture,'late',changes={'confirmed_at':'2026-09-02'})
  with self.assertRaisesRegex(ValueError,'CONFIRMATION_AFTER_REFERENCE'):self.create(**other)
 def test_staged_inputs_tamper_blocks_execution(self):
  r=self.create();p=self.out/'inputs/cleaned/orders.csv';p.write_text(p.read_text()+'\n')
  with self.assertRaisesRegex(ValueError,'STAGED_INPUT_CHANGED'):r.execute()
 def test_withdrawn_review_blocks_execution(self):
  r=self.create();box=f.intake.EvidenceInbox(self.args['inbox']);proof=self.fixture['root']/'package-SYNTHETIC.txt';box.review({'event_id':'withdraw','record_id':'SYN-E1','record_version':'1','decision':'pending','reviewer':'synthetic','reviewed_at':'2026-09-01','basis_location':str(proof),'basis_sha256':sha(proof),'reason':'needs checking'})
  with self.assertRaisesRegex(ValueError,'NOT_VERIFIED'):r.execute()
 def test_no_activation_before_reconciliation(self):
  r=self.create()
  with self.assertRaisesRegex(ValueError,'RECONCILIATION_REQUIRED'):r.activate({})
 def test_no_close_from_receipt_or_stage(self):
  r=self.create()
  with self.assertRaisesRegex(ValueError,'ACTIVATION_REQUIRED'):r.close('SYN-TXN-001',{})
 def test_no_query_from_staged_batch(self):
  r=self.create()
  with self.assertRaisesRegex(ValueError,'ACTIVE_RUN_REQUIRED'):r.call('member_cohort',{})
 def test_input_manifest_and_counts_recomputed(self):
  self.create();cm=read_json(self.out/'inputs/cleaned/manifest.json');rm=read_json(self.out/'inputs/raw/manifest.json');self.assertEqual(cm['record_counts']['order'],{'read':5,'accepted':4,'quarantined':1,'deduplicated':0});self.assertEqual(cm['id'],rm['base']['id']);self.assertEqual(cm['source_sha256'],rm['base']['sha256']);self.assertTrue(all(sha(self.out/'inputs/cleaned'/n)==h for n,h in cm['sha256'].items()))
 def test_old_business_materials_not_rewritten(self):
  self.create()
  for name in ['crm_member_export.csv','contact_scope_confirmation.csv','account_review_records.csv','coverage.json']:
   self.assertEqual(sha(Path(self.args['base']['raw'])/name),sha(self.out/'inputs/raw'/name))
 def test_native_failure_preserves_failed_attempt_and_no_activation(self):
  from unittest.mock import patch
  r=self.create()
  with patch.object(m.subprocess,'run',side_effect=RuntimeError('synthetic execution failure')):
   with self.assertRaisesRegex(RuntimeError,'synthetic'):r.execute()
  s=r.status();self.assertEqual(s['state'],'execution_failed');self.assertFalse(s['active']);self.assertEqual(s['attempts'][0]['state'],'failed');self.assertTrue(Path(s['attempts'][0]['path']).is_dir())
 def test_retry_uses_new_attempt_not_overwrite(self):
  from unittest.mock import patch
  r=self.create()
  with patch.object(m.subprocess,'run',side_effect=RuntimeError('synthetic failure')):
   for _ in range(2):
    with self.assertRaises(RuntimeError):r.execute()
  paths=[x['path'] for x in r.status()['attempts']];self.assertEqual(len(set(paths)),2)
 def test_reconciliation_requires_actual_prepare(self):
  with self.assertRaisesRegex(ValueError,'PREPARE_BIND_REQUIRED'):self.create().reconcile()
 def test_expectation_frozen_before_execution(self):
  r=self.create();dump(self.out/'expected.json',{'modified':True})
  with self.assertRaisesRegex(ValueError,'STAGED_INPUT_CHANGED'):r.execute()
 def test_zero_refund_accepted_without_changing_paid(self):
  self.create(**f.package(self.fixture,'zero',changes={'proposed_values':{'paid_cents':10000,'refund_cents':0}}))
  order=read_csv(self.out/'inputs/cleaned/orders.csv')[-1];self.assertEqual((int(order['paid_cents']),int(order['refund_cents'])),(10000,0))
 def test_full_refund_kept_as_financial_record(self):
  self.create(**f.package(self.fixture,'full',changes={'proposed_values':{'paid_cents':10000,'refund_cents':10000}}))
  order=read_csv(self.out/'inputs/cleaned/orders.csv')[-1];self.assertEqual(int(order['paid_cents'])-int(order['refund_cents']),0)
  self.assertFalse(int(order['paid_cents'])>int(order['refund_cents']))
 def test_still_excess_refund_rejected(self):
  # Receipt validation blocks the package before adoption is reached.
  with self.assertRaisesRegex(ValueError,'MATERIAL_NOT_READY'):
   f.package(self.fixture,'excess',changes={'proposed_values':{'paid_cents':10000,'refund_cents':10001}})
  box=f.intake.EvidenceInbox(self.fixture['root']/'inbox-excess')
  with box.connect() as con:row=con.execute('SELECT missing FROM records').fetchone()
  self.assertIn('CORRECTION_STILL_INVALID',json.loads(row['missing']))
  self.assertFalse((self.fixture['root']/'excess').exists());self.assertFalse(self.out.exists())
 def test_invalid_money_types_and_negative_rejected(self):
  for i,value in enumerate([-1,True,1.5,'2000']):
   with self.subTest(value=value):
    name='invalid'+str(i)
    with self.assertRaisesRegex(ValueError,'MATERIAL_NOT_READY'):
     f.package(self.fixture,name,changes={'proposed_values':{'paid_cents':10000,'refund_cents':value}})
    box=f.intake.EvidenceInbox(self.fixture['root']/('inbox-'+name))
    with box.connect() as con:row=con.execute('SELECT missing FROM records').fetchone()
    self.assertIn('CORRECTED_CENTS_REQUIRED',json.loads(row['missing']))
    self.assertFalse((self.fixture['root']/name).exists());self.assertFalse(self.out.exists())
if __name__=='__main__':unittest.main()
