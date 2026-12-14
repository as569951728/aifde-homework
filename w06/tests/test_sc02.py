"""Case-specific explanation must derive only from current authorized observations."""
from copy import deepcopy
from pathlib import Path
import pytest
from fde_product.w06.policy import load_module
ROOT=Path(__file__).resolve().parents[1]
presentation=load_module(ROOT/'customer/w06/presentation.py','sc02_present_')
DREF='a'*64;RREF='b'*64

def detail(mid='Ulocal',channel='sms',**patch):
 r={'status':'partial','presentation_scope':'registration_facts','member_id':mid,'registered_stores':['1203'],
    'scope_note':'未提供，待核。','names':['会员代号示例'],'masked_mobiles':[],'phone_projection':'hidden',
    'local_consumption':{'order_count':2,'recorded_paid_cents':300,'recorded_refund_cents':10},
    'versions':{'data_version':'same'},'evidence_id':DREF}
 r.update(patch);args={'member_id':mid}
 if channel is not None:args['channel']=channel
 return {'name':'get_member','args':args,'result':r}

def relation(mid='Ulocal',**patch):
 r={'status':'partial','presentation_scope':'local_relations','member_id':mid,'versions':{'data_version':'same'},'evidence_id':RREF,
    'page':{'total':2,'returned':1,'offset':0,'limit':1,'complete':False},
    'orders':[{'order_id':'Olocal','provenance':{'source_file':'orders.csv','source_row':7}}]}
 r.update(patch);return {'name':'member_relations','args':{'member_id':mid},'result':r}

def items(d,*other):return presentation.local_review_items(d,[d,*other])
def topic(rows,key):return next(r for r in rows if r['topic']==key)

@pytest.mark.parametrize('channel',['sms','telephone',None])
def test_channel_case_has_four_sections_and_current_citation(channel):
 d=detail(channel=channel);old=deepcopy(d);rows=items(d);r=topic(rows,'channel_disclosure')
 assert all(r[k] for k in ['known','missing','impact','next_step'])
 assert r['refs']==[DREF]
 assert (channel or '未指定') in r['known']
 assert '允许联系' in r['impact'] and '已发' not in r['next_step']
 assert d==old
 text=presentation.fact_summary([d]);assert all(t in text for t in ['已知：','缺失：','影响：','下一步：','依据：',DREF])

@pytest.mark.parametrize('names,phones,projection,expected',[
 ([],[],'missing','登记姓名'),(['甲','乙'],[],'hidden','多个'),(['甲'],[],'missing','手机'),
])
def test_missing_and_conflicting_visible_identity_are_specific(names,phones,projection,expected):
 rows=items(detail(names=names,masked_mobiles=phones,phone_projection=projection));r=topic(rows,'local_identity')
 assert expected in r['missing']
 assert '本人' not in r['known'] and '同一人' in r['impact']

def test_hidden_phone_is_not_missing_and_other_members_do_not_supply_evidence():
 d=detail();rows=items(d,relation(mid='Uforeign'))
 assert not any(r['topic']=='local_identity' for r in rows)
 assert RREF not in str(rows) and '未取得' in topic(rows,'local_orders')['missing']

def test_zero_local_records_does_not_become_no_company_consumption():
 r=topic(items(detail(local_consumption={'order_count':0,'recorded_paid_cents':None,'recorded_refund_cents':None})),'local_orders')
 assert '0' in r['known'] and '不能' in r['impact'] and '公司' in r['impact']
 assert '按0' not in r['known']

def test_matching_relation_has_current_reference_and_page_boundary():
 r=topic(items(detail(),relation()),'local_orders')
 assert set(r['refs'])=={DREF,RREF} and '本页' in r['known'] and '完整' in r['impact']

@pytest.mark.parametrize('change',[
 {'versions':{'data_version':'old'}}, {'evidence_id':None},
 {'member_id':'Uwrong'}, {'status':'error','code':'SCOPE_DENIED'},
])
def test_stale_wrong_failed_or_uncited_relation_does_not_supply_evidence(change):
 rows=items(detail(),relation(**change));assert RREF not in str(rows)
 assert '未取得' in topic(rows,'local_orders')['missing']

def test_latest_failed_relation_never_falls_back_to_previous_success():
 bad=relation(status='error',code='TOOL_DENIED');bad['result'].pop('member_id')
 rows=items(detail(),relation(),bad);assert RREF not in str(rows)

def test_missing_order_locator_is_pending_and_not_fabricated():
 r=topic(items(detail(),relation(orders=[{'order_id':'Olocal','provenance':{}}])),'local_orders')
 assert '来源' in r['missing'] and '行号' in r['missing']
 assert 'orders.csv' not in str(r)

def test_absent_detail_citation_fails_closed_without_inventing_reference():
 d=detail(evidence_id=None);rows=items(d)
 assert len(rows)==1 and rows[0]['topic']=='current_evidence' and rows[0]['refs']==[]
 assert '未取得' in rows[0]['missing'] and '300' not in str(rows)

def test_rendering_uses_member_and_channel_from_this_observation_only():
 first=detail(mid='Uone',channel='sms');second=detail(mid='Utwo',channel='telephone',evidence_id='c'*64)
 a=presentation.fact_summary([first]);b=presentation.fact_summary([second])
 assert 'Uone' in a and 'Uone' not in b and DREF not in b
 assert 'telephone' in b and '请求渠道 sms' not in b

def test_non_store_results_do_not_get_case_followup():
 d=detail();d['result'].pop('local_consumption')
 assert presentation.local_review_items(d,[d])==[]

def test_scope_note_has_channel_field_basis_and_never_calls_company():
 from test_r1_scope import R1LocalServiceTests
 fixture=R1LocalServiceTests();fixture.setUp()
 try:
  out=fixture.service.scoped_detail({'member_id':'multi','channel':'sms'},fixture.who)
  assert out['status']=='partial'
  assert '字段权限原则' in out['scope_note'] and 'DC-13' in out['scope_note']
  assert 'DC-01/02/03' not in out['scope_note']
  assert fixture.service.company.mock_calls==[]
 finally:fixture.doCleanups()



@pytest.mark.parametrize('row',['55335',55335])
def test_available_source_locator_not_claimed_missing(row):
 r=topic(items(detail(),relation(orders=[{'order_id':'Olocal','provenance':{'source_file':'crm_order_export.csv','source_row':row}}])),'local_orders')
 assert '行号缺失' not in r['missing']
@pytest.mark.parametrize('row',[None,'',0,'0',-1,'-1',True,'unknown','1.2'])
def test_invalid_locator_remains_pending(row):
 r=topic(items(detail(),relation(orders=[{'order_id':'Olocal','provenance':{'source_file':'crm_order_export.csv','source_row':row}}])),'local_orders')
 assert '行号缺失' in r['missing']
