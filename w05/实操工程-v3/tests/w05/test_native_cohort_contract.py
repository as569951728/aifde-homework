"""Independent synthetic cents/registration/comparison cases through native SQL.

No mock aggregate and no patched Service.cohort. This verifies the query chain,
not identity generation or business acceptance. All data stay in TemporaryDirectory.
"""
from pathlib import Path
import csv,hashlib,json,sys,tempfile,unittest
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'platform'),str(ROOT/'customer/w05'),str(ROOT/'tests/w05')]
from fde_product.metrics.engine import build_project,TABLES
from fde_product.w05.service import Service
from test_service_integration import fixture
from query_impact import QueryImpactIndex

BASE={'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'dormant_days':60,'channel':'sms','page':{'offset':0,'limit':100}}

class NativeCohortContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        root=Path(cls.tmp.name);data=root/'data';data.mkdir();cls.project=root/'project'
        members=[{'member_id':m,'registered_at':'2023-01-01' if m!='F' else '', 'home_store_id':'S1' if m!='F' else '', 'tier':'VIP'} for m in 'ABCDEF']
        stores=[{'store_id':m,'region':'合成区','store_name':m} for m in ['S1','S2']]
        orders=[]
        def order(oid,m,amount,day='2026-07-03',refund=0,status='paid',store='S1',channel='门店'):
            orders.append(dict(order_id=oid,member_id=m,store_id=store,ordered_at=day,status=status,gross_cents=amount,paid_cents=amount,refund_cents=refund,quantity=1,channel=channel))
        for m in 'ABCDEF':order('baseline-'+m,m,600000,'2025-06-15')
        order('CRM:A','A',299999);order('CRM:B','B',150000);order('POS:B','B',150000,store='S2',channel='小程序')
        for m,v in [('C',300001),('D',400000),('E',500000),('F',600000)]:order('CRM:'+m,m,v)
        order('refund-B','B',90000,'2026-08-31',refund=90000)
        order('cancel-C','C',90000,'2026-08-31',status='cancelled')
        cls.orders=orders
        rows={'members':members,'stores':stores,'orders':orders,'cards':[]}
        for table,records in rows.items():
            with (data/(table+'.csv')).open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(TABLES[table]));w.writeheader();w.writerows(records)
        semantics=json.loads((ROOT/'work/library/entity_semantics.json').read_text())
        manifest={'id':'independent-native-boundaries','coverage':['2024-09-01','2026-09-01'],'reference_date':'2026-09-01','grain_version':semantics['grain_version'],'counts':{k:len(v) for k,v in rows.items()},'sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in data.glob('*.csv')}}
        (data/'manifest.json').write_text(json.dumps(manifest));build_project(ROOT/'work/library',data,cls.project)
        cls.dataset=json.loads((cls.project/'dataset.json').read_text())

    def service(self,gap=False):
        s=fixture(gaps=False);s.project=self.project;s.dataset=self.dataset
        # Restore production methods shadowed by the legacy light fixture.
        for name in ['run_aggregate','last_dates','registered_dates','existing_stores','metric_kinds']:delattr(s,name)
        s.members['D']['registered_stores']=['S1','S2']
        quarantine=[]
        if gap:quarantine=[{'issue_id':'SYN-GAP-A','order_id':'gap-A','source_id':'CRM:A','member_id':'A','source_file':'orders.csv','source_row':99,'ordered_at':'2026-07-01','status':'paid','paid_cents':100,'refund_cents':200,'reason':'REFUND_EXCEEDS_PAID','processing':'quarantined'}]
        s.impact=QueryImpactIndex({'reference_date':'2026-09-01','coverage':self.dataset['coverage'],'coverage_verified':True,'version':'independent-native-boundaries','members':s.members,'mapping':[{'source_id':'CRM:'+m,'member_id':m} for m in 'ABCDEF'],'orders':[{**o,'source_id':'CRM:'+o['member_id']} for o in self.orders],'quarantine':quarantine})
        return s

    def test_exact_cent_threshold_and_cross_store_channel_sum(self):
        r=self.service().cohort(dict(BASE))
        self.assertEqual(r['member_ids'],['B','C','D','E','F'])
        values={x['member_id']:x['metric_values']['net_sales_cents'] for x in r['review_records']['candidate']}
        self.assertEqual(values,{'B':300000,'C':300001,'D':400000,'E':500000,'F':600000})
        self.assertEqual(r['unknown_members'],[])

    def test_three_filters_include_exact_bounds_and_native_order_count(self):
        q={**BASE,'metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000},{'metric':'net_sales_cents','op':'lte','value':300001},{'metric':'valid_order_count','op':'eq','value':2}]}
        r=self.service().cohort(q);self.assertEqual(r['member_ids'],['B'])
        self.assertEqual(r['review_records']['candidate'][0]['metric_values'],{'net_sales_cents':300000,'valid_order_count':2})

    def test_registration_scope_does_not_cut_purchase_store_amount(self):
        s=self.service();one=s.cohort({**BASE,'store_ids':['S1']});both=s.cohort({**BASE,'store_ids':['S1','S2']})
        for r in [one,both]:
            self.assertEqual(r['member_ids'],['B','C','D','E'])
            self.assertEqual(r['registration_unknown_members'],['F'])
            self.assertNotIn('F',r['unknown_members'])
            self.assertEqual(len(r['member_ids']),len(set(r['member_ids'])))
            self.assertEqual(next(x for x in r['review_records']['candidate'] if x['member_id']=='B')['metric_values']['net_sales_cents'],300000)

    def test_native_comparison_half_boundary_and_quarantined_member(self):
        q={**BASE,'metric_filters':[],'comparison':{'metric':'net_sales_cents','baseline_start':'2024-09-01','baseline_end':'2025-09-01','direction':'decrease','min_ratio':0.5}}
        clean=self.service().cohort(q);guarded=self.service(gap=True).cohort(q)
        self.assertEqual(clean['member_ids'],['A','B'])
        self.assertEqual(guarded['member_ids'],['B'])
        self.assertEqual(guarded['unknown_members'],['A'])
        self.assertNotIn('C',guarded['member_ids'])
        self.assertEqual(guarded['review_totals']['reviewed_financial_objects'],2)

if __name__=='__main__':unittest.main()
