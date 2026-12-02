"""Test-first S2 expectations from business rules and fixed public source cases.

No expected values are copied from a customer implementation. Synthetic fixtures
use the published CSV shapes; real cases keep source references and existing gaps.
"""
import copy,csv,hashlib,importlib.util,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'platform'))
spec=importlib.util.spec_from_file_location('qinghe_s2_tests',ROOT/'customer/w05/solution.py')
solution=importlib.util.module_from_spec(spec);spec.loader.exec_module(solution)
from fde_product.w05.constraints import Restriction,Exclusion
from fde_product.w05.records import public_materials

FILES=['crm_member_export.csv','pos_member_export.csv','operational_verification.csv','contact_scope_confirmation.csv','business_basis.csv','小林工作账_勿扰名单.csv','小林工作账_回访名单.csv']
class Fixture:
 def __init__(self):
  self.temp=tempfile.TemporaryDirectory(prefix='w05-s2-test-');self.root=Path(self.temp.name);self.rows={n:[] for n in FILES};self.accounts=[]
 def account(self,sid,tag=''):
  system,n=sid.split(':');file='crm_member_export.csv' if system=='CRM' else 'pos_member_export.csv'
  raw={'hy_id':n,'nm':'合成会员','tag':tag,'reg_shop':'S1'} if system=='CRM' else {'pos_member_id':n,'name':'合成会员'}
  self.rows[file].append(raw);a={'source_id':sid,'system':system,'source_file':file,'source_row':len(self.rows[file]),'raw':raw,'registered_store':'S1' if system=='CRM' else None};self.accounts.append(a);return a
 def basis(self,rid,sid,kind):
  b={'document_id':'B-'+rid,'kind':kind,'source_accounts':sid,'checked_at':'2026-08-31','checked_material':'合成有效核查原件','issuer':'合成核查人'}
  self.rows['business_basis.csv'].append(b);return {'basis_file':'business_basis.csv','basis_row':str(len(self.rows['business_basis.csv'])),'basis_document_id':b['document_id']}
 def op(self,rid,sid,kind='employee',scope=None,**changes):
  row={'record_id':rid,'source_id':sid,'kind':kind,'conclusion':'confirmed','status':'current','scope':scope or ('member' if kind=='employee' else 'account'),'confirmed_at':'2026-08-31','valid_from':'2026-08-31','valid_until':'2026-09-02','summary':'合成核验',**self.basis(rid,sid,'STAFF_REGISTER' if kind=='employee' else 'REGISTRATION_AUDIT')};row.update(changes);self.rows['operational_verification.csv'].append(row);return row
 def dnc(self,sid,reason='本人要求'):
  r={'会员号':sid.split(':')[1],'原因':reason,'登记日期':'2026-08-01'};self.rows['小林工作账_勿扰名单.csv'].append(r);return len(self.rows['小林工作账_勿扰名单.csv'])
 def confirmation(self,rid,sid,channel='telephone',original_row=1,**changes):
  # Invalid reference is deliberate test data; the fixture must still build it.
  number=int(original_row)
  quote=self.rows['小林工作账_勿扰名单.csv'][number-1]['原因'] if 0<number<=len(self.rows['小林工作账_勿扰名单.csv']) else '本人要求'
  r={'record_id':rid,'source_id':sid,'original_file':'小林工作账_勿扰名单.csv','original_row':str(original_row),'original_quote':quote,'channel_scope':channel,'status':'current','confirmed_at':'2026-08-31','valid_from':'2026-08-31','valid_until':'2026-09-02','scope':'member_after_verified_identity','summary':'合成渠道确认',**self.basis(rid,sid,'CONTACT_SCOPE_REVIEW')};r.update(changes);self.rows['contact_scope_confirmation.csv'].append(r);return r
 def callback(self,sid,text,result='已联系-无意向'):
  self.rows['小林工作账_回访名单.csv'].append({'会员号':sid.split(':')[1],'回访日期':'2026-08-01','回访结果':result,'备注':text,'拉名单日期':'2026-07-30'})
 def finish(self):
  hashes={}
  for name,rows in self.rows.items():
   columns=sorted(set().union(*(r.keys() for r in rows))) if rows else ['record_id']
   with (self.root/name).open('w',newline='') as f:w=csv.DictWriter(f,columns);w.writeheader();w.writerows(rows)
   hashes[name]=hashlib.sha256((self.root/name).read_bytes()).hexdigest()
  cov={'reference_date':'2026-09-01','operational_verification':{'checked_topics':['employee','abnormal_identity'],'scope_files':['crm_member_export.csv','pos_member_export.csv'],'file_sha256':{n:hashes[n] for n in ['crm_member_export.csv','pos_member_export.csv']},'reviewed_at':'2026-08-31','statement':'合成：本批核查，未列仅本批未发现'}}
  return {'raw_dir':str(self.root),'reference_date':'2026-09-01','manifest':{'sha256':hashes},'coverage':cov,**copy.deepcopy(self.rows)}

