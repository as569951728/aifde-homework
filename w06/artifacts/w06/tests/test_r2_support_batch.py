"""Local development regression over frozen synthetic W05 inputs, without querying an LLM."""
import hashlib
import os
from pathlib import Path
import json
import unittest

from fde_product.w06.policy import load_module

ROOT=Path(__file__).resolve().parents[1]


class BoundSupport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        home=Path(os.environ.get('W06_R2_TEST_HOME', ROOT/'work/home-r2-dev-20261206')).resolve()
        path=home/'member-binding.json'
        if not path.is_file():raise unittest.SkipTest('Local development binding unavailable')
        binding=json.loads(path.read_text())
        ctx={'home':str(home),'customer_dir':str(ROOT/'customer/w06'),'project':str((home/binding['project']).resolve()),
             'configuration':{'state':str((home/binding['configuration']['state']).resolve())},
             'member_binding_sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        cls.module=load_module(ROOT/'customer/w06/support.py','r2_bound_support_')
        cls.provider=cls.module.SupportEvidence(ctx)
        cls.provider.initialize()
        data=cls.provider.data
        cls.versions={'data_version':data['id'],'catalog_sha256':data['library_sha256'],'data_sha256':cls.provider.data_hash}

    def calculate(self,metrics,field,store,start,end,extra=None):
        intent={'metrics':metrics,'group_by':[],'filters':[{'field':field,'op':'eq','value':store}]+(extra or []),'start':start,'end':end}
        return self.provider.bounds(intent,self.versions)

    def test_refund_and_positive_net_use_different_people(self):
        metrics=['refund_cents','refund_buyer_count','avg_buyer_value','net_sales_cents','buyer_count']
        args=('store','1257','2025-07-01','2025-08-01')
        limits=self.calculate(metrics,*args)
        self.assertEqual((4,4),limits['refund_cents'][()])
        self.assertEqual((4,4),limits['refund_buyer_count'][()])
        for metric in ('net_sales_cents','buyer_count'):
            self.assertGreaterEqual(limits[metric][()][0],7)
        self.assertEqual((5,5),self.calculate(['refund_cents'],'store','L399',*args[2:])['refund_cents'][()])
        self.assertEqual((3,3),self.calculate(['refund_cents'],'store','L399',*args[2:],
                                               extra=[{'field':'member__tier','op':'eq','value':'金卡'}])['refund_cents'][()])

    def test_registration_and_unresolved_lower_bound(self):
        for store,expected in [('1144',(4,4)),('3791',(5,5))]:
            self.assertEqual(expected,self.calculate(['new_member_count'],'home_store',store,'2025-03-01','2025-04-01')['new_member_count'][()])
        self.assertEqual((1,None),self.calculate(['new_member_count'],'home_store','8081','2024-10-02','2024-10-03')['new_member_count'][()])
        self.assertEqual((5,None),self.calculate(['net_sales_cents'],'store','6475','2025-06-01','2025-07-01')['net_sales_cents'][()])

    def test_mismatched_binding_cannot_authorize(self):
        intent={'metrics':['refund_cents'],'group_by':['store'],'filters':[],'start':'2025-07-01','end':'2025-08-01'}
        with self.assertRaises(ValueError):
            self.provider.bounds(intent,{**self.versions,'catalog_sha256':'different'})
