"""Independent S1 scenarios: synthetic inputs, business expectations, real resolver.

Run with a Python containing the locked Pydantic and PyYAML versions.
This does not substitute for prepare/bind, generated ORM, or official A–E runs.
"""
import copy
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform'))
spec = importlib.util.spec_from_file_location('qinghe_s1', ROOT / 'customer/w05/solution.py')
solution = importlib.util.module_from_spec(spec)
spec.loader.exec_module(solution)
from fde_product.w05.identity import resolve
from fde_product.w05.presentation import attribute_text


class Fixture:
    """Create explicitly synthetic public-shaped records, not expected mappings."""
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='w05-s1-fixture-')
        self.path = Path(self.temp.name)
        self.accounts = []
        self.rows = {n: [] for n in ['crm_member_export.csv', 'pos_member_export.csv',
                     'migration_records.csv', 'account_review_records.csv',
                     'operational_verification.csv', 'business_basis.csv']}

    def account(self, sid, name='示例会员', tier='银卡', store='S1', mobile='138****0000'):
        system, number = sid.split(':', 1)
        filename = 'crm_member_export.csv' if system == 'CRM' else 'pos_member_export.csv'
        raw = ({'hy_id': number, 'nm': name, 'mobile': mobile, 'lv': tier, 'reg_shop': store}
               if system == 'CRM' else {'pos_member_id': number, 'name': name, 'mobile': mobile})
        self.rows[filename].append(raw)
        account = {'source_id': sid, 'system': system, 'source_file': filename,
                   'source_row': len(self.rows[filename]), 'registered_store': store if system == 'CRM' else None,
                   'raw': raw}
        self.accounts.append(account)
        return account

    def proof(self, rid, kind, source_ids):
        row = {'document_id': 'B-' + rid, 'kind': kind, 'source_accounts': '|'.join(source_ids),
               'checked_at': '2026-08-31', 'checked_material': '合成：核对开户/迁移资料', 'issuer': '合成核查方'}
        self.rows['business_basis.csv'].append(row)
        return {'basis_file': 'business_basis.csv', 'basis_row': str(len(self.rows['business_basis.csv'])),
                'basis_document_id': row['document_id']}

    def relation(self, rid, left, right, conclusion='same', migration=False, **changes):
        filename = 'migration_records.csv' if migration else 'account_review_records.csv'
        kind = 'MIGRATION_RECEIPT' if migration else 'ACCOUNT_REVIEW'
        record = {'record_id': rid, 'status': 'success' if migration else 'current',
                  'valid_from': '2026-08-31', 'valid_until': '2026-09-02',
                  'scope': 'specified_accounts', 'summary': '合成身份核查', 'replaces_record_id': '',
                  **self.proof(rid, kind, [left, right])}
        if migration:
            record.update(pos_source_id=left, crm_source_id=right, business_date='2026-08-31')
        else:
            record.update(left_source_id=left, right_source_id=right,
                          confirmed_at='2026-08-31', conclusion=conclusion)
        record.update(changes)
        self.rows[filename].append(record)
        return record

    def operation(self, rid, sid, kind='abnormal_identity', **changes):
        record = {'record_id': rid, 'source_id': sid, 'kind': kind, 'conclusion': 'confirmed',
                  'status': 'current', 'scope': 'member' if kind == 'employee' else 'account',
                  'confirmed_at': '2026-08-31', 'valid_from': '2026-08-31', 'valid_until': '2026-09-02',
                  'summary': '合成运营核查', **self.proof(rid, 'STAFF_REGISTER' if kind == 'employee' else 'REGISTRATION_AUDIT', [sid])}
        record.update(changes); self.rows['operational_verification.csv'].append(record)
        return record

    def finish(self, coverage=True):
        hashes = {}
        for filename, rows in self.rows.items():
            columns = sorted(set().union(*(r.keys() for r in rows))) if rows else ['record_id']
            with (self.path / filename).open('w', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=columns)
                writer.writeheader(); writer.writerows(rows)
            hashes[filename] = hashlib.sha256((self.path / filename).read_bytes()).hexdigest()
        cov = {'reference_date': '2026-09-01', 'account_review': {
            'scope_files': ['crm_member_export.csv', 'pos_member_export.csv'],
            'file_sha256': {n: hashes[n] for n in ['crm_member_export.csv', 'pos_member_export.csv']},
            'exceptions_file': 'operational_verification.csv', 'reviewed_at': '2026-08-31',
            'statement': '合成：导出账户开户留档已核，例外另列。'}} if coverage else {}
        return {'raw_dir': str(self.path), 'reference_date': '2026-09-01',
                'manifest': {'sha256': hashes}, 'coverage': cov, **copy.deepcopy(self.rows)}


