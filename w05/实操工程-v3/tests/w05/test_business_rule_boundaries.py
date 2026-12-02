"""Business boundary review additions, with independent synthetic expectations.

The classification tests use the real IntegratedService/cohort path. Their metric
rows are fixture inputs (not native SQL coverage); exact-cent native aggregation
is intentionally reviewed separately. No real material or binding is modified.
"""
from pathlib import Path
import copy
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform'), str(ROOT / 'tests/w05')]
from test_customer_identity import Fixture, solution, resolve
from test_service_integration import fixture, query, QueryImpactIndex


class IdentityBusinessBoundaries(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.temp.cleanup)

    def identity(self, materials):
        result = solution.identity_evidence(self.f.accounts, materials)
        mapping = resolve([a['source_id'] for a in self.f.accounts], result['evidence'],
                          mapping_version=result['rule_version'],
                          verified_singletons=result['verified_singletons'])
        return result, mapping

    def test_exception_rows_cannot_disappear_behind_valid_file_hash(self):
        """A file-backed abnormal exception cannot become a verified singleton."""
        self.f.account('CRM:SYN-A')
        self.f.operation('SYN-EXCEPTION', 'CRM:SYN-A')
        materials = self.f.finish()
        materials['operational_verification.csv'] = []
        result, mapping = self.identity(materials)
        self.assertEqual(result['verified_singletons'], [])
        self.assertEqual([r['status'] for r in mapping], ['unresolved'])

    def test_valid_from_equal_reference_is_included(self):
        self.f.account('CRM:SYN-A')
        self.f.account('POS:SYN-A')
        self.f.relation('SYN-START', 'CRM:SYN-A', 'POS:SYN-A',
                        valid_from='2026-09-01', confirmed_at='2026-09-01')
        result, mapping = self.identity(self.f.finish(coverage=False))
        self.assertEqual([e['evidence_id'] for e in result['evidence']], ['SYN-START'])
        self.assertEqual({r['status'] for r in mapping}, {'resolved'})
        self.assertEqual(len({r['member_id'] for r in mapping}), 1)

    def test_basis_after_reference_cannot_support_current_identity(self):
        self.f.account('CRM:SYN-A')
        self.f.account('POS:SYN-A')
        self.f.relation('SYN-FUTURE-BASIS', 'CRM:SYN-A', 'POS:SYN-A')
        self.f.rows['business_basis.csv'][0]['checked_at'] = '2026-09-02'
        result, mapping = self.identity(self.f.finish(coverage=False))
        self.assertEqual(result['evidence'], [])
        self.assertEqual({r['status'] for r in mapping}, {'unresolved'})
        self.assertTrue(all(r['member_id'] is None for r in mapping))

    def test_later_confirmation_without_explicit_replacement_stays_conflict(self):
        self.f.account('CRM:SYN-A')
        self.f.account('POS:SYN-A')
        self.f.relation('SYN-OLD-SAME', 'CRM:SYN-A', 'POS:SYN-A',
                        confirmed_at='2026-08-31')
        self.f.relation('SYN-NEW-DIFFERENT', 'CRM:SYN-A', 'POS:SYN-A',
                        conclusion='different', confirmed_at='2026-09-01')
        result, mapping = self.identity(self.f.finish())
        self.assertEqual({e['evidence_id'] for e in result['evidence']},
                         {'SYN-OLD-SAME', 'SYN-NEW-DIFFERENT'})
        self.assertEqual({r['status'] for r in mapping}, {'conflict'})
        self.assertTrue(all(r['member_id'] is None for r in mapping))

    def test_failed_migration_alone_does_not_prove_different_people(self):
        self.f.account('CRM:SYN-A')
        self.f.account('POS:SYN-A')
        self.f.relation('SYN-FAILED', 'POS:SYN-A', 'CRM:SYN-A',
                        migration=True, status='failed')
        result, mapping = self.identity(self.f.finish(coverage=False))
        self.assertEqual(result['evidence'], [])
        self.assertEqual(result['verified_singletons'], [])
        self.assertEqual({r['status'] for r in mapping}, {'unresolved'})
        self.assertTrue(all(r['member_id'] is None for r in mapping))


