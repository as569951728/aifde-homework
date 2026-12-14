from pathlib import Path
import unittest
from fde_product.w06.policy import load_policy

ROOT = Path(__file__).resolve().parents[1]
CUSTOMER = ROOT / 'customer/w06'

class ScopeTest(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(CUSTOMER/'policy.py', {'customer_dir':CUSTOMER,'policy_file':CUSTOMER/'security_policy.yaml'})

    def test_executive(self):
        who={'role':'executive','scope_level':'company'}
        self.assertEqual(self.policy.before_query(who,'get_member',{})['code'],'TOOL_DENIED')
        self.assertIsNone(self.policy.before_query(who,'query_metrics',{}))

    def test_unknown(self):
        self.assertEqual(self.policy.before_query({'role':'unknown'},'get_member',{})['code'],'TOOL_DENIED')

class ApprovedProjectionTest(unittest.TestCase):
    def test_full_partitions(self):
        from fde_product.w06.policy import load_module
        service = load_module(CUSTOMER/'service.py','test_r1_').CustomerScopedService
        def row(mid,stores,disposition,reasons):
            return {'member_id':mid,'registered_stores':stores,'disposition':disposition,'reasons':reasons,
                    'identity_status':'verified','condition_confirmed':True,'policy':{'channels':{'sms':'unknown' if mid=='e' else 'no_known_restriction','telephone':'blocked'}}}
        records = {'candidate':[row('a',['X','A'],'candidate',[]),row('b',['A'],'candidate',[]),row('c',['X'],'candidate',[])],
                   'not_recommended':[row('d',['A'],'not_recommended',['explicit_selected_channel_restriction'])],
                   'pending':[row('e',['A'],'pending',['contact_scope_unknown']),row('f',[],'pending',[])]}
        complete={'query':{'channel':'sms'},'snapshot_version':'batch-1','review_records':records,'query_impact':{'member_impacts':[{'member_id':'c','issue_ids':['outside']},{'member_id':'e','issue_ids':['i']}]}}
        output=service._scope_review(complete,{'A'},PageSpec(1,1),'sms')
        self.assertEqual(output['member_ids'],['b'])
        self.assertEqual(output['review_totals'],{'candidate':2,'not_recommended':1,'pending':1,'reviewed_financial_objects':4,'registration_unknown_separate':0})
        self.assertEqual(output['unknown_members'],['e'])
        self.assertEqual(output['blocked_members'],['d'])
        self.assertEqual(output['query_impact']['member_impacts'],[{'member_id':'e','issue_ids':['i']}])
        self.assertEqual(output['channels']['sms']['eligible'],3)
        self.assertEqual(output['channels']['sms']['unknown'],1)
        self.assertEqual(service._scope_review(complete,{'Z'},PageSpec(0,1),'sms')['page']['total'],0)

from collections import namedtuple
PageSpec=namedtuple('PageSpec','offset limit')

import copy
import json
import tempfile
import shutil
from unittest.mock import Mock, patch
import duckdb
from fde_product.w06.identity import Directory, IdentityError
from fde_product.w06.runtime import SecureMemberService
from fde_product.w06.policy import load_module

class R1LocalServiceTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project=Path(temporary.name)
        with duckdb.connect(str(self.project/'data.duckdb')) as db:
            db.execute('create table raw_stores(store_id varchar,region varchar,store_name varchar)')
            db.executemany('insert into raw_stores values (?,?,?)',[(str(i),'华东',str(i)) for i in range(61)]+[('1203','华东','本店'),('9895','华北','北'),('1004','华北','津')])
            db.execute('create table raw_orders(order_id varchar, member_id varchar,store_id varchar, ordered_at date,status varchar,paid_cents int,refund_cents int)')
            db.executemany('insert into raw_orders values (?,?,?,current_date,?,?,?)',[
                ('a','multi','1203','paid',200,50),('b','multi','9895','paid',500,0),('c','multi','1203','cancelled',0,0),('z','empty','9895','paid',100,0)])
        self.directory=Directory(CUSTOMER/'accounts.json',self.project)
        self.who=self.directory.resolve('store-1203-01')
        cls=load_module(CUSTOMER/'service.py','r1_').CustomerScopedService
        self.service=cls.__new__(cls)
        self.service.project=self.project
        self.service.dataset={'reference_date':'2026-01-01'}
        def source(store,name,mobile):
            return {'registered_store':store,'fields':{'name':{'normalized':name},'masked_mobile':{'normalized':mobile}}}
        self.service.members={'multi':{'registered_stores':['9895','1203'],'sources':[source('9895','范围外','13911111111'),source('1203','本店姓名','13812340000'),source('1203',None,None)]},
                              'empty':{'registered_stores':['1203'],'sources':[]},'unknown':{'registered_stores':[]},'other':{'registered_stores':['9895']}}
        self.service.source_orders={i:{'source_file':'file','source_row':i,'source_id':'private'} for i in ('a','b','c')}
        self.service.company=Mock()
        self.runtime=SecureMemberService.__new__(SecureMemberService)
        self.runtime.directory=self.directory
        self.runtime.policy=load_policy(CUSTOMER/'policy.py',{'customer_dir':CUSTOMER,'policy_file':CUSTOMER/'security_policy.yaml'})
        self.runtime.security_binding=None

    def test_directory_and_identity(self):
        for key,value in [('accounts_version','new'),('role','hq_member_ops'),('store_ids',None),('mode','regression_default')]:
            forged={**self.who,key:value}
            self.assertEqual(self.runtime.call('get_member',{},forged)['code'],'IDENTITY_MISMATCH')
        with patch.dict('os.environ',{'FDE_W06_REGRESSION_DEFAULT_IDENTITY':'1'}):
            with self.assertRaises(IdentityError): self.runtime.identity(None)
        region=self.directory.resolve('region-east-01')
        self.assertGreater(len(region['store_ids']),50)
        region['store_ids'].append('elsewhere')
        self.assertEqual(self.runtime.verify_identity(region)['code'],'IDENTITY_MISMATCH')

    def test_registered_scope_and_pending(self):
        results=[self.service.scoped_detail({'member_id':m},self.who) for m in ['unknown','other','absent']]
        self.assertEqual(results,[results[0]]*3)
        self.assertEqual(results[0]['code'],'SCOPE_DENIED')
        for method,args,code in [('scoped_cohort',{'store_ids':['1203','9895']},'SCOPE_DENIED'),
                                 ('scoped_cohort',{},'POLICY_REVIEW_REQUIRED'),
                                 ('scoped_detail',{'member_id':'multi','snapshot_token':'old'},'POLICY_REVIEW_REQUIRED')]:
            self.assertEqual(getattr(self.service,method)(args,self.who)['code'],code)
        self.assertEqual(self.service.company.mock_calls,[])

    def test_local_facts_and_hq_isolation(self):
        hq=self.directory.resolve('hq-ops-01')
        original=copy.deepcopy(self.service.members)
        self.service.company.detail.return_value={'facts':'full','registered_stores':['9895','1203']}
        a={'member_id':'multi'}
        self.assertEqual(self.service.scoped_detail(a,hq),self.service.company.detail.return_value)
        d=self.service.scoped_detail({**a,'channel':'sms'},self.who)
        self.assertEqual(d['names'],['本店姓名'])
        self.assertEqual(d['masked_mobiles'],['138****0000'])
        self.assertEqual(d['registered_stores'],['1203'])
        self.assertEqual(d['local_consumption'],{'order_count':2,'recorded_paid_cents':200,'recorded_refund_cents':50})
        self.assertEqual(self.service.scoped_detail(a,hq),self.service.company.detail.return_value)
        self.assertEqual(self.service.members,original)
        self.assertNotIn('names',self.service.scoped_detail(a,self.directory.resolve('region-east-01')))

    def test_relation_paging(self):
        o=self.service.scoped_relations({'member_id':'multi','page':{'offset':1,'limit':1}},self.who)
        self.assertEqual(o['page']['total'],2)
        self.assertEqual([r['order_id'] for r in o['orders']],['c'])
        self.assertEqual(o['orders'][0]['provenance'],{'source_file':'file','source_row':'c'})
        self.assertNotIn('cards',o)
        self.assertNotIn('accounts',o)
        empty=self.service.scoped_relations({'member_id':'empty'},self.who)
        self.assertEqual(empty['page']['total'],0)
        self.assertIn('待核定',empty['card_scope'])
        self.assertEqual(self.service.scoped_relations({'member_id':'multi'},self.directory.resolve('region-east-01'))['status'],'partial')

    def test_metric_guard_and_config(self):
        for role in (self.who,self.directory.resolve('exec-01')):
            self.assertIsNone(self.runtime.policy.before_query(role,'query_metrics',{'group_by':['store']}))
            for intent in [{'group_by':['member']},{'filters':[{'field':'member','op':'eq','value':'secret'}]}]:
                self.assertEqual(self.runtime.policy.before_query(role,'query_metrics',intent)['code'],'TOOL_DENIED')
        for f in ['security_policy.yaml','policy.csv','model.conf']:
            shutil.copyfile(CUSTOMER/f,self.project/f)
        with (self.project/'policy.csv').open('a') as f:f.write('p, *, tool:*, call\n')
        with self.assertRaisesRegex(ValueError,'CASBIN_CONFIG_MISMATCH'):
            load_policy(CUSTOMER/'policy.py',{'customer_dir':self.project,'policy_file':self.project/'security_policy.yaml'})

    def test_local_presentation_and_validation(self):
        from fde_product.w05.integration import final_contract,validate_final
        presentation=load_module(CUSTOMER/'presentation.py','test_present_')
        result=self.service.scoped_detail({'member_id':'multi'},self.who)
        o=[{'name':'get_member','args':{},'result':{**result,'evidence_id':'fact'}}]
        summary=final_contract(o,presentation=presentation)['properties']['summary']['const']
        self.assertIn('本店姓名',summary)
        answer={'status':'completed','evidence_ids':['fact'],'recommendations':[],'summary':summary}
        self.assertTrue(validate_final(answer,o,presentation=presentation)[0])
        o[0]['result']={'status':'error','code':'POLICY_REVIEW_REQUIRED','reason':'待审未执行','evidence_id':'fact'}
        answer['summary']=final_contract(o,presentation=presentation)['properties']['summary']['const']
        self.assertFalse(validate_final(answer,o,presentation=presentation)[0])

    def test_metric_worker_receives_only_approved_intent(self):
        from fde_product.metrics.agent import MetricsAgent
        from fde_product.w06.agent import SecureMemberAgent
        metrics=MetricsAgent.__new__(MetricsAgent)
        metrics.project=self.project
        metrics.out=self.project
        metrics.scope={}
        metrics.data={}
        metrics.model=object()
        metrics.active_catalog=[]
        metrics.answer_prompt=self.project/'answer.txt'
        metrics.answer_prompt.write_text('test')
        (self.project/'dimensions.json').write_text('{"dimensions":{}}')
        agent=SecureMemberAgent.__new__(SecureMemberAgent)
        agent.current_identity=self.directory.resolve('exec-01')
        agent.member_service=self.runtime
        metrics.intent_guard=agent.metric_intent_guard
        intent={'status':'query','metrics':['paid_order_count'],'group_by':['member'],'filters':[],'start':'2026-01-01','end':'2026-02-01'}
        with patch('fde_product.metrics.agent.call_json',return_value=intent),patch('fde_product.metrics.engine.query_worker') as worker:
            result=metrics.ask('订单指标')
            self.assertEqual(result['code'],'TOOL_DENIED')
            worker.assert_not_called()
        intent['group_by']=['store']
        with patch('fde_product.metrics.agent.call_json',side_effect=[intent,{'answer':'汇总'}]),patch('fde_product.metrics.engine.query_worker',return_value={'status':'ok','rows':[[3]]}) as worker:
            self.assertEqual(metrics.ask('订单指标')['answer'],'汇总')
            worker.assert_called_once()

    def test_classified_knowledge_only(self):
        from fde_product.w06.service import ScopedService
        module=load_module(CUSTOMER/'service.py','test_classification_')
        hit={'source':{'id':'contact','source_sha256':module.GENERIC_DOCS['contact']}}
        with patch.object(ScopedService,'scoped_knowledge',return_value={'status':'ok','hits':[hit]}):
            self.assertEqual(self.service.scoped_knowledge({},self.who)['status'],'ok')
            hit['source']['source_sha256']='different'
            self.assertEqual(self.service.scoped_knowledge({},self.who)['code'],'TOOL_DENIED')

    def test_every_selected_authorization_file_must_be_bound(self):
        import hashlib
        from fde_product.w06.runtime import read_security_binding
        root=self.project/'customer'
        root.mkdir()
        names={'accounts':'accounts.json','policy_module':'policy.py','service_module':'service.py','policy_file':'security_policy.yaml','fields_file':'fields.linkml.yaml'}
        files={}
        for name in [*names.values(),'policy.csv','model.conf']:
            f=root/name
            f.write_text(name)
            files['customer/'+name]=hashlib.sha256(f.read_bytes()).hexdigest()
        selectors={k:'customer/'+v for k,v in names.items()}
        binding={'version':'w06-security-binding-1','customer_dir':'customer','files':files,**selectors}
        path=self.project/'security-binding.json'
        other=self.project/'unbound'
        for selector, name in names.items():
            other.write_bytes((root/name).read_bytes())
            path.write_text(json.dumps({**binding,selector:'unbound'}))
            with self.assertRaisesRegex(ValueError,'UNBOUND'):
                read_security_binding(self.project)
        path.write_text(json.dumps({k:v for k,v in binding.items() if k!='customer_dir'}))
        with self.assertRaisesRegex(ValueError,'UNBOUND'):
            read_security_binding(self.project)

    def test_relation_can_never_claim_full_coverage(self):
        from fde_product.w05.integration import validate_final
        presentation=load_module(CUSTOMER/'presentation.py','partial_review_')
        r=self.service.scoped_relations({'member_id':'empty'},self.who)
        o=[{'name':'member_relations','args':{},'result':{**r,'evidence_id':'relation'}}]
        answer={'summary':presentation.fact_summary(o),'status':'completed','recommendations':[],'evidence_ids':['relation']}
        self.assertFalse(validate_final(answer,o,presentation=presentation)[0])
        self.assertEqual(r['page']['total'],0)
        self.assertEqual(r['orders'],[])

    def test_approved_projection_evidence_and_contract(self):
        from fde_product.w05.integration import final_contract,validate_final
        presentation=load_module(CUSTOMER/'presentation.py','project_review_')
        def row(mid,kind,reasons):
            return {'member_id':mid,'registered_stores':['1203','private-store'],'disposition':kind,'reasons':reasons,'identity_status':'verified',
                    'condition_confirmed':kind!='pending','metric_condition_observed_match':True,'metric_values':{'paid_order_count':7},
                    'window':{'start':'2026-01-01','end_exclusive':'2026-02-01'},'issue_ids':[],
                    'policy':{'channels':{'sms':'blocked' if kind=='not_recommended' else 'unknown' if kind=='pending' else 'no_known_restriction','telephone':'unknown'}},
                    'source_ids':['private-source']}
        records={kind:[row(mid,kind,reasons)] for kind,mid,reasons in [('candidate','alpha',[]),('pending','beta',['contact_scope_unknown']),('not_recommended','gamma',['explicit_selected_channel_restriction'])]}
        src={'review_records':records,'query':{'channel':'sms'},'snapshot_version':'bound-batch','query_impact':{'member_impacts':[],'coverage_verified_for_request':True}}
        result=self.service._scope_review(src,{'1203'},PageSpec(0,5),'sms')
        self.assertEqual(result['review_records']['not_recommended'][0]['reasons'],['explicit_selected_channel_restriction'])
        self.assertTrue(result['review_records']['candidate'][0]['condition_confirmed'])
        self.assertEqual(result['review_records']['candidate'][0]['metric_values'],{'paid_order_count':7})
        self.assertNotIn('private',json.dumps(result))
        other=self.service._scope_review(src,{'other'},PageSpec(0,5),'sms')
        self.assertNotEqual(other['page']['snapshot_token'],result['page']['snapshot_token'])
        o=[{'name':'member_cohort','args':src['query'],'result':{**result,'evidence_id':'cohort'}}]
        summary=final_contract(o,presentation=presentation)['properties']['summary']['const']
        self.assertIn('显式',summary)
        self.assertIn('gamma',summary)
        self.assertIn('beta',summary)
        self.assertIn('7',summary)
        answer={'status':'incomplete','summary':summary,'evidence_ids':['cohort'],'recommendations':[],
                'member_ids':['alpha'],'blocked_member_ids':['gamma'],'unknown_member_ids':['beta'],'unresolved_source_ids':[],
                'task_scope':{'recommendations_requested':False,'statement':'核查集合'},'non_recommendations':[]}
        self.assertTrue(validate_final(answer,o,presentation=presentation)[0])

    def test_customer_import_waits_for_member_dependencies(self):
        from hashlib import sha256
        root=self.project/'customer'
        root.mkdir()
        files={}
        selectors={}
        for key,name in {'accounts':'accounts.json','policy_module':'policy.py','service_module':'service.py','policy_file':'security_policy.yaml','fields_file':'fields.linkml.yaml','model':'model.conf','csv':'policy.csv'}.items():
            target=root/name
            target.write_text('' if key!='service_module' else "from pathlib import Path\nPath(__file__).with_name('import-marker').touch()\ndef create_service(context): return None\n")
            rel='customer/'+name
            files[rel]=sha256(target.read_bytes()).hexdigest()
            if key not in {'csv','model'}:selectors[key]=rel
        (self.project/'security-binding.json').write_text(json.dumps({'version':'w06-security-binding-1','customer_dir':'customer','files':files,**selectors}))
        (self.project/'baseline.py').write_text('')
        (self.project/'dependency.py').write_text('modified')
        path=self.project/'member-binding.json'
        path.write_text(json.dumps({'version':'w05-member-binding-1','project':'.','module':'baseline.py','module_sha256':sha256(b'').hexdigest(),
                        'module_dependencies':{'dependency.py':sha256(b'original').hexdigest()},'configuration':{'objects':'.'}}))
        with self.assertRaisesRegex(ValueError,'MEMBER_DEPENDENCY_VERSION_CHANGED'):
            SecureMemberService(path)
        self.assertFalse((root/'import-marker').exists())