class ContactRules(unittest.TestCase):
 def setUp(self):self.f=Fixture();self.addCleanup(self.f.temp.cleanup)
 def call(self,materials=None,mid='M-synthetic',accounts=None,channel=None):
  return solution.contact_constraints(mid,accounts or self.f.accounts,materials or self.f.finish(),channel)
 def test_empty_and_formal_tags_are_not_restrictions(self):
  self.f.account('CRM:A','母婴-0到3岁,价格敏感');r=self.call()
  self.assertEqual(r['channels'],{'telephone':'no_known_restriction','sms':'no_known_restriction'});self.assertFalse(r['pending_verifications']);self.assertTrue(r['verification_coverage_complete']);self.assertFalse(r['actual_contact_authorized'])
 def test_phone_ban_and_unknown_coexist(self):
  self.f.account('CRM:A','勿打电话-投诉过');self.f.dnc('CRM:A','其他');r=self.call()
  self.assertEqual(r['channels'],{'telephone':'blocked','sms':'unknown'});self.assertTrue(r['pending_verifications'])
 def test_formal_tag_separator_residue_is_not_free_text(self):
  self.f.account('CRM:A','母婴-0到3岁/生鲜偏好');r=self.call();self.assertFalse(r['pending_verifications']);self.assertEqual(set(r['channels'].values()),{'no_known_restriction'})
 def test_all_ban_survives_newer_blank_or_permission(self):
  self.f.account('CRM:A','请勿再联系');self.f.account('POS:P');self.f.callback('CRM:A','现在可以联系','已联系-有意向');r=self.call()
  self.assertEqual(set(r['channels'].values()),{'blocked'});self.assertFalse(r['actual_contact_authorized'])
 def test_two_source_channel_bans_combine(self):
  self.f.account('CRM:A','勿打电话');self.f.account('CRM:B','勿发短信');r=self.call();self.assertEqual(set(r['channels'].values()),{'blocked'});self.assertEqual({e['source_id'] for e in r['restriction_evidence']},{'CRM:A','CRM:B'})
 def test_valid_supplement_resolves_dnc_scope(self):
  self.f.account('CRM:A');self.f.dnc('CRM:A');self.f.confirmation('C1','CRM:A');r=self.call()
  self.assertEqual(r['channels'],{'telephone':'blocked','sms':'no_known_restriction'});self.assertFalse(r['pending_verifications'])
 def test_pending_supplement_never_authorizes(self):
  self.f.account('CRM:A');self.f.dnc('CRM:A');self.f.confirmation('C1','CRM:A','unknown',status='pending');r=self.call();self.assertEqual(set(r['channels'].values()),{'unknown'})
 def test_bad_original_or_basis_stays_unknown(self):
  for changes in [{'original_row':'99'},{'original_quote':'不是原话'},{'basis_row':'99'},{'basis_document_id':'missing'},{'scope':'account'},{'channel_scope':'email'}]:
   with self.subTest(changes=changes):
    f=Fixture();self.addCleanup(f.temp.cleanup);f.account('CRM:A');f.dnc('CRM:A');f.confirmation('C1','CRM:A',**changes)
    r=solution.contact_constraints('M',f.accounts,f.finish(),None);self.assertEqual(set(r['channels'].values()),{'unknown'});self.assertTrue(r['pending_verifications'])
 def test_supplement_wrong_basis_account_rejected(self):
  self.f.account('CRM:A');self.f.account('CRM:B','勿打电话');self.f.dnc('CRM:A');self.f.confirmation('C1','CRM:A',basis_file='crm_member_export.csv',basis_row='2');r=self.call(accounts=[self.f.accounts[0]]);self.assertEqual(set(r['channels'].values()),{'unknown'})
 def test_supplement_temporal_boundaries(self):
  for changes in [{'valid_until':'2026-09-01'},{'confirmed_at':'2026-09-02'},{'valid_from':'2026-09-02'},{'status':'revoked'}]:
   with self.subTest(changes=changes):
    f=Fixture();self.addCleanup(f.temp.cleanup);f.account('CRM:A');f.dnc('CRM:A');f.confirmation('C1','CRM:A',**changes);r=solution.contact_constraints('M',f.accounts,f.finish(),None);self.assertEqual(set(r['channels'].values()),{'unknown'})
 def test_conflicting_supplements_keep_bans_and_pending(self):
  self.f.account('CRM:A');self.f.dnc('CRM:A');self.f.confirmation('C1','CRM:A','telephone');self.f.confirmation('C2','CRM:A','sms');r=self.call();self.assertEqual(set(r['channels'].values()),{'blocked'});self.assertTrue(r['pending_verifications'])
 def test_replacement_not_auto_release(self):
  self.f.account('CRM:A');self.f.dnc('CRM:A');self.f.confirmation('old','CRM:A','all');self.f.confirmation('new','CRM:A','telephone',replaces_record_id='old');r=self.call();self.assertEqual(set(r['channels'].values()),{'blocked'});self.assertTrue(r['pending_verifications'])
 def test_employee_member_scope(self):
  self.f.account('CRM:A');self.f.account('POS:P');self.f.op('staff','CRM:A');r=self.call();self.assertTrue(r['member_excluded']);self.assertEqual(r['account_exclusions'],[])
 def test_account_anomaly_does_not_exclude_other_account(self):
  self.f.account('CRM:A');self.f.account('POS:P');self.f.op('bad','CRM:A','abnormal_identity');r=self.call();self.assertFalse(r['member_excluded']);self.assertFalse(r['all_source_accounts_excluded']);self.assertEqual(r['account_exclusions'],['CRM:A'])
 def test_all_accounts_excluded_independently(self):
  for sid in ['CRM:A','POS:P']:self.f.account(sid);self.f.op(sid,sid,'abnormal_identity')
  r=self.call();self.assertTrue(r['all_source_accounts_excluded']);self.assertFalse(r['member_excluded'])
 def test_suspicion_or_missing_basis_never_confirmed(self):
  for changes in [{'conclusion':'suspected'},{'conclusion':'unknown'},{'basis_row':'999'},{'scope':'unknown'},{'status':'unknown'}]:
   with self.subTest(changes=changes):
    f=Fixture();self.addCleanup(f.temp.cleanup);f.account('CRM:A');f.op('staff','CRM:A',**changes);r=solution.contact_constraints('M',f.accounts,f.finish(),None);self.assertFalse(r['member_excluded']);self.assertTrue(r['pending_verifications'])
 def test_expired_op_not_current_exclusion(self):
  self.f.account('CRM:A');self.f.op('staff','CRM:A',valid_until='2026-09-01');r=self.call();self.assertFalse(r['member_excluded']);self.assertTrue(r['evidence_details'])
 def test_unresolved_identity_cannot_spread_member_scope(self):
  self.f.account('CRM:A');self.f.op('staff','CRM:A');r=self.call(mid='X-unresolved');self.assertFalse(r['member_excluded']);self.assertTrue(r['pending_verifications'])
 def test_coverage_hash_only_affects_its_sources(self):
  self.f.account('CRM:A');self.f.account('POS:P');m=self.f.finish();m['coverage']['operational_verification']['file_sha256']['crm_member_export.csv']='0'*64
  a=self.call(m,accounts=[self.f.accounts[0]]);p=self.call(m,accounts=[self.f.accounts[1]])
  self.assertFalse(a['verification_coverage_complete']);self.assertTrue(a['pending_verifications']);self.assertTrue(p['verification_coverage_complete'])
 def test_missing_record_file_cannot_hide_behind_coverage(self):
  self.f.account('CRM:A');m=self.f.finish();(self.f.root/'operational_verification.csv').unlink();r=self.call(m);self.assertFalse(r['verification_coverage_complete']);self.assertTrue(r['pending_verifications'])
 def test_loaded_rows_must_match_hashed_file(self):
  self.f.account('CRM:A');self.f.op('staff','CRM:A');m=self.f.finish();m['operational_verification.csv']=[];r=self.call(m);self.assertFalse(r['verification_coverage_complete']);self.assertTrue(r['pending_verifications'])
 def test_unrecognized_unwilling_text_enters_review(self):
  self.f.account('CRM:A','以后这些活动都别找我了');r=self.call();self.assertEqual(set(r['channels'].values()),{'unknown'});self.assertTrue(r['pending_verifications'])
 def test_callback_claim_or_ambiguous_speaker_not_a_fact(self):
  for text,result in [('不要连续打','未接通'),('2月23日买的还没用完','已联系-有意向'),('申请注销处理中','已联系-无意向')]:
   with self.subTest(text=text):
    f=Fixture();self.addCleanup(f.temp.cleanup);f.account('CRM:A');f.callback('CRM:A',text,result);r=solution.contact_constraints('M',f.accounts,f.finish(),None);self.assertTrue(r['pending_verifications']);self.assertNotIn('orders',r)
 def test_quoted_or_negated_phrase_not_automatic_ban(self):
  self.f.account('CRM:A','客户没有说勿打电话');r=self.call();self.assertNotEqual(r['channels']['telephone'],'blocked');self.assertTrue(r['pending_verifications'])
 def test_future_callback_not_current_intent(self):
  self.f.account('CRM:A');self.f.callback('CRM:A','先不参加');self.f.rows['小林工作账_回访名单.csv'][0]['回访日期']='2026-09-02';r=self.call();self.assertFalse(r['pending_verifications'])
 def test_invalid_channel_fails_explicitly(self):
  self.f.account('CRM:A')
  with self.assertRaisesRegex(ValueError,'CHANNEL'):self.call(channel='email')
 def test_input_and_outputs_do_not_share_mutable_state(self):
  self.f.account('CRM:A','勿打电话');m=self.f.finish();before=copy.deepcopy(m);r=self.call(m);r['channels']['telephone']='no_known_restriction';r2=self.call(m);self.assertEqual(r2['channels']['telephone'],'blocked');self.assertEqual(m,before)
 def test_new_material_snapshot_does_not_reuse_old_policy(self):
  self.f.account('CRM:A','勿打电话');m=self.f.finish();self.assertEqual(self.call(m)['channels']['telephone'],'blocked');self.f.accounts[0]['raw']['tag']='勿发短信';n=self.f.finish();r=self.call(n);self.assertEqual(r['channels'],{'telephone':'no_known_restriction','sms':'blocked'})
 def test_strict_contracts_and_trace(self):
  self.f.account('CRM:A','勿打电话');self.f.op('staff','CRM:A');r=self.call()
  for x in r['restriction_evidence']:Restriction.model_validate(x)
  for x in r['confirmed_exclusions']:Exclusion.model_validate(x)
  self.assertTrue(r['evidence_details']);self.assertTrue(r['rule_version']);json.dumps(r,allow_nan=False)

