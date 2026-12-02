"""Independent lifecycle contract cases, with real guards and a versioned test service.

The starting point is an explicitly constructed reconciled state, not a claim of
native prepare/financial recomputation. Real inbox, package verification, binding
loader, hashes, approvals and close/reopen code execute without mocking. Native
amount/identity recomputation stays covered by separately retained native runs.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import copy
import importlib.util
import unittest

ROOT = Path(__file__).resolve().parents[2]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

transaction = load('review_lifecycle_transaction', ROOT / 'customer/w05/transaction_adoption.py')
rule = load('review_lifecycle_rule', ROOT / 'customer/w05/rule_adoption.py')
fixture = load('review_lifecycle_fixture', Path(__file__).with_name('adoption_fixture.py'))
rule_fixture = load('review_lifecycle_rule_fixture', Path(__file__).with_name('rule_adoption_fixture.py'))
from fde_product.w05.records import dump, read_json, sha


class LifecycleFixture:
    """Fixture helper, deliberately not a TestCase/import of earlier test classes."""
    def initialize(self, rule_mode=False):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        factory = rule_fixture if rule_mode else fixture
        self.fixture = factory.make(self.root / 'source')
        self.args = factory.package(self.fixture)
        self.expected = self.root / 'expected.json'
        dump(self.expected, {'query': {}, 'expected': {'before': {}, 'after': {}},
                             'scope': 'lifecycle guards; no financial recomputation asserted'})
        self.path = self.root / 'run'
        cls = rule.RuleAdoptionRun if rule_mode else transaction.AdoptionRun
        self.run = cls.create(**self.args, expectation=self.expected, output=self.path)
        self.issue = self.fixture['issues'][0]['issue_id']
        self.proof = self.fixture['root'] / 'package-SYNTHETIC.txt'
        self.binding = self.path / 'contract-service/binding.json'
        home = self.binding.parent
        (home / 'project').mkdir(parents=True)
        dump(home / 'project/dataset.json', {'id': 'SYNTHETIC-LIFECYCLE'})
        (home / 'service.py').write_text(
            "class ReadOnlyFixture:\n"
            " def schemas(self):\n"
            "  return [{'type':'function','function':{'name':n,'parameters':{'type':'object'}}} "
            "for n in ['member_cohort','get_member','member_relations','retrieve_knowledge']]\n"
            " def call(self,name,args):return {'status':'ok','actual_contact_authorized':False,'fixture_only':True}\n"
            "def create_service(context):return ReadOnlyFixture()\n")
        (home / 'versioned-input.json').write_text('{"synthetic":true}\n')
        dump(self.binding, {'version': 'w05-member-binding-1', 'project': 'project',
                            'module': 'service.py', 'module_sha256': sha(home / 'service.py'),
                            'configuration': {'state': 'state', 'objects': 'objects'},
                            'module_dependencies': {n: sha(home / n) for n in
                                                   ['service.py', 'project/dataset.json', 'versioned-input.json']}})
        # Explicit contract-state fixture: production reconciliation is not mocked.
        sources = self.fixture['issues'][0]['source_ids']
        self.report = {'passed': True, 'scope': 'synthetic lifecycle contract fixture',
                       'actual': {'after': {'policies_by_source': {
                           sid: {'identity_status': 'verified', 'pending_reasons': []} for sid in sources}}}}
        self.store_report()
        dump(self.path / 'after-query.json', {'review_records': {'pending': []}})
        state = self.run.status()
        state.update(state='reconciled', binding=str(self.binding),
                     binding_sha256=sha(self.binding), reconciliation_sha256=sha(self.path / 'reconciliation.json'))
        transaction.atomic(self.path / 'run.json', state)

    def store_report(self):
        dump(self.path / 'reconciliation.json', self.report)
        if (self.path / 'run.json').exists():
            state = self.run.status()
            state['reconciliation_sha256'] = sha(self.path / 'reconciliation.json')
            transaction.atomic(self.path / 'run.json', state)

    def approval(self, event_id='SYN-ACTIVATE', **changes):
        return {**{'event_id': event_id, 'run_id': self.run.status()['run_id'],
                   'reviewer': 'synthetic-project-reviewer', 'reviewed_at': '2026-09-01',
                   'reason': 'Synthetic lifecycle check, no customer approval',
                   'basis_location': str(self.proof), 'basis_sha256': sha(self.proof),
                   'decision': 'approve', 'all_required_differences_explained': True}, **changes}

    def assert_rejected_without_state_change(self, code, action):
        original = (self.path / 'run.json').read_bytes()
        with self.assertRaisesRegex(ValueError, code):
            action()
        self.assertEqual((self.path / 'run.json').read_bytes(), original)


class AdoptionLifecycleTests(LifecycleFixture, unittest.TestCase):
    def setUp(self):
        self.initialize()

    def test_activate_close_reopen_preserves_events_and_blocks_query(self):
        self.run.activate(self.approval())
        result = self.run.call('get_member', {'member_id': 'SYN-A'})
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['actual_contact_authorized'])
        self.run.close(self.issue, self.approval('SYN-CLOSE', all_gaps_resolved=True))
        self.assertEqual(self.run.status()['cases'][self.issue], 'closed')
        self.run.reopen(self.issue, self.approval('SYN-REOPEN', reason='New synthetic conflicting evidence'))
        state = self.run.status()
        self.assertEqual([e['action'] for e in state['events']], ['activate', 'close', 'reopen'])
        self.assertEqual(state['cases'][self.issue], 'reopened_pending')
        self.assertTrue(state['suspended'])
        self.assert_rejected_without_state_change('ACTIVE_RUN_REQUIRED', lambda: self.run.call('get_member', {}))

    def test_activation_and_close_replays_are_idempotent(self):
        request = self.approval()
        first = self.run.activate(request)
        self.assertEqual(self.run.activate(copy.deepcopy(request)), first)
        request = self.approval('SYN-CLOSE', all_gaps_resolved=True)
        first = self.run.close(self.issue, request)
        self.assertEqual(self.run.close(self.issue, copy.deepcopy(request)), first)
        self.assertEqual(len(self.run.status()['events']), 2)

    def test_reused_event_with_changed_request_is_rejected(self):
        self.run.activate(self.approval())
        self.assert_rejected_without_state_change('EVENT_ID_CONFLICT', lambda: self.run.activate(self.approval(reason='Changed meaning')))

    def test_failed_reconciliation_cannot_activate_even_with_valid_hash(self):
        self.report['passed'] = False
        self.store_report()
        self.assert_rejected_without_state_change('RECONCILIATION_CHANGED', lambda: self.run.activate(self.approval()))

    def test_reconciliation_tamper_blocks_activation(self):
        (self.path / 'reconciliation.json').write_text('{"passed":true,"changed":true}')
        self.assert_rejected_without_state_change('RECONCILIATION_CHANGED', lambda: self.run.activate(self.approval()))

    def test_binding_tamper_blocks_activation(self):
        self.binding.write_text(self.binding.read_text() + '\n')
        self.assert_rejected_without_state_change('BINDING_CHANGED', lambda: self.run.activate(self.approval()))

    def test_bound_dependency_drift_blocks_real_loader(self):
        (self.binding.parent / 'versioned-input.json').write_text('{"changed":true}')
        self.assert_rejected_without_state_change('MEMBER_DEPENDENCY_VERSION_CHANGED', lambda: self.run.activate(self.approval()))

    def test_wrong_run_or_unexplained_difference_cannot_activate(self):
        for request, code in [(self.approval(run_id='another-run'), 'REVIEW_RUN_MISMATCH'),
                              (self.approval(all_required_differences_explained=False), 'REVIEW_APPROVAL_REQUIRED')]:
            with self.subTest(code=code):
                self.assert_rejected_without_state_change(code, lambda: self.run.activate(request))

    def test_review_withdrawal_after_activation_blocks_call_and_close(self):
        self.run.activate(self.approval())
        box = fixture.intake.EvidenceInbox(self.args['inbox'])
        box.review({'event_id': 'SYN-WITHDRAW', 'record_id': 'SYN-E1', 'record_version': '1',
                    'decision': 'pending', 'reviewer': 'synthetic-reviewer', 'reviewed_at': '2026-09-01',
                    'basis_location': str(self.proof), 'basis_sha256': sha(self.proof), 'reason': 'Need more evidence'})
        self.assert_rejected_without_state_change('NOT_VERIFIED', lambda: self.run.call('get_member', {}))
        self.assert_rejected_without_state_change('NOT_VERIFIED', lambda: self.run.close(self.issue, self.approval('SYN-CLOSE', all_gaps_resolved=True)))
        self.assertEqual(self.run.status()['cases'][self.issue], 'pending')

    def test_conflicting_material_after_activation_invalidates_old_plan(self):
        self.run.activate(self.approval())
        incoming = read_json(self.fixture['root'] / 'package-input.json')
        incoming[0]['proposed_values']['refund_cents'] = 3000
        changed = self.root / 'conflicting-return.json'
        dump(changed, incoming)
        outcome = fixture.intake.EvidenceInbox(self.args['inbox']).intake(changed)
        self.assertEqual(outcome['rows'][0]['code'], 'RECORD_VERSION_CONFLICT')
        self.assert_rejected_without_state_change('ISSUE_CONFLICT_PENDING', lambda: self.run.call('get_member', {}))
        self.assert_rejected_without_state_change('ISSUE_CONFLICT_PENDING', lambda: self.run.close(self.issue, self.approval('SYN-CLOSE', all_gaps_resolved=True)))

    def test_reopened_batch_cannot_reactivate_with_new_approval(self):
        self.run.activate(self.approval())
        self.run.close(self.issue, self.approval('SYN-CLOSE', all_gaps_resolved=True))
        self.run.reopen(self.issue, self.approval('SYN-REOPEN'))
        self.assert_rejected_without_state_change('REOPENED_CASE_REQUIRES_NEW_BATCH', lambda: self.run.activate(self.approval('SYN-NEW-ACTIVATE')))


class RuleClosureBoundaryTests(LifecycleFixture, unittest.TestCase):
    def setUp(self):
        self.initialize(rule_mode=True)
        self.run.activate(self.approval())

    def close(self):
        return self.run.close(self.issue, self.approval('SYN-CLOSE', all_gaps_resolved=True))

    def test_identity_gap_blocks_close_despite_human_resolved_flag(self):
        self.report['actual']['after']['policies_by_source']['CRM:SYN-A']['identity_status'] = 'unresolved'
        self.store_report()
        self.assert_rejected_without_state_change('OTHER_GAPS_STILL_PENDING', self.close)

    def test_operational_gap_blocks_close_despite_human_resolved_flag(self):
        self.report['actual']['after']['policies_by_source']['CRM:SYN-A']['pending_reasons'] = ['EMPLOYEE_SCOPE_UNCONFIRMED']
        self.store_report()
        self.assert_rejected_without_state_change('OTHER_GAPS_STILL_PENDING', self.close)

    def test_query_gap_for_same_source_blocks_close(self):
        dump(self.path / 'after-query.json', {'review_records': {'pending': [{'source_ids': ['POS:SYN-B']}]}})
        self.assert_rejected_without_state_change('OTHER_GAPS_STILL_PENDING', self.close)

    def test_unrelated_source_gap_does_not_close_or_block_other_issue(self):
        dump(self.path / 'after-query.json', {'review_records': {'pending': [{'source_ids': ['CRM:SYN-C']}]}})
        self.close()
        self.assertEqual(self.run.status()['cases'], {self.issue: 'closed'})

    def test_all_related_gaps_clear_allows_scoped_close(self):
        self.close()
        self.assertEqual(self.run.status()['cases'][self.issue], 'closed')
        self.assertFalse(self.run.status()['actual_contact_authorized'])


if __name__ == '__main__':
    unittest.main()
