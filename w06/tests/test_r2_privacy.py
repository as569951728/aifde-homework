import copy
import json
import unittest
from pathlib import Path

from fde_product.w06.policy import load_policy, load_module

ROOT = Path(__file__).resolve().parents[1]
CUSTOMER = ROOT / 'customer/w06'
HQ = {'account_id':'hq', 'role':'hq_member_ops','scope_level':'company','mode':'account'}
EXEC = {'account_id':'ceo','role':'executive','scope_level':'company','mode':'account'}


def policy():
    return load_policy(CUSTOMER/'policy.py', {'customer_dir':CUSTOMER, 'policy_file':CUSTOMER/'security_policy.yaml'})


class Privacy(unittest.TestCase):
    def setUp(self):
        self.p = policy()
        self.raw = {'member_id':'Uabc','evidence_id':'abc123','attributes':{'display_name':'张小花','names':['张小花'],
                    'masked_mobiles':['138****1234'],'conflicts':{'name':['张小花','张花']}},
                    'source_id':'CRM:QH10000001','quote':'张小花 勿打电话-本人要求 138****1234',
                    'raw':{'birth':'1977-05-03','reg_dev':'dev-frozen','tag':'母婴-0到3岁','nm':'张小花'},
                    'status':'ok','undocumented_secret':'unclassified-test-secret'}
    def view(self,dest='model',who=HQ,session='one',raw=None):
        return self.p.after_result(who,'get_member',{},self.raw if raw is None else raw,dest,session)
    def test_fields_and_scope(self):
        baseline=copy.deepcopy(self.raw)
        a=self.view()
        content=json.dumps(a,ensure_ascii=False)
        for s in ('张小花','张花','138****1234','1977-05-03','dev-frozen','母婴','unclassified-test-secret'):
            self.assertNotIn(s,content)
        for s in ('Uabc','abc123','CRM:QH10000001','勿打电话-本人要求'):
            self.assertIn(s,content)
        code=a['attributes']['display_name']
        self.assertEqual(code,self.view()['attributes']['display_name'])
        self.assertEqual(code,self.view('log')['attributes']['display_name'])
        self.assertNotEqual(code,self.view(session='two')['attributes']['display_name'])
        self.assertNotEqual(code,self.view(who={**HQ,'account_id':'other'})['attributes']['display_name'])
        self.assertNotEqual(code,self.view(raw={**self.raw,'member_id':'Usecond'})['attributes']['display_name'])
        self.assertEqual(len(set(a['attributes']['conflicts']['name'])),2)
        self.assertEqual(self.view('ui')['attributes']['display_name'],'张小花')
        self.assertEqual(self.raw,baseline)
    def test_nested_request(self):
        self.view()
        msg=[{'role':'user','content':[{'type':'text','text':'请查张小花，手机号13812341234'}]},
             {'role':'assistant','tool_calls':[{'function':{'name':'get_member','arguments':json.dumps({'question':'张小花','source_id':'CRM:QH10000001'},ensure_ascii=False)}}]}]
        tools=[{'type':'function','function':{'name':'get_member','description':'张小花','parameters':{'properties':{'nm':{'examples':['张小花'],'const':'138****1234'}}}}}]
        sent,schemas=self.p.before_model(HQ,msg,tools,'one','agent')
        out=json.dumps([sent,schemas],ensure_ascii=False)
        for x in ('张小花','13812341234','138****1234'):self.assertNotIn(x,out)
        self.assertIn('CRM:QH10000001',out)
        self.assertIn('nm',schemas[0]['function']['parameters']['properties'])
        self.assertEqual(json.loads(sent[1]['tool_calls'][0]['function']['arguments'])['source_id'],'CRM:QH10000001')
    def test_bounds(self):
        support=load_module(CUSTOMER/'support.py','test_support_')
        for row,expected in [((0,0),support.SMALL),((4,4),support.SMALL),((0,4),support.SMALL),
                             ((5,5),None),((5,None),None),((4,None),support.UNKNOWN),((5,4),support.UNKNOWN)]:
            self.assertEqual(support.decision(*row),expected)