class IdentityCases(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.temp.cleanup)

    def run_identity(self, materials=None):
        result = solution.identity_evidence(self.f.accounts, materials or self.f.finish())
        mapping = resolve([a['source_id'] for a in self.f.accounts], result['evidence'],
                          mapping_version=result['rule_version'], verified_singletons=result['verified_singletons'])
        return result, {r['source_id']: r for r in mapping}

    def test_valid_migration_and_failed_attempt(self):
        """Valid success survives failed/revoked/unknown historical attempts."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        self.f.relation('success', 'POS:P', 'CRM:A', migration=True)
        for state in ['failed', 'revoked', 'unknown']:
            self.f.relation(state, 'POS:P', 'CRM:A', migration=True, status=state)
        result, mapping = self.run_identity()
        self.assertEqual([e['evidence_id'] for e in result['evidence']], ['success'])
        self.assertEqual(mapping['CRM:A']['member_id'], mapping['POS:P']['member_id'])
        self.assertEqual(mapping['CRM:A']['status'], 'resolved')

    def test_missing_endpoint_preserves_history_without_placeholder(self):
        """Missing export endpoint is a finding; no fake account or graph edge."""
        self.f.account('CRM:A'); self.f.relation('old', 'CRM:A', 'CRM:absent')
        result, mapping = self.run_identity()
        self.assertEqual(result['evidence'], [])
        self.assertEqual(set(mapping), {'CRM:A'})
        self.assertEqual(mapping['CRM:A']['status'], 'singleton')
        missing = [r for r in result['findings'] if r['reason'] == 'SOURCE_NOT_IN_EXPORT']
        self.assertEqual(missing[0]['missing_source_ids'], ['CRM:absent'])
        self.assertEqual(missing[0]['raw']['record_id'], 'old')

    def test_weak_fields_cannot_merge_or_verify_without_coverage(self):
        """Same name/phone proves neither sameness nor independent identity."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        result, mapping = self.run_identity(self.f.finish(coverage=False))
        self.assertEqual(result['evidence'], [])
        self.assertEqual(result['verified_singletons'], [])
        self.assertEqual({r['status'] for r in mapping.values()}, {'unresolved'})

    def test_coverage_proves_independent_sources_despite_weak_similarity(self):
        """Covered independent openings stay separate despite equal weak fields."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        result, mapping = self.run_identity()
        self.assertEqual(result['evidence'], [])
        self.assertEqual({r['status'] for r in mapping.values()}, {'singleton'})
        self.assertNotEqual(mapping['CRM:A']['member_id'], mapping['POS:P']['member_id'])

    def test_different_pair_is_not_independent_opening_proof(self):
        """A different-person pair alone does not make either endpoint verified."""
        self.f.account('CRM:A'); self.f.account('CRM:B')
        self.f.relation('different', 'CRM:A', 'CRM:B', 'different')
        _, mapping = self.run_identity(self.f.finish(coverage=False))
        self.assertEqual({r['status'] for r in mapping.values()}, {'unresolved'})

    def test_transitive_same_with_different_is_component_conflict(self):
        """A=B, B=C, A!=C affects this component, not an unrelated D."""
        for sid in ['CRM:A', 'CRM:B', 'POS:C', 'CRM:D']:self.f.account(sid)
        self.f.relation('AB', 'CRM:A', 'CRM:B')
        self.f.relation('BC', 'CRM:B', 'POS:C')
        self.f.relation('AC', 'CRM:A', 'POS:C', 'different')
        _, mapping = self.run_identity()
        for sid in ['CRM:A', 'CRM:B', 'POS:C']:
            self.assertEqual(mapping[sid]['status'], 'conflict'); self.assertIsNone(mapping[sid]['member_id'])
        self.assertEqual(mapping['CRM:D']['status'], 'singleton')

    def test_invalid_basis_correction_cannot_retire_old_evidence(self):
        """A newer correction with missing basis does not retire valid same proof."""
        self.f.account('CRM:A'); self.f.account('CRM:B')
        self.f.relation('old', 'CRM:A', 'CRM:B')
        self.f.relation('new', 'CRM:A', 'CRM:B', 'different', replaces_record_id='old', basis_row='999')
        result, mapping = self.run_identity()
        self.assertEqual([r['evidence_id'] for r in result['evidence']], ['old'])
        self.assertEqual(mapping['CRM:A']['status'], 'resolved')

    def test_valid_explicit_correction_retires_old_evidence(self):
        """Explicit, grounded correction replaces old relation; preserve both in audit."""
        self.f.account('CRM:A'); self.f.account('CRM:B')
        self.f.relation('old', 'CRM:A', 'CRM:B')
        self.f.relation('new', 'CRM:A', 'CRM:B', 'different', replaces_record_id='old')
        result, mapping = self.run_identity()
        self.assertEqual([(r['evidence_id'], r['relation']) for r in result['evidence']], [('new', 'different')])
        self.assertTrue(any(r['reason'] == 'EXPLICITLY_REPLACED' and r['record_id'] == 'old' for r in result['findings']))
        self.assertNotEqual(mapping['CRM:A']['member_id'], mapping['CRM:B']['member_id'])

    def test_effective_interval_is_half_open_and_future_confirmation_is_ignored(self):
        """valid_until equal reference is expired; confirmation after reference unusable."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        self.f.relation('expired', 'CRM:A', 'POS:P', valid_until='2026-09-01')
        self.f.relation('future', 'CRM:A', 'POS:P', confirmed_at='2026-09-02')
        result, _ = self.run_identity()
        self.assertEqual(result['evidence'], [])
        self.assertTrue({'OUTSIDE_EFFECTIVE_INTERVAL', 'CONFIRMATION_AFTER_REFERENCE_DATE'} <= {r['reason'] for r in result['findings']})

    def test_coverage_hash_mismatch_is_limited_to_affected_source(self):
        """A false CRM coverage hash cannot verify CRM; other valid scope continues."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        material = self.f.finish(); material['coverage']['account_review']['file_sha256']['crm_member_export.csv'] = '0'*64
        result, mapping = self.run_identity(material)
        self.assertEqual(result['verified_singletons'], ['POS:P'])
        self.assertEqual(mapping['CRM:A']['status'], 'unresolved')

    def test_missing_exception_file_prevents_unqualified_singletons(self):
        """The coverage statement alone cannot hide missing exception material."""
        self.f.account('CRM:A'); material = self.f.finish()
        (self.f.path / 'operational_verification.csv').unlink()
        result, mapping = self.run_identity(material)
        self.assertEqual(result['verified_singletons'], [])
        self.assertEqual(mapping['CRM:A']['status'], 'unresolved')

    def test_account_exception_and_employee_are_different_identity_facts(self):
        """Abnormal registration cannot assert independent identity; staff can be known."""
        self.f.account('CRM:A'); self.f.account('CRM:B')
        self.f.operation('abnormal', 'CRM:A')
        self.f.operation('staff', 'CRM:B', kind='employee')
        _, mapping = self.run_identity()
        self.assertEqual(mapping['CRM:A']['status'], 'unresolved')
        self.assertEqual(mapping['CRM:B']['status'], 'singleton')

    def test_account_operational_exception_does_not_unmerge_valid_identity(self):
        """A single account exclusion doesn't erase separately verified same-person proof."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        self.f.relation('same', 'CRM:A', 'POS:P');self.f.operation('abnormal', 'CRM:A')
        _, mapping = self.run_identity()
        self.assertEqual({r['status'] for r in mapping.values()}, {'resolved'})

    def test_credible_unresolved_relation_stays_unresolved(self):
        """An explicitly unresolved review is not converted into independent openings."""
        self.f.account('CRM:A'); self.f.account('POS:P')
        self.f.relation('review', 'CRM:A', 'POS:P', 'unresolved')
        _, mapping = self.run_identity()
        self.assertEqual({r['status'] for r in mapping.values()}, {'unresolved'})

    def test_competing_and_cyclic_corrections_do_not_choose_latest(self):
        """Competing/cyclic replacements cause review, not arbitrary winner selection."""
        self.f.account('CRM:A');self.f.account('CRM:B')
        self.f.relation('old', 'CRM:A', 'CRM:B')
        self.f.relation('n1', 'CRM:A', 'CRM:B', 'different', replaces_record_id='old')
        self.f.relation('n2', 'CRM:A', 'CRM:B', replaces_record_id='old')
        _, mapping = self.run_identity()
        self.assertEqual({r['status'] for r in mapping.values()}, {'unresolved'})
        self.f.rows['account_review_records.csv'][1]['replaces_record_id'] = 'n2'
        self.f.rows['account_review_records.csv'][2]['replaces_record_id'] = 'n1'
        result, mapping = self.run_identity()
        self.assertEqual({r['status'] for r in mapping.values()}, {'unresolved'})
        self.assertTrue(any(r['reason'] == 'CYCLIC_REPLACEMENT' for r in result['findings']))

    def test_basis_must_cover_both_endpoints_and_source_position(self):
        """A valid document ID without correct account coverage/row isn't sufficient."""
        self.f.account('CRM:A');self.f.account('CRM:B')
        self.f.relation('pair', 'CRM:A', 'CRM:B')
        self.f.rows['business_basis.csv'][0]['source_accounts'] = 'CRM:A'
        result, _ = self.run_identity()
        self.assertEqual(result['evidence'], [])
        self.assertTrue(any(r['reason'] == 'BASIS_ACCOUNT_SCOPE_MISMATCH' for r in result['findings']))

    def test_duplicate_ids_fail_explicitly(self):
        """Duplicate input account/record IDs cannot silently overwrite evidence."""
        self.f.account('CRM:A'); self.f.account('CRM:B')
        self.f.relation('pair', 'CRM:A', 'CRM:B')
        material=self.f.finish();material['account_review_records.csv'].append(copy.deepcopy(material['account_review_records.csv'][0]))
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_BUSINESS_RECORD_ID'):
            solution.identity_evidence(self.f.accounts, material)
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_SOURCE_ACCOUNT'):
            solution.identity_evidence(self.f.accounts+[self.f.accounts[0]], self.f.finish())

    def test_attribute_conflicts_and_missing_values_are_distinct(self):
        """Multiple known name/tier values remain conflicts; missing is not a rival value."""
        self.f.account('CRM:A', name='张三', tier='银卡', store='S1')
        self.f.account('CRM:B', name='张先生', tier='金卡', store='S2')
        self.f.account('POS:P', name='NULL')
        before=copy.deepcopy(self.f.accounts)
        attrs=solution.member_attributes('synthetic', self.f.accounts)
        self.assertIsNone(attrs['display_name']);self.assertIsNone(attrs['tier'])
        self.assertEqual(set(attrs['conflicts']['name']), {'张三','张先生'})
        self.assertEqual(set(attrs['conflicts']['tier']), {'银卡','金卡'})
        self.assertEqual(attrs['registered_stores'], ['S1','S2'])
        self.assertEqual(attrs['sources'][-1]['fields']['registered_store']['status'], 'missing')
        self.assertEqual(before,self.f.accounts)
        self.assertIn('来源值冲突', attribute_text(attrs, 'tier', attrs['tier']))

    def test_unique_known_value_is_not_a_conflict_with_missing(self):
        """CRM known name/tier plus missing POS attribute retains the one known value."""
        self.f.account('CRM:A', name=' 张三 ');self.f.account('POS:P', name='无')
        attrs=solution.member_attributes('synthetic', self.f.accounts)
        self.assertEqual(attrs['display_name'],'张三');self.assertEqual(attrs['tier'],'银卡')
        self.assertEqual(attrs['conflicts'],{})
        self.assertEqual(attrs['sources'][0]['fields']['name']['raw'],' 张三 ')

    def test_financial_bucket_attributes_do_not_assert_verified_identity(self):
        """Attributes can describe a bucket but never set its identity_status."""
        self.f.account('POS:P')
        attrs=solution.member_attributes('Xsynthetic',self.f.accounts)
        self.assertNotIn('identity_status',attrs);self.assertEqual(attrs['registered_stores'],[])

    def test_reordering_sources_does_not_select_a_different_representative(self):
        """Source ordering must not change attributes or choose first conflicting value."""
        self.f.account('CRM:B',name='甲');self.f.account('CRM:A',name='乙')
        self.assertEqual(solution.member_attributes('U',self.f.accounts),solution.member_attributes('U',list(reversed(self.f.accounts))))

    def test_model_source_declares_required_relationships(self):
        """Static schema source check only; this is not official LinkML generation."""
        import yaml
        source=(ROOT/'customer/w05/member.linkml.yaml').read_text()
        model=yaml.safe_load(source);self.assertNotIn('TODO',source)
        self.assertEqual(model['classes']['Member']['slots'],['id','display_name','identity_status','source_accounts','registered_stores','payload'])
        self.assertEqual(model['slots']['source_accounts']['range'],'SourceAccount')
        self.assertTrue(model['slots']['source_accounts']['multivalued'])
        self.assertEqual(model['slots']['registered_stores']['range'],'Store')
        self.assertEqual(model['slots']['source_row']['range'],'integer')


class RecordingResult(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):super().__init__(*args,**kwargs);self.rows=[]
    def addSuccess(self,test):
        super().addSuccess(test);self.rows.append({'id':test.id(),'expected':test.shortDescription(),'result':'passed'})
    def addFailure(self,test,err):
        super().addFailure(test,err);self.rows.append({'id':test.id(),'expected':test.shortDescription(),'result':'failed','error':self._exc_info_to_string(err,test)})
    def addError(self,test,err):
        super().addError(test,err);self.rows.append({'id':test.id(),'expected':test.shortDescription(),'result':'error','error':self._exc_info_to_string(err,test)})


if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(IdentityCases)
    run=unittest.TextTestRunner(verbosity=2,resultclass=RecordingResult).run(suite)
    if len(sys.argv)>1:
        path=Path(sys.argv[1]);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps({'scope':'S1 synthetic cases; actual public resolver, static YAML check',
            'tests_run':run.testsRun,'success':run.wasSuccessful(),'cases':run.rows,
            'python':sys.executable,'w05_full_environment_verified':False,'official_A_E':'not_run'},ensure_ascii=False,indent=2)+'\n')
    sys.exit(not run.wasSuccessful())
