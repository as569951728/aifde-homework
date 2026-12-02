from pathlib import Path
import importlib.util,sys,unittest,copy
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'platform'))
s=importlib.util.spec_from_file_location('agent_adapter_tests',ROOT/'customer/w05/agent_adapter.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class AgentAdapterTests(unittest.TestCase):
 def observation(self):
  q={'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'dormant_days':60,'channel':'sms'}
  r={'snapshot_version':'v1','query_impact':{'snapshot_version':'v1','scan_scope':'all_quarantined_rows_before_metric_filtering','inspected_quarantine_count':5,'quarantine_scope_complete':True,'batch_gaps':[{},{}]},'review_totals':{'reviewed_financial_objects':3,'candidate':1,'pending':1,'not_recommended':1,'registration_unknown_separate':0,'unassigned_batch_gap_orders':2},'review_records':{'candidate':[{'member_id':'SYN-A','source_ids':['CRM:A','POS:B'],'metric_values':{'net_sales_cents':310000},'last_effective_purchase':'2026-07-01','dormant_days':62}],'pending':[],'not_recommended':[]},'page':{'returned':1,'total':1,'offset':0,'limit':100,'complete':True},'result_scope':{'financial_quarantine_review':'assessed_before_metric_filtering'},'members':[]}
  r['members']=copy.deepcopy(r['review_records']['candidate'])
  return {'name':'member_cohort','args':q,'result':r}
 def test_actual_quarantine_scan_is_reported(self):
  s=m.cohort_text(self.observation());self.assertIn('已扫描5条隔离订单',s);self.assertIn('2条',s);self.assertNotIn('没有核查财务隔离',s)
 def test_three_partitions_and_denominator(self):
  s=m.cohort_text(self.observation());self.assertIn('核对对象3个',s);self.assertIn('候选1',s);self.assertIn('待核1',s);self.assertIn('不推荐1',s)
 def test_money_and_dates_are_preserved(self):
  s=m.cohort_text(self.observation());self.assertIn('310000',s);self.assertIn('2026-07-01',s);self.assertIn('62',s);self.assertIn('CRM:A',s)
 def test_unknown_scan_not_claimed_complete(self):
  o=self.observation();o['result']['query_impact']['quarantine_scope_complete']=False
  self.assertIn('核查范围未完整',m.cohort_text(o))
 def test_version_mismatch_not_claimed_checked(self):
  o=self.observation();o['result']['query_impact']['snapshot_version']='old'
  with self.assertRaisesRegex(ValueError,'QUARANTINE_PRESENTATION_VERSION_MISMATCH'):m.cohort_text(o)
 def test_input_unchanged_and_no_contact_authorization(self):
  o=self.observation();old=copy.deepcopy(o);s=m.cohort_text(o);self.assertEqual(o,old);self.assertIn('未授权联系',s)
 def test_empty_page_does_not_expose_off_page_candidates(self):
  o=self.observation();o['result']['page'].update(returned=0,offset=100,complete=False);o['result']['members']=[]
  s=m.cohort_text(o);self.assertNotIn('SYN-A',s);self.assertIn('本页0',s)
 def test_original_agent_and_presentation_not_patched(self):
  self.assertIs(m.original_integration.fact_summary,m.original_presentation.fact_summary)
  self.assertIsNot(m.integration.fact_summary,m.original_integration.fact_summary)
if __name__=='__main__':unittest.main()