class MetricProjection(unittest.TestCase):
    def setUp(self):
        self.mod=load_module(CUSTOMER/'support.py','support_tests_')
        self.p=policy()
        class Evidence:
            def bounds(self,intent,result):
                return {'net_sales_cents':{('甲',):(5,None),('乙',):(0,0)},
                        'buyer_count':{('甲',):(4,None),('乙',):(0,0)},
                        'refund_cents':{('甲',):(4,4),('乙',):(0,0)}}
        self.p.support=Evidence()
        self.metrics=['net_sales_cents','buyer_count','refund_cents','avg_buyer_value','purchase_frequency']
        self.raw={'status':'ok','intent':{'start':'2025-07-01','end':'2025-08-01','group_by':['store'],'filters':[],
                                         'metrics':self.metrics},'columns':['store']+self.metrics,
                  'rows':[['甲',111111,222222,333333,444444,555555],['乙',0,0,0,None,None]],
                  'units':dict(zip(self.metrics,['分','个','分','分','次'])),'sql':'select 333333','answer':'555555',
                  'opaque_note':333333,'coverage_notes':{'source':'CRM/POS','identity_unresolved_sources':333333,
                                                        'time_range':{'start':'2024-09-01','end_exclusive':'2026-09-01'}}}

    def test_per_population_and_all_destinations(self):
        for dest in ('ui','model','log'):
            r=self.p.after_result(EXEC,'query_metrics',{},self.raw,dest,'s')
            self.assertEqual('partial',r['status'])
            self.assertEqual(self.raw['columns'],r['columns'])
            self.assertEqual(['甲',111111,self.mod.UNKNOWN,self.mod.SMALL,self.mod.UNKNOWN,self.mod.UNKNOWN],r['rows'][0])
            self.assertEqual(['乙']+[self.mod.SMALL]*4+[self.mod.UNKNOWN],r['rows'][1])
            self.assertIn('time_range',r['coverage_notes'])
            for marker in ('222222','333333','444444','555555'):
                self.assertNotIn(marker,json.dumps(r,ensure_ascii=False))
        hq=self.p.after_result(HQ,'query_metrics',{},self.raw,'model','s')
        self.assertEqual(self.raw['rows'],hq['rows'])
        self.assertEqual('ok',hq['status'])

    def test_direct_explanation_and_partial(self):
        r={**self.raw,'status':'partial','precise_person_total_acceptance':'pending','entity_semantics':'verified_person_with_unresolved_source_buckets'}
        messages=[{'role':'system','content':'解释'},{'role':'user','content':json.dumps({'result':r,'question':'解释'})}]
        out,_=self.p.before_model(EXEC,messages,[],'s','metrics')
        result=json.loads(out[1]['content'])['result']
        self.assertEqual('partial',result['status'])
        self.assertIn('财务实体',result['reason'])
        self.assertNotIn('333333',json.dumps(result))

    def test_full_rows_before_limit_and_error(self):
        from fde_product.metrics.agent import answer_view
        raw={**self.raw,'rows':[['甲',111111,222222,333333,444444,555555] for _ in range(501)]}
        entire=self.p.metric_result(EXEC,raw)
        self.assertEqual(len(entire['rows']),501)
        self.assertEqual(entire['rows'][-1][3],self.mod.SMALL)
        cap=answer_view(entire)
        self.assertEqual(len(cap['rows']),500)
        self.assertEqual(self.p.metric_result(EXEC,cap)['rows_total'],501)
        error=self.p.metric_result(EXEC,{'status':'error','code':'NATIVE_QUERY_FAILED','reason':'select 333333','rows':[[333333]]})
        self.assertEqual('error',error['status'])
        self.assertNotIn('333333',str(error))

    def test_company_rollup_and_single_store(self):
        for group in ([],['metric_time__month'],['store__region']):
            i={**self.raw['intent'],'group_by':group}
            self.assertIs(self.p.metric_result(EXEC,{**self.raw,'intent':i})['rows'],self.raw['rows'])
        i={**self.raw['intent'],'group_by':[],'filters':[{'field':'store','op':'eq','value':'1257'}]}
        r=self.p.metric_result(EXEC,{**self.raw,'intent':i,'columns':self.metrics,'rows':[self.raw['rows'][0][1:]]})
        self.assertEqual([self.mod.UNKNOWN]*5,r['rows'][0])


