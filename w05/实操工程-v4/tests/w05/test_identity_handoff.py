"""Group totals and provenance are independent of marketing exclusions."""
import importlib.util
from pathlib import Path
import unittest
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('handoff',ROOT/'tools/w05_identity_handoff.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class HandoffTests(unittest.TestCase):
 def sample(self):
  return {'CRM:A':'X1','POS:B':'X2'},[{'reason':'ACCOUNT_REGISTRATION_EXCEPTION','source_file':'audit.csv','source_row':2,'record_id':'R1','source_ids':['CRM:A'],'raw':{'basis_document_id':'B1'}}]
 def test_all_unresolved_accounts_are_listed_once(self):
  b,f=self.sample();g,rows=m.build(b,f,[{'source_id':'CRM:A'},{'source_id':'CRM:A'}])
  self.assertEqual([r['source_id'] for r in rows],['CRM:A','POS:B']);self.assertEqual(g['account_count'],2);self.assertEqual(g['accepted_order_count'],2)
  self.assertEqual(g['issue_count'],1);self.assertFalse(g['business_confirmed'])
 def test_absent_finding_is_not_fabricated_confirmation(self):
  b,f=self.sample();g,rows=m.build(b,f,[])
  self.assertEqual(rows[1]['evidence_state'],'missing_finding');self.assertEqual(rows[1]['record_ids'],'');self.assertEqual(rows[1]['state'],'pending_evidence')
 def test_original_locator_survives(self):
  b,f=self.sample();_,rows=m.build(b,f,[])
  self.assertEqual(rows[0]['references'],'audit.csv:2');self.assertEqual(rows[0]['basis_document_ids'],'B1');self.assertEqual(rows[0]['financial_bucket'],'X1')
 def test_old_or_other_findings_do_not_expand_population(self):
  b,f=self.sample();f.append({'reason':'INACTIVE_OR_UNCONFIRMED_RECORD','source_ids':['CRM:OUT']})
  g,rows=m.build(b,f,[]);self.assertEqual(g['account_count'],2)
 def test_empty_batch_creates_no_group_issue(self):
  g,rows=m.build({},[],[]);self.assertEqual(g['issue_count'],0);self.assertEqual(rows,[])
if __name__=='__main__':unittest.main()
