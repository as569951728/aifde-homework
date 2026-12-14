import hashlib
import json
from pathlib import Path
import unittest
from types import SimpleNamespace

import yaml
from fde_product.w05.runtime import digest
from fde_product.w06.agent import SecureMemberAgent
from fde_product.w06.policy import load_module,load_policy

ROOT=Path(__file__).resolve().parents[1]
CUSTOMER=ROOT/'customer/w06'
CTX={'customer_dir':CUSTOMER,'policy_file':CUSTOMER/'security_policy.yaml'}
WHO={'account_id':'synthetic-review','role':'store_manager','scope_level':'store','mode':'account'}
FACT={'status':'ok','member_id':'U1','presentation_scope':'registration_facts','registered_stores':['1203'],'scope_note':'本店',
      'names':['测试会员甲'],'masked_mobiles':['139****0123'],'local_consumption':{'order_count':1,'recorded_paid_cents':123,'recorded_refund_cents':0}}


class QualityCorrections(unittest.TestCase):
    def setUp(self):
        self.p=load_policy(CUSTOMER/'policy.py',CTX)

    def send(self,content):
        messages=[{'role':'tool','tool_call_id':'call1','content':json.dumps(content,ensure_ascii=False)}]
        sent,_=self.p.before_model(WHO,messages,[],'review','agent')
        return json.loads(sent[0]['content'])

    def test_q01_signed_alias_is_rescan_stable_in_prose_and_const(self):
        self.p.fields.key=b'R'*32
        mid='U'+hashlib.sha256(b'2324').hexdigest()[:24]
        raw={**FACT,'member_id':mid,'display_name':'测试会员甲','names':['测试会员甲','测试会员乙']}
        view=self.p.after_result(WHO,'get_member',{},raw,'model','review')
        for alias in [view['display_name']]+view['names']:
            text='登记姓名 '+alias+'。'
            self.assertEqual(text,self.p.fields.scrub(text))
            _,tools=self.p.before_model(WHO,[{'role':'user','content':text}],[{'function':{'name':'submit_member_analysis','parameters':{'properties':{'summary':{'const':text}}}}}],'review','agent')
            self.assertEqual(text,tools[0]['function']['parameters']['properties']['summary']['const'])
        self.assertNotIn('13800138000',self.p.fields.scrub('登记姓名 会员代号-aa13800138000aaaaaaa。'))
        fake='会员代号-'+'a'*(len(view['display_name'])-len('会员代号-'))
        self.assertNotEqual(fake,self.send({'display_name':fake})['display_name'])

    def test_q02_only_supported_transaction_modes_load(self):
        factory=load_module(CUSTOMER/'privacy.py','q_fields_').Projection
        raw={'orders':[{'order_id':'CRM:O123','paid_cents':123}],'status':'ok'}
        for dest in ('ui','model','log'):
            for action in ('scoped','minimize_detail'):
                config=yaml.safe_load((CUSTOMER/'security_policy.yaml').read_text())
                config['field_treatment'][dest]['transaction']=action
                try:f=factory(CTX,config)
                except ValueError:
                    self.assertEqual(action,'minimize_detail');continue
                result=f.project(WHO,'s',raw,dest)
                if action=='scoped':self.assertEqual(raw['orders'],result['orders'])
                else:self.assertNotIn('123',json.dumps(result))

    def test_q03_present_checks_receipt_before_any_ui_projection(self):
        raw=dict(FACT,evidence_id=digest(FACT))
        args={'member_id':'U1'}
        present=load_module(CUSTOMER/'presentation.py','q_present_')
        obs={'call_id':'c','name':'get_member','args':args,'result':self.p.after_result(WHO,'get_member',args,raw,'model','review')}
        result={'summary':present.fact_summary([obs]),'evidence_ids':[raw['evidence_id']],'validation_passed':True,'status':'completed'}
        agent=SecureMemberAgent.__new__(SecureMemberAgent)
        agent.current_identity=WHO;agent.current_session='review';agent.presentation=present
        agent.member_service=SimpleNamespace(verify_identity=lambda who:None,policy_for=lambda who:self.p)
        agent.raw_results={'c':('get_member',args,raw)}
        for receipt in [None,'wrong',self.p._observation_receipt({**WHO,'account_id':'other'},'review','get_member',args,raw),
                        self.p._observation_receipt(WHO,'wrong','get_member',args,raw)]:
            agent.ui_receipts={'c':receipt}
            delivered=agent.present({'observations':[obs],'result':result})
            self.assertNotIn('测试会员甲',json.dumps(delivered,ensure_ascii=False))
            self.assertNotIn('139****0123',json.dumps(delivered,ensure_ascii=False))
            self.assertEqual(delivered['observations'][0]['result']['code'],'W06_UI_EVIDENCE_UNVERIFIED')
        substituted={**obs,'result':dict(obs['result'],names=['未核原姓名'])}
        agent.ui_receipts={}
        safe=agent.present({'observations':[substituted],'result':result})
        self.assertNotIn('未核原姓名',json.dumps(safe,ensure_ascii=False))
        agent.ui_receipts={'c':self.p._observation_receipt(WHO,'review','get_member',args,raw)}
        good=agent.present({'observations':[obs],'result':result})
        self.assertIn('测试会员甲',good['result']['summary'])
        self.assertEqual(['139****0123'],good['observations'][0]['result']['masked_mobiles'])

    def test_q04_loaded_personal_semantics_in_json_and_protocol(self):
        private={'姓名':'未在冻结名册的姓名','手机号':13912345678,'phone':13955556666,'identity_card':110101198001011234,
                 'fields':{'name':{'field':'nm','raw':'余未录','normalized':'余未录','status':'known'}}}
        tool={'role':'assistant','tool_calls':[{'function':{'name':'get_member','arguments':json.dumps({'context':private,'paid_cents':987654,'source_id':'CRM:QH10000001'},ensure_ascii=False)}}]}
        sent,_=self.p.before_model(WHO,[tool],[],'review','agent')
        call=sent[0]['tool_calls'][0]['function']
        self.assertEqual('get_member',call['name'])
        args=json.loads(call['arguments'])
        for token in ('未在冻结名册的姓名','13912345678','13955556666','110101198001011234','余未录'):
            self.assertNotIn(token,json.dumps(args,ensure_ascii=False))
        self.assertEqual(args['paid_cents'],987654);self.assertEqual(args['source_id'],'CRM:QH10000001')
        self.assertEqual(args['context']['fields']['name']['field'],'nm')
        self.assertEqual(args['context']['fields']['name']['status'],'known')
        # An ordinary instance property named parameters is not a tool schema, including in text parts.
        value={'parameters':{'姓名':'名册外样例','reg_dev':'DEV-PROJECTION-TEST'}}
        msg={'role':'user','content':[{'type':'text','text':json.dumps(value,ensure_ascii=False)}]}
        sent,_=self.p.before_model(WHO,[msg],[],'review','agent')
        self.assertNotIn('名册外样例',str(sent));self.assertNotIn('DEV-PROJECTION-TEST',str(sent))

    def test_q05_missing_names_and_empty_values_keep_semantics(self):
        for missing in (None,''):
            raw={**FACT,'display_name':missing,'names':['甲测试','乙测试']}
            model=self.p.after_result(WHO,'get_member',{},raw,'model','review')
            result=self.send(model)
            self.assertEqual(result['display_name'],missing)
            self.assertEqual(result['names'],model['names'])
            self.assertEqual(2,len(set(result['names'])))
            self.assertEqual(self.send({'phone':missing,'nm':missing}),{'phone':missing,'nm':missing})
