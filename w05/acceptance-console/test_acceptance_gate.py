"""An intercepted model answer is not a successful business answer."""
import copy
import tempfile
import unittest
from pathlib import Path
from data import catalog
from store import Store

class AcceptanceGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'console.sqlite')
        self.case = next(c for c in catalog() if c['id'] == 'A1')
        self.checks = list(range(len(self.case['expected'])))
    def tearDown(self): self.tmp.cleanup()
    def finish(self, response, token='one'):
        run = self.store.create_run('A1', self.case['prompt'], token)
        self.store.finish(run['id'], response)
        return run['id']
    def response(self, status='incomplete'):
        return {'status': status, 'session_id': 'synthetic', 'result': {
            'status': status, 'summary': '合成：按原依据保留待核。',
            'validation_passed': True, 'validation_code': 'GROUNDED'}}
    def accept(self, run_id):
        return self.store.review(run_id, '通过', '测试复核人', '独立合成用例', self.checks)
    def test_typed_contract_failure_cannot_pass(self):
        response = self.response(); response['result'].update(validation_passed=False,
            validation_code='FINAL_TYPED_CONTRACT', model_claim={'summary': '不合格原答'})
        run_id = self.finish(response)
        with self.assertRaises(ValueError): self.accept(run_id)
        self.assertEqual(self.store.get(run_id)['response'], response)
    def test_failed_validator_cannot_hide_behind_grounded_code(self):
        response = self.response(); response['result']['validation_passed'] = False
        with self.assertRaises(ValueError): self.accept(self.finish(response))
    def test_true_flag_does_not_override_rejection_code(self):
        response = self.response(); response['result']['validation_code'] = 'FINAL_EVIDENCE'
        with self.assertRaises(ValueError): self.accept(self.finish(response))
    def test_missing_validation_is_not_accepted(self):
        response = self.response(); del response['result']['validation_passed']
        with self.assertRaises(ValueError): self.accept(self.finish(response))
    def test_string_boolean_is_not_validation(self):
        response = self.response(); response['result']['validation_passed'] = 'true'
        with self.assertRaises(ValueError): self.accept(self.finish(response))
    def test_fallback_model_claim_requires_investigation(self):
        response = self.response(); response['result']['model_claim'] = {'summary':'bad'}
        with self.assertRaises(ValueError): self.accept(self.finish(response))
    def test_grounded_pending_business_result_can_pass(self):
        run_id = self.finish(self.response())
        self.assertEqual(self.accept(run_id)['decision'], '通过')
        self.assertTrue(self.store.get(run_id)['acceptance_eligible'])
    def test_grounded_supported_refusal_can_pass(self):
        self.assertEqual(self.accept(self.finish(self.response('refused')))['decision'], '通过')
    def test_legacy_failure_normalizes_without_rewriting_evidence(self):
        response = self.response(); response['result'].update(validation_passed=False,validation_code='FINAL_TYPED_CONTRACT')
        run_id = self.finish(response); run = self.store.get(run_id)
        run.update(state='completed'); self.store.update(run)
        with self.assertRaises(ValueError): self.accept(run_id)
        with self.store.db() as db:
            import json
            raw=json.loads(db.execute('SELECT payload FROM runs WHERE id=?',(run_id,)).fetchone()[0])
        self.assertEqual(raw['state'], 'completed')
        self.assertEqual(raw['response'], response)
    def test_failure_can_be_recorded_as_not_passed(self):
        response=self.response();response['result'].update(validation_passed=False,validation_code='FINAL_TYPED_CONTRACT')
        run_id=self.finish(response)
        self.assertEqual(self.store.review(run_id,'不通过','复核人','保留失败',[])['decision'],'不通过')

if __name__ == '__main__': unittest.main()
