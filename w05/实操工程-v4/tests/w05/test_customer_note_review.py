"""Test-first source-bound note adoption; no contact/financial authorization."""
import copy, hashlib, importlib.util, json, sys, unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
base=load('note_test_fixture',ROOT/'tests/w05/test_customer_contact.py')
rules=load('note_rules_test',ROOT/'customer/w05/contact_rules.py')

class NoteReview(unittest.TestCase):
    def setUp(self):
        self.f=base.Fixture();self.addCleanup(self.f.temp.cleanup);rules._CACHE=None
    def document(self,materials,findings=('service_or_relationship_or_attempt',),account=0):
        a=self.f.accounts[account]
        return {'version':'synthetic-review-v1','kind':'project_note_semantic_review','reference_date':'2026-09-01',
                'records':[{'review_id':'NOTE-test','source_id':a['source_id'],'source_file':a['source_file'],'source_row':a['source_row'],
                'source_sha256':materials['manifest']['sha256'][a['source_file']], 'original_record':copy.deepcopy(a['raw']),
                'quote':a['raw']['tag'],'findings':list(findings),'review_note':'项目组初审，不是客户确认'}]}
    def call(self,materials,doc,accounts=None):
        with patch.object(rules,'load_note_review',return_value=(doc,'b'*64),create=True):
            return rules.contact_constraints('M-test',accounts or self.f.accounts,materials,None)
    def reasons(self,result):return {x['reason'] for x in result['pending_verifications']}
    def test_reviewed_reference_is_traceable_and_not_authorization(self):
        self.f.account('CRM:A','店长认识。');m=self.f.finish();r=self.call(m,self.document(m))
        self.assertEqual(r['channels'],{'telephone':'no_known_restriction','sms':'no_known_restriction'})
        self.assertFalse(r['pending_verifications']);self.assertFalse(r['actual_contact_authorized'])
        self.assertTrue(any(x.get('review_id')=='NOTE-test' and x['state']=='reference_only' for x in r['evidence_details']))
        self.assertEqual(r['note_review_version'],'synthetic-review-v1')
    def test_neutral_note_keeps_existing_phone_prohibition(self):
        self.f.account('CRM:A','勿打电话-本人要求，店长认识。');m=self.f.finish()
        r=self.call(m,self.document(m,('known_ban','service_or_relationship_or_attempt')))
        self.assertEqual(r['channels'],{'telephone':'blocked','sms':'no_known_restriction'})
        self.assertTrue(any(x['scope']=='telephone' for x in r['restriction_evidence']))
        self.assertFalse(r['actual_contact_authorized'])
    def test_each_operational_finding_stays_pending_not_a_blanket_ban(self):
        for finding,text,reason in [('contact_target','号码-请店长核一下','CONTACT_TARGET_REQUIRES_REVIEW'),
             ('contact_condition','下班后再问。','CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW'),
             ('known_ban_with_scope_hint','勿发短信-仅保留到店服务','CONTACT_SCOPE_HINT_REQUIRES_REVIEW')]:
            with self.subTest(finding=finding):
                self.f.rows['crm_member_export.csv']=[];self.f.accounts=[];self.f.account('CRM:A',text)
                m=self.f.finish();r=self.call(m,self.document(m,(finding,)))
                self.assertIn(reason,self.reasons(r));self.assertEqual(r['channels']['telephone'],'unknown')
                self.assertEqual(r['channels']['sms'],'blocked' if finding=='known_ban_with_scope_hint' else 'unknown')
    def test_financial_hint_is_pending_without_inventing_channel_ban_or_order(self):
        self.f.account('CRM:A','卡费-249元收款要和小票再对一下');m=self.f.finish();before=copy.deepcopy(m)
        r=self.call(m,self.document(m,('financial_reconciliation_hint',)))
        self.assertIn('FINANCIAL_NOTE_REQUIRES_RECONCILIATION',self.reasons(r))
        self.assertEqual(set(r['channels'].values()),{'no_known_restriction'});self.assertEqual(r['status'],'unknown')
        self.assertNotIn('orders',r);self.assertEqual(m,before);self.assertFalse(r['actual_contact_authorized'])
    def test_compound_note_keeps_all_followups(self):
        self.f.account('CRM:A','下班后再问，卡费-249元收款要和小票再对一下');m=self.f.finish()
        r=self.call(m,self.document(m,('contact_condition','financial_reconciliation_hint')))
        self.assertTrue({'CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW','FINANCIAL_NOTE_REQUIRES_RECONCILIATION'}<=self.reasons(r))
        self.assertEqual(set(r['channels'].values()),{'unknown'})
    def test_card_reference_is_not_verified_purchase(self):
        self.f.account('CRM:A','卡务-6月办卡，门店留有登记');m=self.f.finish()
        r=self.call(m,self.document(m,('card_reference_not_verified_purchase',)))
        self.assertFalse(r['pending_verifications']);self.assertNotIn('net_spend',r);self.assertFalse(r['actual_contact_authorized'])
    def test_review_does_not_cancel_dnc_or_other_source_unknown(self):
        self.f.account('CRM:A','店长认识。');self.f.dnc('CRM:A','其他');self.f.account('CRM:B','申请注销处理中')
        m=self.f.finish();r=self.call(m,self.document(m))
        self.assertIn('DNC_SCOPE_UNCONFIRMED',self.reasons(r));self.assertEqual(set(r['channels'].values()),{'unknown'})
        self.assertTrue(any(x.get('source_id')=='CRM:B' and x['reason']=='UNREVIEWED_FREE_TEXT' for x in r['pending_verifications']))
    def test_unreviewed_text_same_words_elsewhere_remains_pending(self):
        self.f.account('CRM:A','店长认识。');self.f.account('CRM:B','店长认识。');m=self.f.finish()
        r=self.call(m,self.document(m));pending=[x for x in r['pending_verifications'] if x['reason']=='UNREVIEWED_FREE_TEXT']
        self.assertEqual({x['source_id'] for x in pending},{'CRM:B'})
    def test_wrong_provenance_never_suppresses_pending(self):
        self.f.account('CRM:A','店长认识。');m=self.f.finish()
        for change in [{'source_id':'CRM:B'},{'source_row':2},{'source_row':True},{'source_sha256':'0'*64},{'quote':'其他原文'},{'original_record':{'hy_id':'A','tag':'别再找我'}},{'source_file':'pos_member_export.csv'}]:
            with self.subTest(change=change):
                rules._CACHE=None;d=self.document(m);d['records'][0].update(change)
                self.assertIn('UNREVIEWED_FREE_TEXT',self.reasons(self.call(m,d)))
    def test_wrong_reference_or_kind_never_suppresses_pending(self):
        self.f.account('CRM:A','店长认识。');m=self.f.finish()
        for change in [{'reference_date':'2026-09-02'},{'kind':'business_confirmed'},{'version':''}]:
            with self.subTest(change=change):
                rules._CACHE=None;d=self.document(m);d.update(change)
                self.assertIn('UNREVIEWED_FREE_TEXT',self.reasons(self.call(m,d)))
    def test_missing_malformed_or_conflicting_review_fails_closed(self):
        self.f.account('CRM:A','店长认识。');m=self.f.finish();good=self.document(m)
        bad=copy.deepcopy(good);bad['records'].append(copy.deepcopy(bad['records'][0]));bad['records'][-1]['findings']=['contact_target']
        for doc in [None,{},[],{'kind':'project_note_semantic_review','records':'wrong'},bad]:
            with self.subTest(doc_type=type(doc).__name__):
                rules._CACHE=None;self.assertIn('UNREVIEWED_FREE_TEXT',self.reasons(self.call(m,doc)))
    def test_missing_or_unknown_finding_fails_closed(self):
        self.f.account('CRM:A','店长认识。');m=self.f.finish()
        for findings in [[],['auto_authorized'],['service_or_relationship_or_attempt','auto_authorized'],'service_or_relationship_or_attempt']:
            with self.subTest(findings=findings):
                rules._CACHE=None;d=self.document(m);d['records'][0]['findings']=findings
                self.assertIn('UNREVIEWED_FREE_TEXT',self.reasons(self.call(m,d)))
    def test_unknown_meaning_explicitly_remains_pending(self):
        self.f.account('CRM:A','其他未明情况');m=self.f.finish();r=self.call(m,self.document(m,('unknown',)))
        self.assertIn('NOTE_MEANING_REQUIRES_REVIEW',self.reasons(r));self.assertEqual(set(r['channels'].values()),{'unknown'})
    def test_corrected_material_cannot_reuse_stale_review(self):
        self.f.account('CRM:A','店长认识。');m=self.f.finish();d=self.document(m)
        self.assertFalse(self.call(m,d)['pending_verifications'])
        self.f.accounts[0]['raw']['tag']='以后别再联系';new=self.f.finish()
        r=self.call(new,d);self.assertIn('UNREVIEWED_FREE_TEXT',self.reasons(r));self.assertFalse(r['actual_contact_authorized'])
    def test_review_result_is_defensive_copy(self):
        self.f.account('CRM:A','下班后再问');m=self.f.finish();d=self.document(m,('contact_condition',));before=copy.deepcopy(d)
        r=self.call(m,d);r['pending_verifications'].clear();r['evidence_details'].clear()
        again=self.call(m,d);self.assertIn('CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW',self.reasons(again));self.assertEqual(d,before)

class PublicNoteCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.PublicCases.setUpClass();cls.materials=base.PublicCases.materials;cls.accounts=base.PublicCases.accounts
    def one(self,sid):return base.solution.contact_constraints('M-public-note',[self.accounts[sid]],self.materials,None)
    def test_actual_reference_note_no_longer_generates_unreviewed_gap(self):
        r=self.one('CRM:QH10010644');self.assertFalse(r['pending_verifications']);self.assertFalse(r['actual_contact_authorized'])
    def test_actual_operational_conditions_still_pending(self):
        for sid,reason in [('CRM:QH10117592','CONTACT_TARGET_REQUIRES_REVIEW'),('CRM:QH10041827','CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW'),('CRM:QH10082615','CONTACT_SCOPE_HINT_REQUIRES_REVIEW')]:
            with self.subTest(source=sid):self.assertTrue(any(x['reason']==reason for x in self.one(sid)['pending_verifications']))
        self.assertEqual(self.one('CRM:QH10082615')['channels']['sms'],'blocked')
    def test_actual_financial_note_is_pending_without_channel_ban(self):
        r=self.one('CRM:QH10080506');self.assertTrue(any(x['reason']=='FINANCIAL_NOTE_REQUIRES_RECONCILIATION' for x in r['pending_verifications']))
        self.assertEqual(set(r['channels'].values()),{'no_known_restriction'});self.assertFalse(r['actual_contact_authorized'])
    def test_actual_existing_question_survives_neutral_crm_review(self):
        r=self.one('CRM:QH10029816');self.assertTrue(any(x.get('issue_id')=='WILL-145' for x in r['pending_verifications']))
        self.assertFalse(any(x['reason']=='UNREVIEWED_FREE_TEXT' for x in r['pending_verifications']))

if __name__=='__main__':unittest.main(verbosity=2)
