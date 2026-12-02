"""Explicitly SYNTHETIC course E fixtures; never modify Qinghe orders."""
from pathlib import Path
from datetime import date
import sys,unittest,duckdb
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'platform'),str(ROOT/'tests/w05')]
from fde_product.w05.features import recent_purchase
from fde_product.w05.service import Service
from test_service_integration import fixture
from test_customer_identity import Fixture,solution,resolve

class CourseEBoundaries(unittest.TestCase):
 def setUp(self):
  self.con=duckdb.connect(':memory:')
  self.con.execute('create table raw_members(member_id varchar); create table raw_orders(member_id varchar,ordered_at date,status varchar,paid_cents bigint,refund_cents bigint)')
  self.con.executemany('insert into raw_members values (?)',[(m,) for m in ['A','B','C','D','E','F']])
  self.con.executemany('insert into raw_orders values (?,?,?,?,?)',[
   ('A','2026-07-04','paid',400000,0),('B','2026-07-03','paid',400000,0),('C','2026-07-02','paid',400000,0),
   ('B','2026-08-31','paid',99999,99999),('C','2026-08-31','cancelled',99999,0),
   ('D','2026-08-31','paid',99999,99999),('E','2026-08-31','cancelled',99999,0),('F','2026-09-01','paid',99999,0)])
  self.dataset={'reference_date':'2026-09-01','coverage':['2025-09-01','2026-09-01']}
 def tearDown(self):self.con.close()
 def recent(self,mid):return recent_purchase(self.con,self.dataset,{'member_id':mid,'reference_date':'2026-09-01','dormant_days':60})
 def test_59_60_61_day_feature_and_detail(self):
  s=fixture(gaps=False)
  s.last_dates=lambda ref:{m:date.fromisoformat(self.recent(m)['last_effective_purchase']) for m in 'ABC'}
  for mid,days,matches in [('A',59,False),('B',60,True),('C',61,True)]:
   with self.subTest(member=mid):
    r=self.recent(mid);d=s.detail({'member_id':mid,'channel':'sms','reference_date':'2026-09-01','dormant_days':60})
    self.assertEqual((r['dormant_days'],r['is_dormant']),(days,matches))
    self.assertEqual((d['dormant_days'],d['dormancy_condition']['matches']),(days,matches))
 def test_full_refund_does_not_reset_latest(self):self.assertEqual(self.recent('B')['last_effective_purchase'],'2026-07-03')
 def test_cancelled_does_not_reset_latest(self):self.assertEqual(self.recent('C')['last_effective_purchase'],'2026-07-02')
 def test_only_refund_cancel_or_reference_day_is_unknown_not_zero(self):
  for mid in 'DEF':
   r=self.recent(mid);self.assertEqual(r['status'],'unknown');self.assertIsNone(r['is_dormant']);self.assertNotIn('dormant_days',r)
 def test_equal_weak_fields_still_unresolved(self):
  f=Fixture()
  try:
   f.account('CRM:SYN-A');f.account('POS:SYN-B');m=f.finish(coverage=False);e=solution.identity_evidence(f.accounts,m)
   r=resolve([x['source_id'] for x in f.accounts],e['evidence'],mapping_version=e['rule_version'],verified_singletons=e['verified_singletons'])
   self.assertEqual(e['evidence'],[]);self.assertTrue(all(x['member_id'] is None for x in r))
  finally:f.temp.cleanup()
 def test_credible_same_different_conflict_not_merged(self):
  f=Fixture()
  try:
   for sid in ['CRM:SYN-A','CRM:SYN-B','POS:SYN-C']:f.account(sid)
   f.relation('AB','CRM:SYN-A','CRM:SYN-B');f.relation('BC','CRM:SYN-B','POS:SYN-C');f.relation('AC','CRM:SYN-A','POS:SYN-C','different')
   m=f.finish();e=solution.identity_evidence(f.accounts,m);r=resolve([x['source_id'] for x in f.accounts],e['evidence'],mapping_version=e['rule_version'],verified_singletons=e['verified_singletons'])
   self.assertTrue(all(x['status']=='conflict' and x['member_id'] is None for x in r))
  finally:f.temp.cleanup()
if __name__=='__main__':unittest.main()
