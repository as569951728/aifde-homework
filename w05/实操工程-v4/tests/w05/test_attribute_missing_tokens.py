"""Teacher review: missing-name tokens must not create spurious conflicts."""
from pathlib import Path
import copy, importlib.util, unittest
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('name_token_solution',ROOT/'customer/w05/solution.py')
solution=importlib.util.module_from_spec(spec);spec.loader.exec_module(solution)

def account(sid,name):
    system,rawid=sid.split(':',1)
    return {'system':system,'source_id':sid,'source_file':'crm_member_export.csv' if system=='CRM' else 'pos_member_export.csv',
            'source_row':1,'registered_store':'S1' if system=='CRM' else None,
            'raw':{'hy_id':rawid,'nm':name,'reg_shop':'S1','lv':'NA'} if system=='CRM' else {'pos_member_id':rawid,'name':name}}

class MissingNameTests(unittest.TestCase):
    def test_na_name_does_not_conflict_with_real_name(self):
        for token in ['NA','N/A',' NA ','ＮＡ']:
            with self.subTest(token=token):
                rows=[account('CRM:A','张三'),account('POS:B',token)]
                before=copy.deepcopy(rows);a=solution.member_attributes('synthetic',rows)
                self.assertEqual(a['display_name'],'张三');self.assertNotIn('name',a['conflicts'])
                self.assertEqual(a['sources'][1]['fields']['name']['raw'],token)
                self.assertEqual(a['sources'][1]['fields']['name']['status'],'missing')
                self.assertEqual(rows,before)
    def test_two_real_names_still_conflict(self):
        a=solution.member_attributes('synthetic',[account('CRM:A','张三'),account('POS:B','张先生')])
        self.assertIsNone(a['display_name']);self.assertEqual(set(a['conflicts']['name']),{'张三','张先生'})
    def test_all_missing_names_have_no_conflict(self):
        a=solution.member_attributes('synthetic',[account('CRM:A','NA'),account('POS:B','N/A')])
        self.assertIsNone(a['display_name']);self.assertEqual(a['names'],[]);self.assertNotIn('name',a['conflicts'])
    def test_name_token_rule_does_not_erase_other_fields(self):
        a=solution.member_attributes('synthetic',[account('CRM:A','Nadia')])
        self.assertEqual(a['display_name'],'Nadia');self.assertEqual(a['tier'],'NA')
    def test_existing_missing_tokens_still_work(self):
        for token in ['','NULL','-','无',None]:
            with self.subTest(token=token):
                a=solution.member_attributes('synthetic',[account('CRM:A','张三'),account('POS:B',token)])
                self.assertEqual(a['display_name'],'张三');self.assertNotIn('name',a['conflicts'])

if __name__=='__main__':unittest.main()