class PublicCases(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.materials=public_materials(ROOT/'data/w05-v2');cls.accounts={}
  for system,file,key in [('CRM','crm_member_export.csv','hy_id'),('POS','pos_member_export.csv','pos_member_id')]:
   for n,row in enumerate(cls.materials[file],1):
    sid=system+':'+row[key];cls.accounts[sid]={'source_id':sid,'system':system,'source_file':file,'source_row':n,'raw':row,'registered_store':row.get('reg_shop')}
 def one(self,sid,mid='M-public-case'):return solution.contact_constraints(mid,[self.accounts[sid]],self.materials,None)
 def test_actual_pending_confirmation(self):
  r=self.one('CRM:QH10012924');self.assertEqual(set(r['channels'].values()),{'unknown'});self.assertTrue(any(x.get('issue_id')=='WILL-001' for x in r['pending_verifications']))
 def test_actual_sms_complaint_preserves_scope(self):
  r=self.one('CRM:QH10000419');self.assertEqual(r['channels']['sms'],'blocked');self.assertEqual(r['channels']['telephone'],'no_known_restriction');self.assertTrue(any(x['quote']=='勿发短信-投诉过' for x in r['restriction_evidence']))
 def test_actual_three_interview_cases_remain_pending(self):
  for sid,qid in [('CRM:QH10054870','WILL-035'),('CRM:QH10006972','WILL-027'),('CRM:QH10017893','WILL-028')]:
   with self.subTest(qid=qid):
    r=self.one(sid);self.assertTrue(any(x.get('issue_id')==qid for x in r['pending_verifications']));self.assertFalse(r['actual_contact_authorized'])
 def test_actual_employee_and_abnormal_scope(self):
  staff=self.one('CRM:QH10003689');self.assertTrue(staff['member_excluded'])
  bad=self.one('CRM:QH10000028','X-unresolved');self.assertFalse(bad['member_excluded']);self.assertEqual(bad['account_exclusions'],['CRM:QH10000028']);self.assertTrue(bad['all_source_accounts_excluded'])
 def test_actual_slash_notes_keep_confirmed_restrictions(self):
  for source,channel in [('CRM:QH10010871','telephone'),('CRM:QH10025458','telephone'),('CRM:QH10029765','sms')]:
   with self.subTest(source=source):
    r=self.one(source);self.assertEqual(r['channels'][channel],'blocked');self.assertFalse(any(x['reason']=='CLAIMED_SCOPE_NOT_IN_CRM_BASIS' for x in r['pending_verifications']))
 def test_actual_g01_keeps_valid_all_ban_and_scope_question(self):
  record=json.loads((ROOT/'setup/20261201-data-review/workbook-data.json').read_text())['questions']
  q=next(x for x in record if x['id']=='WILL-033');r=self.one(q['source_id']);self.assertEqual(set(r['channels'].values()),{'blocked'});self.assertTrue(any(x.get('issue_id')=='WILL-033' for x in r['pending_verifications']))

if __name__=='__main__':unittest.main(verbosity=2)
