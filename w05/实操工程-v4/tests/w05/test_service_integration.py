"""Independent contract cases, written before the integration implementation."""
import copy,hashlib,importlib.util,json,sys,tempfile,unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'platform'),str(ROOT/'customer/w05')]
from fde_product.w05.service import Service
from fde_product.w05.contracts import CohortRequest
from query_impact import QueryImpactIndex

def query(**changes):
 q={'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'dormant_days':60,'channel':'telephone'};q.update(changes);return q

def factory():
 spec=importlib.util.spec_from_file_location('integration_factory',ROOT/'customer/w05/service.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def fixture(gaps=True):
 cls=getattr(factory(),'IntegratedService',Service);s=object.__new__(cls)
 s.dataset={'id':'fixture','reference_date':'2026-09-01','coverage':['2024-09-01','2026-09-01']};s.manifest={'data_version':'fixture','files':{},'rules_version':'fixture'}
 s.cache={};s.batch_version='fixture-batch-1';s.unknown_store_count=1
 s.members={m:{'member_id':m,'identity_status':'verified','source_ids':['CRM:'+m],'registered_stores':['S1'],'tier':'VIP'} for m in ['A','B','C','D','E','F']}
 s.members['F']['registered_stores']=[]
 s.policies={m:{'member_excluded':False,'all_source_accounts_excluded':False,'pending_verifications':[],'channels':{'telephone':'no_known_restriction','sms':'no_known_restriction'},'restrictions':[]} for m in s.members}
 s.policies['C']['channels']['telephone']='blocked';s.policies['C']['restrictions']=[{'quote':'勿打电话','source_id':'CRM:C'}]
 s.sources={sid:{'source_id':sid,'system':'CRM','registered_store':'S1','raw':{}} for a in s.members.values() for sid in a['source_ids']}
 s.last_dates=lambda ref:{m:date(2026,7,3) for m in s.members};s.registered_dates=lambda:{m:date(2023,1,1) for m in s.members};s.existing_stores=lambda:{'S1','S2'}
 s.metric_kinds=lambda:{'types':{'net_sales_cents':'simple'},'monthly':set(),'by_member':{'net_sales_cents'}}
 values={'A':330000,'B':299999,'C':350000,'D':360000,'E':370000,'F':380000}
 def agg(intent,filters):
  cols=['member','net_sales_cents'];rows=[[m,v] for m,v in values.items() if all(v>=f['value'] for f in filters)]
  return {'status':'ok','columns':cols,'rows':rows,'sql':'fixture_native','aggregate_sql':'fixture_native','aggregate_parameters':[],'data_sha256':'fixture','catalog_sha256':'fixture','units':{'net_sales_cents':'分'}}
 s.run_aggregate=agg
 qs=[]
 if gaps:
  for i,m in enumerate(['B','D',None],1):
   qs.append({'issue_id':'T'+str(i),'order_id':'Q'+str(i),'source_id':'CRM:'+m if m else 'CRM:MISSING','member_id':m,'source_file':'orders.csv','source_row':i,'ordered_at':'2026-08-01','status':'paid','paid_cents':100,'refund_cents':120,'reason':'REFUND_EXCEEDS_PAID','processing':'quarantined','raw':{'amt_pay':'1.00','amt_rfd':'1.20'}})
 snap={'reference_date':'2026-09-01','coverage':s.dataset['coverage'],'coverage_verified':True,'version':s.batch_version,'members':s.members,'mapping':[{'source_id':'CRM:'+m,'member_id':m} for m in s.members], 'orders':[{'order_id':'O'+m,'source_id':'CRM:'+m,'member_id':m,'ordered_at':'2026-07-03','status':'paid','paid_cents':v,'refund_cents':0} for m,v in values.items()],'quarantine':qs}
 s.impact=QueryImpactIndex(snap);return s

class Integration(unittest.TestCase):
 def test_factory_uses_integrated_implementation(self):self.assertTrue(hasattr(factory(),'IntegratedService'))
 def test_below_threshold_gap_is_not_lost(self):self.assertIn('B',fixture().cohort(query())['unknown_members'])
 def test_impacted_matching_member_moves_to_pending(self):
  r=fixture().cohort(query());self.assertNotIn('D',r['member_ids']);self.assertIn('D',r['unknown_members'])
 def test_candidate_blocked_pending_are_disjoint(self):
  r=fixture().cohort(query());self.assertEqual(r['member_ids'],['A','E','F']);self.assertEqual(r['blocked_members'],['C']);self.assertEqual(r['unknown_members'],['B','D'])
 def test_scan_runs_before_metric_query(self):
  s=fixture();events=[];original=s.impact.assess;agg=s.run_aggregate
  s.impact.assess=lambda q:(events.append('impact'),original(q))[1]
  s.run_aggregate=lambda *a:(events.append('metric'),agg(*a))[1]
  s.cohort(query());self.assertEqual(events[0],'impact')
 def test_batch_gap_remains_unassigned(self):
  r=fixture().cohort(query());self.assertEqual(len(r['query_impact']['batch_gaps']),1);self.assertEqual(r['member_ids'],['A','E','F'])
 def test_pagination_applied_after_guard(self):
  s=fixture();a=s.cohort(query(page={'offset':0,'limit':2}));b=s.cohort(query(page={'offset':2,'limit':2}))
  self.assertEqual(a['member_ids'],['A','E']);self.assertEqual(b['member_ids'],['F']);self.assertEqual(a['page']['snapshot_token'],b['page']['snapshot_token']);self.assertEqual(a['page']['total'],3)
 def test_no_channel_does_not_authorize_single_channel(self):
  r=fixture().cohort(query(channel=None));self.assertIsNone(r['eligible_count']);self.assertFalse(r['actual_contact_authorized']);self.assertIn('B',r['unknown_members'])
 def test_known_ban_wins_over_pending(self):
  s=fixture();s.policies['B']['channels']['telephone']='blocked';r=s.cohort(query());self.assertIn('B',r['blocked_members']);self.assertNotIn('B',r['unknown_members'])
 def test_staff_exclusion_is_separate_from_finance(self):
  s=fixture();s.policies['A']['member_excluded']=True;r=s.cohort(query());self.assertIn('A',r['excluded_member_ids']);self.assertEqual(r['review_records']['not_recommended'][0]['metric_values']['net_sales_cents'],330000)
 def test_unknown_store_separate_not_forced_into_store(self):
  s=fixture()
  with patch.object(Service,'cohort',return_value={'status':'ok','aggregate_evidence':{},'candidate_scope':{}}):r=s.cohort(query(store_ids=['S1']))
  self.assertNotIn('F',r['member_ids']);self.assertIn('F',r['registration_unknown_members']);self.assertNotIn('F',r['unknown_members'])
 def test_unknown_requested_tier_pending(self):
  s=fixture();s.members['A']['tier']=None;r=s.cohort(query(tiers=['VIP']));self.assertIn('A',r['unknown_members'])
 def test_known_recent_purchase_is_not_dormant(self):
  s=fixture();s.last_dates=lambda ref:{m:date(2026,8,20) for m in s.members};s.impact.last={m:date(2026,8,20) for m in s.members};r=s.cohort(query());self.assertFalse(r['member_ids']);self.assertFalse(r['unknown_members'])
 def test_detail_without_query_cannot_recommend(self):self.assertFalse(fixture().detail({'member_id':'A','channel':'telephone'})['recommendation_allowed'])
 def test_detail_uses_same_query_snapshot(self):
  s=fixture();q=query();r=s.cohort(q);d=s.detail({'member_id':'D','channel':'telephone','query':q,'snapshot_token':r['page']['snapshot_token']});self.assertFalse(d['recommendation_allowed']);self.assertEqual(d['cohort_disposition'],'pending')
 def test_detail_rejects_wrong_snapshot(self):
  d=fixture().detail({'member_id':'A','query':query(),'snapshot_token':'wrong'});self.assertEqual(d['status'],'error');self.assertEqual(d['code'],'QUERY_SNAPSHOT_MISMATCH')
 def test_detail_rejects_changed_query(self):
  s=fixture();r=s.cohort(query());d=s.detail({'member_id':'A','query':query(channel='sms'),'snapshot_token':r['page']['snapshot_token']});self.assertEqual(d['status'],'error')
 def test_detail_rejects_channel_conflict(self):
  s=fixture();r=s.cohort(query());d=s.detail({'member_id':'A','channel':'sms','query':query(),'snapshot_token':r['page']['snapshot_token']});self.assertEqual(d['status'],'error')
 def test_detail_no_default_sixty_day_condition_for_other_query(self):
  s=fixture(False);q=query(dormant_days=None);r=s.cohort(q);d=s.detail({'member_id':'A','query':q,'snapshot_token':r['page']['snapshot_token']});self.assertFalse(d['recency_condition']['applied']);self.assertTrue(d['recommendation_allowed'])
 def test_schema_allows_exact_context(self):
  from jsonschema import validate
  schema=next(t['function']['parameters'] for t in fixture().schemas() if t['function']['name']=='get_member')
  validate({'member_id':'A','query':query(),'snapshot_token':'fixture'},schema)
 def test_unsupported_query_remains_refused(self):
  r=fixture().cohort(query(unsupported_conditions=['有年卡']));self.assertEqual(r['status'],'unsupported');self.assertFalse(r['member_ids'])
 def test_full_records_retain_original_ban_and_gap_values(self):
  r=fixture().cohort(query());self.assertEqual(r['review_records']['not_recommended'][0]['policy']['restrictions'][0]['quote'],'勿打电话');self.assertEqual(r['query_impact']['member_impacts'][0]['records'][0]['raw']['amt_rfd'],'1.20')

class VersionAndLibrary(unittest.TestCase):
 def test_current_library_not_downgraded_by_prepare(self):
  from fde_product.w05 import prepare
  hook=getattr(prepare,'adapt_library',None);self.assertIsNotNone(hook)
  import shutil
  with tempfile.TemporaryDirectory() as tmp:
   out=Path(tmp)/'library';shutil.copytree(ROOT/'work/library',out);before={p.name:p.read_bytes() for p in out.iterdir() if p.is_file()};hook(out)
   for name in ['catalog.json','scope.json','dimension_targets.json','metrics.yml']:self.assertEqual((out/name).read_bytes(),before[name])
 def test_prepare_tracks_json_configuration_and_drift(self):
  from fde_product.w05 import binding
  versioning=getattr(binding,'verify_inputs',None);self.assertIsNotNone(versioning)
  from fde_product.w05.versioning import capture_inputs
  with tempfile.TemporaryDirectory() as tmp:
   base=Path(tmp);code=base/'customer/solution.py';code.parent.mkdir();code.write_text('# test');config=code.parent/'rule.json';config.write_text('{}');prepared=base/'prepared';prepared.mkdir()
   manifest=capture_inputs(prepared,[code,config]);(prepared/'prepared-inputs.json').write_text(json.dumps(manifest));versioning(prepared);config.write_text('{"changed":true}')
   with self.assertRaisesRegex(ValueError,'INPUT.*CHANGED'):versioning(prepared)

class RuntimeVersionGuard(unittest.TestCase):
 def runtime(self,base):
  from fde_product.w05.runtime import MemberService
  module=base/'service.py';module.write_text("class Demo:\n def schemas(self):\n  return [{'type':'function','function':{'name':n,'parameters':{'type':'object'}}} for n in ['member_cohort','get_member','member_relations','retrieve_knowledge']]\n def call(self,name,args):return {'status':'ok'}\ndef create_service(context):return Demo()\n")
  (base/'project').mkdir();(base/'project/dataset.json').write_text('{"id":"fixture"}')
  (base/'rule.json').write_text('{}');(base/'project/data.duckdb').write_bytes(b'version-fixture')
  digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
  b={'version':'w05-member-binding-1','project':'project','module':'service.py','module_sha256':digest(module),'configuration':{'state':'state','objects':'objects'},'module_dependencies':{n:digest(base/n) for n in ['rule.json','project/data.duckdb']}}
  path=base/'binding.json';path.write_text(json.dumps(b));return MemberService,path
 def test_rule_drift_rejected_before_and_after_load(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=Path(tmp);cls,path=self.runtime(base);s=cls(path);(base/'rule.json').write_text('{"changed":true}')
   self.assertEqual(s.call('member_cohort',{})['code'],'MEMBER_DEPENDENCY_VERSION_CHANGED_REBIND_REQUIRED')
   with self.assertRaisesRegex(ValueError,'DEPENDENCY_VERSION_CHANGED'):cls(path)
 def test_bound_database_drift_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=Path(tmp);cls,path=self.runtime(base);s=cls(path);(base/'project/data.duckdb').write_bytes(b'changed')
   self.assertEqual(s.call('member_cohort',{})['code'],'MEMBER_DEPENDENCY_VERSION_CHANGED_REBIND_REQUIRED')