class ClassificationDenominators(unittest.TestCase):
    EXPECTED_COMPANY = {'candidate': {'A', 'E', 'F'}, 'not_recommended': {'C'},
                        'pending': {'B', 'D'}}

    def assert_partitions(self, result, expected, gap_orders):
        actual = {k: {r['member_id'] for r in rows}
                  for k, rows in result['review_records'].items()}
        self.assertEqual(actual, expected)
        for left, right in [('candidate', 'not_recommended'),
                            ('candidate', 'pending'), ('not_recommended', 'pending')]:
            self.assertFalse(actual[left] & actual[right])
        totals = result['review_totals']
        for name, members in expected.items():
            self.assertEqual(totals[name], len(members))
        self.assertEqual(totals['reviewed_financial_objects'],
                         len(set().union(*expected.values())))
        self.assertEqual(totals['unassigned_batch_gap_orders'], gap_orders)
        self.assertFalse(result['actual_contact_authorized'])

    def test_pagination_does_not_change_object_denominator_or_add_gap_orders(self):
        service = fixture()
        for offset, expected_page in [(0, ['A']), (2, ['F']), (99, [])]:
            with self.subTest(offset=offset):
                result = service.cohort(query(page={'offset': offset, 'limit': 1}))
                self.assert_partitions(result, self.EXPECTED_COMPANY, gap_orders=1)
                self.assertEqual(result['member_ids'], expected_page)
                self.assertEqual(result['review_totals']['reviewed_financial_objects'], 6)
                self.assertEqual(result['page']['total'], 3)

    def test_multiple_quarantined_orders_do_not_multiply_pending_members(self):
        service = fixture(gaps=False)
        # Five independent bad orders: two for B, one for D, two without an
        # exported source account. Six objects still mean 3 + 1 + 2, not 8/9.
        amounts = {'A': 330000, 'B': 299999, 'C': 350000,
                   'D': 360000, 'E': 370000, 'F': 380000}
        gaps = []
        for number, mid in enumerate(['B', 'B', 'D', None, None], 1):
            gaps.append({'issue_id': 'SYN-T' + str(number), 'order_id': 'SYN-Q' + str(number),
                         'source_id': 'CRM:' + mid if mid else 'CRM:SYN-MISSING-' + str(number),
                         'member_id': mid, 'source_file': 'synthetic-orders.csv',
                         'source_row': number, 'ordered_at': '2026-08-01',
                         'status': 'paid', 'paid_cents': 100, 'refund_cents': 120,
                         'reason': 'REFUND_EXCEEDS_PAID', 'processing': 'quarantined',
                         'raw': {'amt_pay': '1.00', 'amt_rfd': '1.20'}})
        service.impact = QueryImpactIndex({
            'reference_date': '2026-09-01', 'coverage': ['2024-09-01', '2026-09-01'],
            'coverage_verified': True, 'version': service.batch_version,
            'members': copy.deepcopy(service.members),
            'mapping': [{'source_id': 'CRM:' + mid, 'member_id': mid} for mid in amounts],
            'orders': [{'order_id': 'SYN-O' + mid, 'source_id': 'CRM:' + mid,
                        'member_id': mid, 'ordered_at': '2026-07-03', 'status': 'paid',
                        'paid_cents': value, 'refund_cents': 0}
                       for mid, value in amounts.items()], 'quarantine': gaps})
        result = service.cohort(query())
        self.assert_partitions(result, self.EXPECTED_COMPANY, gap_orders=2)
        impacts = {r['member_id']: r for r in result['query_impact']['member_impacts']}
        self.assertEqual(len(impacts['B']['records']), 2)
        self.assertEqual(result['review_totals']['pending'], 2)
        self.assertEqual(result['review_totals']['reviewed_financial_objects'], 6)

    def test_unknown_store_is_separate_from_each_store_denominator(self):
        service = fixture()
        company = service.cohort(query())
        store = service.cohort(query(store_ids=['S1']))
        self.assert_partitions(company, self.EXPECTED_COMPANY, gap_orders=1)
        expected_store = {'candidate': {'A', 'E'}, 'not_recommended': {'C'},
                          'pending': {'B', 'D'}}
        self.assert_partitions(store, expected_store, gap_orders=1)
        self.assertEqual(store['registration_unknown_members'], ['F'])
        self.assertEqual(store['review_totals']['registration_unknown_separate'], 1)
        self.assertEqual(store['review_totals']['reviewed_financial_objects'], 5)
        self.assertEqual(service.members['F']['registered_stores'], [])


if __name__ == '__main__':
    unittest.main()
