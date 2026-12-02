"""Independent financial-gap expectations: values, windows, provenance and use."""
import copy,importlib.util,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'platform'))
spec=importlib.util.spec_from_file_location('customer_query_impact',ROOT/'customer/w05/query_impact.py')
impact=importlib.util.module_from_spec(spec);spec.loader.exec_module(impact)

def query(**changes):
    q={'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'dormant_days':60,'channel':'telephone'}
    q.update(changes);return q
def order(day='2026-06-01',**changes):
    o={'order_id':'CRM:O1','source_id':'CRM:A','member_id':'M1','ordered_at':day,'status':'paid','paid_cents':300000,'refund_cents':0}
    o.update(changes);return o
def gap(day='2026-08-01',**changes):
    g={'issue_id':'TXN-test','order_id':'CRM:Q1','source_id':'CRM:A','member_id':'M1','source_file':'crm_order_export.csv','source_row':12,
       'ordered_at':day,'status':'paid','paid_cents':1000,'refund_cents':1100,'reason':'REFUND_EXCEEDS_PAID','processing':'quarantined','raw':{'ord_tm':day,'amt_pay':'10.00','amt_rfd':'11.00'}}
    g.update(changes);return g
def snapshot(gaps=None,orders=None):
    return {'reference_date':'2026-09-01','coverage':['2024-09-01','2026-09-01'],'coverage_verified':True,'version':'synthetic-impact-v1',
       'mapping':[{'source_id':'CRM:A','member_id':'M1','status':'resolved'}],
       'members':{'M1':{'identity_status':'verified','registered_stores':['S1'],'tier':'普通','registered_at':'2023-01-01'}},
       'orders':[order()] if orders is None else orders,'quarantine':[gap()] if gaps is None else gaps}
def by_member(result,mid='M1'):return next(x for x in result['member_impacts'] if x['member_id']==mid)

class QueryImpactTests(unittest.TestCase):
    def test_window_and_recent_gap_have_separate_effects(self):
        r=impact.QueryImpactIndex(snapshot()).assess(query());x=by_member(r)
        self.assertEqual(r['status'],'partial');self.assertIn('net_sales_cents',x['affected_metrics'])
        self.assertTrue(x['last_purchase_may_change']);self.assertTrue(x['recency_predicate_may_change']);self.assertTrue(x['candidate_review_required'])
    def test_window_start_is_included_and_end_is_excluded(self):
        for day,want in [('2025-09-01',True),('2026-09-01',False)]:
            with self.subTest(day=day):
                r=impact.QueryImpactIndex(snapshot([gap(day)])).assess(query(dormant_days=None))
                self.assertEqual(bool(r['member_impacts']),want)
    def test_old_refund_before_window_and_known_last_does_not_block(self):
        r=impact.QueryImpactIndex(snapshot([gap('2024-09-19')])).assess(query())
        self.assertEqual(r['status'],'ok');self.assertFalse(r['member_impacts']);self.assertEqual(r['inspected_quarantine_count'],1)
    def test_outside_metric_window_can_still_change_recent_purchase(self):
        r=impact.QueryImpactIndex(snapshot([gap('2026-08-01')])).assess(query(start='2025-09-01',end='2026-01-01'))
        x=by_member(r);self.assertFalse(x['affected_metrics']);self.assertTrue(x['last_purchase_may_change'])
    def test_unknown_existing_purchase_is_not_assumed_never_bought(self):
        r=impact.QueryImpactIndex(snapshot([gap('2024-09-19')],[])).assess(query())
        x=by_member(r);self.assertTrue(x['last_purchase_may_change']);self.assertIsNone(x['last_known_effective_purchase']);self.assertTrue(x['candidate_review_required'])
    def test_no_recency_request_does_not_invent_a_recency_filter(self):
        r=impact.QueryImpactIndex(snapshot([gap('2024-09-19')],[])).assess(query(dormant_days=None))
        self.assertEqual(r['status'],'ok');self.assertFalse(r['member_impacts'])
    def test_sixty_day_boundary_and_active_interval(self):
        for day,changed in [('2026-07-03',False),('2026-07-04',True)]:
            with self.subTest(day=day):
                x=by_member(impact.QueryImpactIndex(snapshot([gap(day)])).assess(query()))
                self.assertEqual(x['recency_predicate_may_change'],changed)
                self.assertTrue(x['last_purchase_may_change'])
        r=impact.QueryImpactIndex(snapshot([gap('2026-08-15')])).assess(query(dormant_days=None,active_within_days=30))
        self.assertTrue(by_member(r)['recency_predicate_may_change'])
    def test_recent_known_purchase_already_rules_out_dormant_candidate(self):
        r=impact.QueryImpactIndex(snapshot([gap('2026-08-25')],[order('2026-08-20')])).assess(query())
        self.assertIn('net_sales_cents',by_member(r)['affected_metrics']);self.assertFalse(by_member(r)['candidate_review_required'])
    def test_effective_purchase_requires_paid_and_positive_net(self):
        orders=[order('2026-08-25',order_id='A',status='cancelled'),order('2026-08-24',order_id='B',refund_cents=300000),order('2026-06-01',order_id='C')]
        x=by_member(impact.QueryImpactIndex(snapshot([gap('2026-08-01')],orders)).assess(query()))
        self.assertEqual(x['last_known_effective_purchase'],'2026-06-01')
    def test_does_not_change_refund_or_recover_financial_amount(self):
        s=snapshot();before=copy.deepcopy(s);r=impact.QueryImpactIndex(s).assess(query())
        self.assertEqual(s,before);self.assertEqual(by_member(r)['records'][0]['raw']['amt_rfd'],'11.00')
        self.assertIsNone(r['corrected_amount_cents']);self.assertFalse(r['actual_contact_authorized'])
    def test_below_threshold_member_not_lost_by_post_filtering(self):
        s=snapshot(orders=[order(paid_cents=299999)]);r=impact.QueryImpactIndex(s).assess(query())
        self.assertTrue(by_member(r)['candidate_review_required']);self.assertEqual(r['scan_scope'],'all_quarantined_rows_before_metric_filtering')
    def test_unknown_source_is_batch_gap_not_assigned_to_everyone(self):
        s=snapshot([gap(source_id='CRM:MISSING',member_id=None,reason='UNLINKED_ACCOUNT')])
        r=impact.QueryImpactIndex(s).assess(query());self.assertEqual(r['status'],'partial');self.assertFalse(r['member_impacts'])
        self.assertEqual(len(r['batch_gaps']),1);self.assertFalse(r['population_complete'])
    def test_missing_source_cannot_be_guessed_from_member_id(self):
        s=snapshot([gap(source_id='CRM:MISSING',member_id='M1',reason='UNLINKED_ACCOUNT')])
        with self.assertRaisesRegex(ValueError,'PROVENANCE'):impact.QueryImpactIndex(s)
    def test_member_scope_uses_registered_store_not_transaction_store(self):
        s=snapshot();s['quarantine'][0]['store_id']='S2'
        self.assertFalse(impact.QueryImpactIndex(s).assess(query(store_id='S2'))['member_impacts'])
        self.assertTrue(impact.QueryImpactIndex(s).assess(query(store_id='S1'))['member_impacts'])
    def test_unknown_registration_not_repeated_as_each_store_member(self):
        s=snapshot();s['members']['M1']['registered_stores']=[]
        r=impact.QueryImpactIndex(s).assess(query(store_id='S1'));self.assertFalse(r['member_impacts']);self.assertEqual(r['registration_unknown_impact_members'],['M1'])
    def test_known_nonmatching_attribute_excludes_from_query_scope(self):
        r=impact.QueryImpactIndex(snapshot()).assess(query(tiers=['VIP']))
        self.assertFalse(r['member_impacts'])
    def test_baseline_gap_affects_two_period_comparison(self):
        r=impact.QueryImpactIndex(snapshot([gap('2025-10-01')])).assess(query(start='2026-01-01',end='2026-09-01',metric_filters=[],comparison={'metric':'net_sales_cents','baseline_start':'2025-09-01','baseline_end':'2026-01-01','direction':'decrease','min_ratio':0.5}))
        self.assertIn('baseline',by_member(r)['records'][0]['metric_windows'])
    def test_first_purchase_metrics_depend_on_earlier_history(self):
        r=impact.QueryImpactIndex(snapshot([gap('2024-09-19')])).assess(query(dormant_days=None,metric_filters=[{'metric':'first_order_sales_cents','op':'gte','value':1}]))
        self.assertIn('first_order_sales_cents',by_member(r)['affected_metrics'])
    def test_registration_metric_does_not_take_order_gap_as_registration(self):
        r=impact.QueryImpactIndex(snapshot()).assess(query(dormant_days=None,metric_filters=[{'metric':'new_member_count','op':'gte','value':1}]))
        self.assertFalse(r['member_impacts']);self.assertEqual(r['status'],'ok')
    def test_unknown_metric_or_unverified_coverage_never_looks_complete(self):
        r=impact.QueryImpactIndex(snapshot()).assess(query(metric_filters=[{'metric':'custom_metric','op':'gte','value':1}]))
        self.assertEqual(r['status'],'not_assessed');self.assertFalse(r['population_complete'])
        s=snapshot([]);s['coverage_verified']=False;r=impact.QueryImpactIndex(s).assess(query())
        self.assertEqual(r['status'],'not_assessed')
    def test_different_reference_or_unsupported_condition_not_silently_used(self):
        for q in [query(reference_date='2026-09-02'),query(unsupported_conditions=['只筛会员卡'])]:
            with self.subTest(query=q):self.assertEqual(impact.QueryImpactIndex(snapshot()).assess(q)['status'],'unsupported')
    def test_missing_order_date_is_conservative_and_traceable(self):
        r=impact.QueryImpactIndex(snapshot([gap(None)])).assess(query());self.assertTrue(by_member(r)['candidate_review_required'])
        self.assertTrue(by_member(r)['records'][0]['date_unknown'])
    def test_quarantine_duplicate_or_in_working_data_rejected(self):
        g=gap()
        for s in [snapshot([g,g]),snapshot([gap(order_id='CRM:O1')])]:
            with self.subTest(snapshot=s):
                with self.assertRaises(ValueError):impact.QueryImpactIndex(s)
    def test_invalid_accepted_financial_data_not_silently_used(self):
        with self.assertRaisesRegex(ValueError,'ACCEPTED'):impact.QueryImpactIndex(snapshot(orders=[order(refund_cents=300001)]))
    def test_detail_guard_only_restricts_and_preserves_original_decision(self):
        base={'member_id':'M1','status':'ok','recommendation_allowed':True,'recommendation_decision':{'result':True,'conditions':{'identity_verified':True}},'policy':{'pending_verifications':[]},'follow_up_requirements':[]}
        before=copy.deepcopy(base);r=impact.guard_detail(base,impact.QueryImpactIndex(snapshot()).assess(query()))
        self.assertFalse(r['recommendation_allowed']);self.assertFalse(r['recommendation_decision']['conditions']['financial_evidence_complete']);self.assertEqual(base,before)
        base['recommendation_allowed']=False;r=impact.guard_detail(base,impact.QueryImpactIndex(snapshot([])).assess(query()))
        self.assertFalse(r['recommendation_allowed']);self.assertFalse(r['actual_contact_authorized'])
    def test_detail_guard_surfaces_financial_note_route(self):
        base={'member_id':'M1','status':'unknown','recommendation_allowed':False,'policy':{'pending_verifications':[{'source_id':'CRM:A','reason':'FINANCIAL_NOTE_REQUIRES_RECONCILIATION','review_id':'NOTE-1','quote':'原单还在门店'}]},'follow_up_requirements':[]}
        r=impact.guard_detail(base,impact.QueryImpactIndex(snapshot([])).assess(query()))
        self.assertTrue(any(x['topic']=='financial_note' and x['owner']=='项目组先核资料；老周协调补证' for x in r['follow_up_requirements']))
    def test_quarantine_check_is_not_full_population_acceptance(self):
        r=impact.QueryImpactIndex(snapshot([])).assess(query())
        self.assertTrue(r['quarantine_scope_complete']);self.assertFalse(r['population_complete'])
    def test_detail_guard_rejects_wrong_reference(self):
        base={'member_id':'M1','reference_date':'2026-08-31','recommendation_allowed':True}
        with self.assertRaisesRegex(ValueError,'REFERENCE'):impact.guard_detail(base,impact.QueryImpactIndex(snapshot()).assess(query()))
    def test_detail_guard_is_idempotent(self):
        base={'member_id':'M1','recommendation_allowed':True,'follow_up_requirements':[]};assessed=impact.QueryImpactIndex(snapshot()).assess(query())
        once=impact.guard_detail(base,assessed);twice=impact.guard_detail(once,assessed)
        self.assertEqual(once,twice)

    def test_detail_guard_blocks_unknown_registration_in_store_query(self):
        s=snapshot();s['members']['M1']['registered_stores']=[]
        assessed=impact.QueryImpactIndex(s).assess(query(store_id='S1'))
        base={'member_id':'M1','recommendation_allowed':True,'follow_up_requirements':[]}
        r=impact.guard_detail(base,assessed)
        self.assertFalse(r['recommendation_allowed'])
        self.assertEqual(r['status'],'unknown')
        self.assertTrue(r['query_impact']['registration_scope_pending'])
        self.assertTrue(any(x['topic']=='source_registration' for x in r['follow_up_requirements']))

    def test_detail_output_does_not_alias_assessment(self):
        assessed=impact.QueryImpactIndex(snapshot()).assess(query());before=copy.deepcopy(assessed)
        r=impact.guard_detail({'member_id':'M1','recommendation_allowed':True},assessed)
        r['query_impact']['local_impacts'][0]['records'][0]['raw']['amt_rfd']='0'
        self.assertEqual(assessed,before)

    def test_detail_routes_contact_notes_without_hiding_financial_followup(self):
        reasons=['CONTACT_TARGET_REQUIRES_REVIEW','CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW','CONTACT_SCOPE_HINT_REQUIRES_REVIEW','FINANCIAL_NOTE_REQUIRES_RECONCILIATION']
        pending=[{'source_id':'CRM:A','reason':reason,'review_id':str(i),'quote':'原文'+str(i)} for i,reason in enumerate(reasons)]
        base={'member_id':'M1','recommendation_allowed':False,'policy':{'pending_verifications':pending},'follow_up_requirements':[]}
        assessed=impact.QueryImpactIndex(snapshot([])).assess(query())
        r=impact.guard_detail(base,assessed)
        self.assertEqual({x['review_id'] for x in r['follow_up_requirements']},{'0','1','2','3'})
        self.assertEqual([x['topic'] for x in r['follow_up_requirements']],['contact_target','contact_timing_or_channel','contact_scope','financial_note'])
        self.assertEqual(r['policy'],base['policy'])
        self.assertFalse(r['recommendation_allowed'])
        self.assertEqual(impact.guard_detail(r,assessed),r)

if __name__=='__main__':unittest.main(verbosity=2)