class TransportChecks(unittest.TestCase):
    def test_unknown_alias_and_mismatch(self):
        p=policy()
        class Formatter:
            def fact_summary(self,observations):return observations[0]['result']['display_name']
        raw={'status':'ok','member_id':'U1','evidence_id':'E1','display_name':'张小花'}
        args={'member_id':'U1'}
        a={'name':'get_member','args':args,'result':p.after_result(HQ,'get_member',args,raw,'model','s')}
        b={**a,'result':p.after_result(HQ,'get_member',args,raw,'ui','s')}
        alias=a['result']['display_name']
        final={'validation_passed':True,'summary':alias,'evidence_ids':['E1']}
        receipt=p._observation_receipt(HQ,'s','get_member',args,raw)
        pairs=[(a,b,raw,receipt)]
        self.assertEqual(p.restore_observed(HQ,final,'s',Formatter(),pairs)['summary'],'张小花')
        for bad in ({**final,'summary':'追加'+alias+'后缀'},{**final,'evidence_ids':['E2']},{**final,'validation_passed':False}):
            self.assertEqual(p.restore_observed(HQ,bad,'s',Formatter(),pairs)['summary'],bad['summary'])
        for who,session,changed in [({**HQ,'account_id':'other'},'s',pairs),(HQ,'elsewhere',pairs),
                                    (HQ,'s',[(a,{**b,'result':{**b['result'],'display_name':'伪造姓名'}},raw,receipt)]),
                                    (HQ,'s',[(a,b,{**raw,'member_id':'U2'},receipt)])]:
            self.assertEqual(alias,p.restore_observed(who,final,session,Formatter(),changed)['summary'])
        self.assertEqual(p.restore_for_ui(HQ,final,'elsewhere')['summary'],alias)

    def test_failure_and_structural_examples(self):
        from fde_product.models import ModelError
        from unittest.mock import patch
        p=policy()
        with self.assertRaises(ModelError):
            p.before_model(HQ,[{'role':'user','content':[{'type':'image_url','image_url':{'url':'data:...'}}]}],[],'s','agent')
        with patch.object(p.fields,'scrub',side_effect=RuntimeError()):
            self.assertEqual(p.after_result(HQ,'get_member',{},dict(status='ok'),'model','s')['code'],'W06_PROJECTION_ERROR')
            with self.assertRaises(ModelError):p.before_model(HQ,[{'role':'user','content':'test'}],[],'s','agent')
        p.fields.add_name('张小花')
        schemas=[{'type':'function','function':{'name':'x','parameters':{'type':'object','properties':{'birth':{'examples':['1975-11-10']},'name':{'default':'张小花'}}}}}]
        _,sent=p.before_model(HQ,[],schemas,'s','agent')
        self.assertIn('birth',sent[0]['function']['parameters']['properties'])
        self.assertNotIn('1975-11-10',str(sent))
        self.assertNotIn('张小花',str(sent))

    def test_log_copies(self):
        p=policy()
        raw={'result':{'summary':'详细交易'},'observations':[{'name':'member_relations','result':{'member_id':'U1','orders':[{'paid_cents':500123}]}}]}
        self.assertNotIn('500123',str(p.before_log(HQ,'run_record',raw,'s')))
        self.assertNotIn('详细交易',str(p.before_log(HQ,'run_record',raw,'s')))
        self.assertNotIn('500123',str(p.before_log(HQ,'metric_trace',{'status':'ok','rows':[[500123]]},'s')))


class BoundIdentityContract(unittest.TestCase):
    def test_explicit_identity_required_before_views_and_model(self):
        from fde_product.models import ModelError
        from fde_product.w06.identity import IdentityError
        from fde_product.w06.runtime import SecureMemberService
        service=SecureMemberService.__new__(SecureMemberService)
        service.policy=policy()
        self.assertEqual(service.view(None,'get_member',{},dict(display_name='匿名测试'),'ui')['code'],'IDENTITY_REQUIRED')
        with self.assertRaises(IdentityError):service.identity(None)
        with self.assertRaises(ModelError):
            service.policy.before_model({**HQ,'mode':'regression_default'},[],[],'session','agent')
        self.assertIsNone(service.policy.before_query(HQ,'get_member',{}))
