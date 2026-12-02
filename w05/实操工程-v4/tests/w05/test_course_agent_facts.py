"""Regression from full-course runs: preserve source facts and actual follow-ups."""
from pathlib import Path
import copy,importlib.util,sys,unittest
ROOT=Path(__file__).resolve().parents[2];sys.path[:0]=[str(ROOT/'platform'),str(ROOT/'tests/w05')]
import test_agent_adapter as old_tests
s=importlib.util.spec_from_file_location('course_agent_facts',ROOT/'customer/w05/agent_adapter_current.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def observations():
 o=old_tests.AgentAdapterTests().observation();r=o['result'];r.update(member_ids=['SYN-A'],query=o['args']);r['page']['snapshot_token']='token'
 d={'status':'ok','member_id':'SYN-A','attributes':{'identity_status':'verified','display_name':None,'names':['甲','乙'],'masked_mobiles':[],'tier':'银卡','conflicts':{'name':['甲','乙']},'source_ids':['CRM:A','POS:B'],'registered_stores':['S1']},'policy':{'channels':{'sms':'no_known_restriction','telephone':'blocked'},'member_excluded':False,'account_exclusions':[],'pending_verifications':[],'restriction_evidence':[]},'last_effective_purchase':'2026-07-01','dormant_days':62,'reference_date':'2026-09-01','metric_values':{'net_sales_cents':310000},'recommendation_allowed':True,'recommendation_decision':{'conditions':{'candidate_disposition':True}},'presentation_scope':'same_query_verified_cohort_context','query':o['args'],'snapshot_token':'token','snapshot_version':'v1','cohort_disposition':'candidate','follow_up_requirements':[{'topic':'source_registration','owner':'老周','source_ids':['POS:B'],'question':'补证注册门店'}]}
 return [o,{'name':'get_member','args':{'member_id':'SYN-A'},'result':d}]
class CurrentFactContract(unittest.TestCase):
 def test_scanned_all_rows_and_unresolved_scope_are_distinct(self):
  o=observations()[0];o['result']['query_impact']['quarantine_scope_complete']=False
  text=m.cohort_text(o);self.assertIn('已扫描5条隔离订单',text);self.assertIn('核查范围未完整',text);self.assertIn('2条',text)
 def test_current_detail_participates_in_summary(self):
  text=m.integration.fact_summary(observations());self.assertIn('来源值冲突',text);self.assertIn('甲',text);self.assertIn('乙',text);self.assertIn('老周',text)
 def test_suggestion_is_constrained_to_actual_followups(self):
  text=m.integration.suggestion_text('SYN-A',observations());self.assertIsInstance(text,str);self.assertIn('310000',text);self.assertIn('老周',text);self.assertNotIn('联系前请按原话确认',text);self.assertNotIn('小林',text);self.assertIn('不代表已获联系授权',text)
 def test_unmatched_snapshot_cannot_generate_suggestion(self):
  obs=observations();obs[1]['result']['snapshot_token']='stale'
  with self.assertRaisesRegex(ValueError,'SNAPSHOT'):m.integration.suggestion_text('SYN-A',obs)
 def test_facts_only_detail_keeps_fixed_conflict_text(self):
  obs=observations()[1:];d=obs[0]['result'];d['presentation_scope']='facts_only_no_query_recommendation';d['recommendation_allowed']=False;d['dormancy_condition']={'threshold_days':60,'matches':True}
  text=m.integration.fact_summary(obs);self.assertIsInstance(text,str);self.assertIn('来源值冲突',text);self.assertIn('甲',text);self.assertIn('乙',text)
 def test_current_summary_never_mutates_observations(self):
  obs=observations();before=copy.deepcopy(obs);m.integration.fact_summary(obs);m.integration.suggestion_text('SYN-A',obs);self.assertEqual(obs,before)
 def test_blocked_current_member_has_no_suggestion(self):
  obs=observations();obs[1]['result']['recommendation_allowed']=False
  self.assertIsNone(m.integration.suggestion_text('SYN-A',obs))
if __name__=='__main__':unittest.main()
