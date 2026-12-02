import tempfile, unittest
from pathlib import Path
from data import catalog, issues, resolution, totals
from store import Store

class DataTests(unittest.TestCase):
    def test_complete_register_and_denominators(self):
        rows = issues()
        self.assertEqual(len(rows), 2351)
        self.assertEqual(len({x['id'] for x in rows}), 2351)
        self.assertEqual(totals()['orders']['total'], 195924)
        self.assertEqual(sum(x['count'] for x in totals()['orders']['parts']), 195924)
        self.assertEqual(totals()['sources']['union'], 14076)
        self.assertTrue(all(x['state'] == 'pending_evidence' for x in rows))

    def test_identity_group_is_linked_and_not_adopted(self):
        group=next(x for x in issues() if x['id']=='IDENTITY-G001')
        self.assertEqual(group['account_count'],12001)
        self.assertFalse(resolution(group)['implemented'])
        self.assertEqual(totals()['issues']['total'],2351)

    def test_current_state_not_stale_interview_execution_state(self):
        row = next(x for x in issues() if x['id'] == 'TXN-001')
        self.assertIn('隔离', row['handling'])
        self.assertNotIn('未执行正式prepare', row['handling'])
        self.assertIn('未执行正式prepare', row['original']['original_payload']['isolation_state'])

    def test_supported_resolution_does_not_restore_missing_account(self):
        a = next(x for x in issues() if x['id'] == 'TXN-001')
        b = next(x for x in issues() if x['id'] == 'TXN-032')
        self.assertTrue(resolution(a)['implemented'])
        self.assertFalse(resolution(b)['implemented'])
        self.assertFalse(resolution(next(x for x in issues() if x['id'] == 'HIST-01'))['implemented'])

    def test_case_answers_never_count_as_current_execution(self):
        cases = catalog()
        self.assertEqual(len(cases), 10)
        self.assertTrue(all(c['prompt'] and c['background'] and c['expected'] for c in cases))
        self.assertTrue(all('run' not in c for c in cases))
        self.assertEqual(next(c for c in cases if c['id']=='A2')['depends_on'], 'A1')
        self.assertIn('CRM:O20260814000186', str(next(c for c in cases if c['id']=='A2')['expected']))

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name)/'test.sqlite')
    def tearDown(self): self.temp.cleanup()
    def make(self, token='one', case='A1', text=None, parent=None):
        c=next(c for c in catalog() if c['id']==case)
        return self.store.create_run(case, text or c['prompt'], token, parent)
    def test_idempotency_and_conflicting_replay(self):
        a=self.make(); b=self.make()
        self.assertEqual(a['id'], b['id'])
        with self.assertRaises(ValueError): self.make(text='changed')
    def test_no_simultaneous_runs(self):
        self.make()
        with self.assertRaises(ValueError): self.make(token='two')
    def test_a2_requires_successful_original_a1(self):
        with self.assertRaises(ValueError): self.make(case='A2')
        a=self.make(text='custom')
        self.store.finish(a['id'], {'status':'completed','session_id':'s','result':{'status':'completed','validation_passed':True,'validation_code':'GROUNDED'}})
        with self.assertRaises(ValueError): self.make(case='A2', parent=a['id'], token='second')
    def test_a2_reuses_exact_session(self):
        a=self.make(); self.store.finish(a['id'], {'status':'completed','session_id':'session-a','result':{'status':'completed','validation_passed':True,'validation_code':'GROUNDED'}})
        b=self.make(case='A2',parent=a['id'],token='two')
        self.assertEqual(b['session_id'],'session-a')
    def test_review_requires_actual_result_and_all_checks(self):
        a=self.make()
        with self.assertRaises(ValueError): self.store.review(a['id'],'通过','tester','ok',[])
        self.store.finish(a['id'], {'status':'completed','result':{'status':'completed','validation_passed':True,'validation_code':'GROUNDED'}})
        with self.assertRaises(ValueError): self.store.review(a['id'],'通过','tester','ok',[])
        expected=next(c for c in catalog() if c['id']=='A1')['expected']
        r=self.store.review(a['id'],'通过','tester','已对照原始证据',list(range(len(expected))))
        self.assertFalse(r['business_signoff'])
        self.assertEqual(r['run_id'],a['id'])
    def test_failed_run_cannot_pass(self):
        a=self.make(); self.store.fail(a['id'],'MODEL_FAILED')
        with self.assertRaises(ValueError): self.store.review(a['id'],'通过','tester','ok',[0,1,2])
    def test_model_network_failure_is_failed_and_response_is_preserved(self):
        a=self.make()
        response={'status':'incomplete','session_id':'failed-session','result':{'status':'incomplete','summary':'MODEL_NETWORK_ERROR'},'observations':[]}
        self.store.finish(a['id'],response)
        r=self.store.get(a['id'])
        self.assertEqual(r['state'],'failed')
        self.assertEqual(r['error_code'],'MODEL_NETWORK_ERROR')
        self.assertIn('DeepSeek',r['error'])
        self.assertEqual(r['response'],response)
        with self.assertRaises(ValueError): self.make(case='A2',parent=a['id'],token='next')
    def test_legacy_model_error_cannot_be_accepted_and_keeps_original_record(self):
        import json
        a=self.make()
        response={'status':'incomplete','result':{'status':'incomplete','summary':'MODEL_NETWORK_ERROR'}}
        a.update(state='completed',response=response)
        self.store.update(a)
        checks=list(range(len(next(c for c in catalog() if c['id']=='A1')['expected'])))
        with self.assertRaises(ValueError): self.store.review(a['id'],'通过','tester','all checked',checks)
        self.assertEqual(self.store.list_runs()[0]['state'],'failed')
        with self.store.db() as db:
            stored=json.loads(db.execute('SELECT payload FROM runs WHERE id=?',(a['id'],)).fetchone()[0])
        self.assertEqual(stored['state'],'completed')
        self.assertEqual(stored['response'],response)
    def test_data_pending_is_a_valid_result_not_network_failure(self):
        a=self.make()
        response={'status':'incomplete','result':{'status':'incomplete','summary':'待核：渠道范围缺少确认，已有明确禁止仍保留。','validation_passed':True,'validation_code':'GROUNDED'}}
        self.store.finish(a['id'],response)
        self.assertEqual(self.store.get(a['id'])['state'],'completed')
        checks=list(range(len(next(c for c in catalog() if c['id']=='A1')['expected'])))
        self.store.review(a['id'],'通过','tester','已核对待核边界',checks)
    def test_draft_requires_locator_and_never_closes_case(self):
        with self.assertRaises(ValueError): self.store.draft({'issue_id':'TXN-001'})
        d=self.store.draft({'issue_id':'TXN-001','evidence_location':'test/proof','provided_by':'tester','version':'1','note':'待业务核验'})
        self.assertEqual(d['state'],'draft_pending_review')
        self.assertFalse(d['adopted'])
        self.assertEqual(next(x for x in issues() if x['id']=='TXN-001')['state'],'pending_evidence')
    def test_restart_marks_interrupted_jobs(self):
        a=self.make(); self.store.recover()
        self.assertEqual(self.store.get(a['id'])['state'],'interrupted')

if __name__=='__main__': unittest.main()
