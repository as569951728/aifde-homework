"""File-backed exception coverage must describe the supplied rows, in row order.

Synthetic inputs and expected identity decisions are declared before the repair.
The unchanged business boundary regression remains in test_business_rule_boundaries.
"""
from pathlib import Path
import copy
import hashlib
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform'), str(ROOT / 'tests/w05')]
from test_customer_identity import Fixture, solution, resolve

EXCEPTIONS = 'operational_verification.csv'


class IdentityExceptionInputIntegrity(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.temp.cleanup)
        self.f.account('CRM:SYN-A')
        self.f.account('CRM:SYN-B')
        self.f.account('CRM:SYN-C')

    def evaluate(self, materials):
        before = copy.deepcopy(materials)
        accounts_before = copy.deepcopy(self.f.accounts)
        result = solution.identity_evidence(self.f.accounts, materials)
        self.assertEqual(materials, before, 'Checking coverage must not rewrite inputs')
        self.assertEqual(self.f.accounts, accounts_before)
        mapping = resolve([a['source_id'] for a in self.f.accounts], result['evidence'],
                          mapping_version=result['rule_version'],
                          verified_singletons=result['verified_singletons'])
        return result, {r['source_id']: r['status'] for r in mapping}

    def assert_unverified(self, materials):
        result, states = self.evaluate(materials)
        self.assertEqual(result['verified_singletons'], [])
        self.assertEqual(states, {'CRM:SYN-A': 'unresolved',
                                  'CRM:SYN-B': 'unresolved',
                                  'CRM:SYN-C': 'unresolved'})
        self.assertIn('ACCOUNT_REVIEW_EXCEPTIONS_NOT_VERIFIED',
                      [r['reason'] for r in result['findings']])
        checks = [r for r in result['findings']
                  if r['reason'] == 'ACCOUNT_REVIEW_COVERAGE_CHECK']
        self.assertTrue(checks)
        self.assertTrue(all(not r['covered'] and not r['exceptions_verified'] for r in checks))

    def test_omitted_exception_rows_cannot_certify_unrelated_or_exception_accounts(self):
        self.f.operation('SYN-AUDIT-A', 'CRM:SYN-A')
        materials = self.f.finish()
        materials[EXCEPTIONS] = []
        self.assert_unverified(materials)

    def test_changed_status_cannot_hide_current_exception(self):
        self.f.operation('SYN-AUDIT-A', 'CRM:SYN-A')
        materials = self.f.finish()
        materials[EXCEPTIONS][0]['status'] = 'revoked'
        self.assert_unverified(materials)

    def test_changed_original_text_breaks_row_provenance(self):
        self.f.operation('SYN-AUDIT-A', 'CRM:SYN-A')
        materials = self.f.finish()
        materials[EXCEPTIONS][0]['summary'] = '替换后的未经核验原文'
        self.assert_unverified(materials)

    def test_extra_supplied_row_is_not_covered_by_file_hash(self):
        self.f.operation('SYN-STAFF-A', 'CRM:SYN-A', kind='employee')
        materials = self.f.finish()
        extra = dict(materials[EXCEPTIONS][0], record_id='SYN-EXTRA', source_id='CRM:SYN-B')
        materials[EXCEPTIONS].append(extra)
        self.assert_unverified(materials)

    def test_reordered_rows_do_not_preserve_source_row_locations(self):
        self.f.operation('SYN-AUDIT-A', 'CRM:SYN-A')
        self.f.operation('SYN-AUDIT-B', 'CRM:SYN-B')
        materials = self.f.finish()
        materials[EXCEPTIONS].reverse()
        self.assert_unverified(materials)

    def test_extra_supplied_field_is_not_a_file_backed_cell(self):
        self.f.operation('SYN-STAFF-A', 'CRM:SYN-A', kind='employee')
        materials = self.f.finish()
        materials[EXCEPTIONS][0]['invented_confirmation'] = 'yes'
        self.assert_unverified(materials)

    def test_real_empty_file_with_matching_hash_allows_covered_singletons(self):
        result, states = self.evaluate(self.f.finish())
        self.assertEqual(result['verified_singletons'], ['CRM:SYN-A', 'CRM:SYN-B', 'CRM:SYN-C'])
        self.assertEqual(set(states.values()), {'singleton'})

    def test_matching_exception_file_only_blocks_affected_account(self):
        self.f.operation('SYN-AUDIT-A', 'CRM:SYN-A')
        result, states = self.evaluate(self.f.finish())
        self.assertEqual(result['verified_singletons'], ['CRM:SYN-B', 'CRM:SYN-C'])
        self.assertEqual(states, {'CRM:SYN-A': 'unresolved', 'CRM:SYN-B': 'singleton',
                                  'CRM:SYN-C': 'singleton'})

    def test_omitted_optional_empty_cell_matches_csv_writer_semantics(self):
        self.f.operation('SYN-STAFF-A', 'CRM:SYN-A', kind='employee', optional_note='')
        self.f.operation('SYN-STAFF-B', 'CRM:SYN-B', kind='employee')
        result, states = self.evaluate(self.f.finish())
        self.assertEqual(result['verified_singletons'], ['CRM:SYN-A', 'CRM:SYN-B', 'CRM:SYN-C'])
        self.assertEqual(set(states.values()), {'singleton'})

    def test_matching_utf8_bom_file_remains_supported(self):
        self.f.operation('SYN-AUDIT-A', 'CRM:SYN-A')
        materials = self.f.finish()
        path = self.f.path / EXCEPTIONS
        path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
        materials['manifest']['sha256'][EXCEPTIONS] = hashlib.sha256(path.read_bytes()).hexdigest()
        result, states = self.evaluate(materials)
        self.assertEqual(result['verified_singletons'], ['CRM:SYN-B', 'CRM:SYN-C'])
        self.assertEqual(states['CRM:SYN-A'], 'unresolved')

    def test_wrong_exception_hash_blocks_coverage_even_with_matching_rows(self):
        materials = self.f.finish()
        materials['manifest']['sha256'][EXCEPTIONS] = '0' * 64
        self.assert_unverified(materials)

    def test_missing_exception_file_blocks_coverage(self):
        materials = self.f.finish()
        (self.f.path / EXCEPTIONS).unlink()
        self.assert_unverified(materials)


if __name__ == '__main__':
    unittest.main()
