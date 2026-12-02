from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util,unittest,json
ROOT=Path(__file__).resolve().parents[2]
def load(n,p):
 s=importlib.util.spec_from_file_location(n,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
f=load('rule_fixture',Path(__file__).with_name('rule_adoption_fixture.py'));m=load('rule_adoption',ROOT/'customer/w05/rule_adoption.py')
from fde_product.w05.records import read_json,read_csv,dump,sha
class RuleAdoptionTests(unittest.TestCase):
 def setUp(self):
  self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.expect=self.root/'expected.json';dump(self.expect,{'query':{},'expected':{'before':{},'after':{}}});self.out=self.root/'run'
 def make(self,kind='identity',**kw):self.fixture=f.make(self.root/'fixture',kind,**kw);self.args=f.package(self.fixture)
 def create(self,**args):return m.RuleAdoptionRun.create(**{**self.args,'expectation':str(self.expect),'output':str(self.out),**args})
 def test_identity_appends_explicit_replacement(self):
  self.make();self.create();rows=read_csv(self.out/'inputs/raw/account_review_records.csv');self.assertEqual(len(rows),2);self.assertEqual(rows[-1]['replaces_record_id'],'SYN-ID-OLD');self.assertEqual(rows[-1]['conclusion'],'same')
 def test_identity_original_row_retained(self):
  self.make();old=read_csv(self.fixture['root']/'raw/account_review_records.csv');self.create();self.assertEqual(read_csv(self.out/'inputs/raw/account_review_records.csv')[0],old[0])
 def test_rule_adoption_never_changes_order_bytes(self):
  self.make();self.create()
  for n in ['crm_order_export.csv','pos_order_export.csv']:self.assertEqual(sha(self.fixture['root']/'raw'/n),sha(self.out/'inputs/raw'/n))
  self.assertEqual(sha(self.fixture['root']/'clean/orders.csv'),sha(self.out/'inputs/cleaned/orders.csv'))
 def test_missing_account_not_fabricated(self):
  self.make(missing=True)
  with self.assertRaisesRegex(ValueError,'SOURCE_ACCOUNT_MISSING'):self.create()
  self.assertFalse(self.out.exists())
 def test_identity_requires_explicit_replacement(self):
  self.make();other=f.package(self.fixture,'no-target',{'replaces_record_id':None,'replaces_version':None})
  with self.assertRaisesRegex(ValueError,'EXPLICIT_REPLACEMENT_REQUIRED'):self.create(**other)
 def test_endpoint_override_not_permitted(self):
  self.make();other=f.package(self.fixture,'bad',{'proposed_values':{'conclusion':'same','right_source_id':'CRM:SYN-C'}})
  with self.assertRaisesRegex(ValueError,'IDENTITY_VALUES_INVALID'):self.create(**other)
 def test_same_name_is_not_relation_conclusion(self):
  self.make();other=f.package(self.fixture,'name',{'proposed_values':{'conclusion':'same_name'}})
  with self.assertRaisesRegex(ValueError,'IDENTITY_VALUES_INVALID'):self.create(**other)
 def test_conflicting_old_relation_not_deleted(self):
  self.make(conflict=True);self.create();self.assertEqual(len(read_csv(self.out/'inputs/raw/account_review_records.csv')),3)
 def test_contact_links_original_quote(self):
  self.make('contact');self.create();rows=read_csv(self.out/'inputs/raw/contact_scope_confirmation.csv');self.assertEqual(rows[-1]['original_quote'],'勿扰，范围待核');self.assertEqual(rows[-1]['channel_scope'],'telephone')
 def test_contact_keeps_explicit_phone_ban(self):
  self.make('contact');self.create();self.assertEqual(read_csv(self.out/'inputs/raw/crm_member_export.csv')[0]['tag'],'勿打电话')
 def test_contact_does_not_replace_identity_record(self):
  self.make('contact');self.create();self.assertEqual(sha(self.fixture['root']/'raw/account_review_records.csv'),sha(self.out/'inputs/raw/account_review_records.csv'))
 def test_contact_does_not_create_permission(self):
  self.make('contact');other=f.package(self.fixture,'permission',{'proposed_values':{'channel_scope':'allow_sms'}})
  with self.assertRaisesRegex(ValueError,'CONTACT_VALUES_INVALID'):self.create(**other)
 def test_contact_no_automatic_lifting_or_replacement(self):
  self.make('contact');issue=self.fixture['issues'][0];other=f.package(self.fixture,'replace',{'replaces_record_id':issue['target_record_ids'][0],'replaces_version':issue['original_sha256']})
  with self.assertRaisesRegex(ValueError,'CONTACT_REPLACEMENT_NOT_SUPPORTED'):self.create(**other)
 def test_receipt_and_staging_not_close(self):
  self.make('contact');r=self.create()
  with self.assertRaisesRegex(ValueError,'ACTIVATION_REQUIRED'):r.close('SYN-CONTACT',{})
 def test_old_source_snapshot_unchanged(self):
  self.make();old=sha(self.fixture['root']/'raw/manifest.json');self.create();self.assertEqual(sha(self.fixture['root']/'raw/manifest.json'),old)
 def test_same_stage_is_idempotent(self):
  self.make();a=self.create();b=self.create();self.assertEqual(a.status()['run_id'],b.status()['run_id']);self.assertEqual(len(read_csv(self.out/'inputs/raw/account_review_records.csv')),2)
 def test_package_tamper_rejected(self):
  self.make();p=Path(self.args['package'])/'manifest.json';d=read_json(p);d['records'][0]['proposed_values']['conclusion']='different';dump(p,d)
  with self.assertRaisesRegex(ValueError,'PACKAGE_NOT_CURRENT_VERIFIED_PLAN'):self.create()
 def test_staged_raw_tamper_blocks_execute(self):
  self.make();r=self.create();p=self.out/'inputs/raw/account_review_records.csv';p.write_text(p.read_text()+'\n')
  with self.assertRaisesRegex(ValueError,'STAGED_INPUT_CHANGED'):r.execute()
if __name__=='__main__':unittest.main()
