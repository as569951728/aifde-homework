"""Tag-derived evidence must retain restrictions, not unrelated profile data."""
from copy import deepcopy
import json
import pytest
from test_r2_privacy import policy, HQ

@pytest.mark.parametrize('dest',['model','ui','log'])
@pytest.mark.parametrize('quote,want',[
    ('母婴-0到3岁;生鲜偏好;勿发短信-本人要求','勿发短信-本人要求'),
    ('自定义购物偏好甲，勿打电话-本人要求；价格敏感,勿发短信-投诉过','勿打电话-本人要求；勿发短信-投诉过'),
    ('勿打电话-本人要求\n私有兴趣乙；请勿再联系：本人要求','勿打电话-本人要求；请勿再联系：本人要求'),
])
def test_profile_fragments_cannot_be_laundered_through_crm_quote(dest,quote,want):
    p=policy()
    evidence={'source_id':'CRM:QH10014250','source_file':'crm_member_export.csv',
              'source_row':14248,'quote':quote,'scope':'sms','rule_version':'literal-rule'}
    raw={'status':'partial','member_id':'Uabc','policy':{'channels':{'sms':'blocked','telephone':'unknown'},
         'restriction_evidence':[evidence]}}
    old=deepcopy(raw)
    out=p.after_result(HQ,'get_member',{},raw,dest,'review')
    r=out['policy']['restriction_evidence'][0]
    assert r['quote']==want
    assert {k:v for k,v in r.items() if k!='quote'}=={k:v for k,v in evidence.items() if k!='quote'}
    assert out['policy']['channels']==raw['policy']['channels'] and raw==old
    # A second projection must not alter the retained original restriction.
    assert p.after_result(HQ,'get_member',{},out,dest,'review')['policy']==out['policy']

def test_unrecognized_tag_remains_pending_without_promoting_profile_to_business_text():
    p=policy()
    raw={'status':'partial','policy':{'channels':{'sms':'unknown','telephone':'unknown'},
        'restriction_evidence':[{'source_file':'crm_member_export.csv','source_row':3,
        'quote':'自定义私有偏好甲；电话偏好乙','scope':'unknown','reason':'UNREVIEWED_FREE_TEXT'}]}}
    out=p.after_result(HQ,'get_member',{},raw,'model','s')
    r=out['policy']['restriction_evidence'][0]
    assert '自定义私有偏好甲' not in r['quote'] and '电话偏好乙' not in r['quote']
    assert '省略' in r['quote'] and '渠道' in r['quote']
    assert r['scope']=='unknown' and r['reason']=='UNREVIEWED_FREE_TEXT'
    assert out['policy']['channels']=={'sms':'unknown','telephone':'unknown'}

def test_non_tag_contact_reason_and_quoted_original_keep_their_own_provenance():
    p=policy()
    raw={'source_file':'小林工作账_勿扰名单.csv','source_row':84,'quote':'勿发短信-本人要求',
         'original_quote':'其他','basis_file':'crm_member_export.csv','basis_row':14248}
    assert p.after_result(HQ,'get_member',{},raw,'model','s')==raw

def test_nested_message_cannot_reintroduce_raw_tag_quote():
    p=policy()
    raw={'source_file':'crm_member_export.csv','source_row':14248,
         'quote':'生鲜偏好;勿发短信-本人要求','original_quote':'价格敏感；勿打电话-本人要求'}
    sent,_=p.before_model(HQ,[{'role':'tool','content':json.dumps({'policy':{'restriction_evidence':[raw]}},ensure_ascii=False)}],[],'s','agent')
    result=json.loads(sent[0]['content'])['policy']['restriction_evidence'][0]
    assert result['quote']=='勿发短信-本人要求' and result['original_quote']=='勿打电话-本人要求'

def test_schema_literal_is_sanitized_or_rejected_before_transport():
    from fde_product.models import ModelError
    p=policy();raw={'source_file':'crm_member_export.csv','quote':'生鲜偏好;勿发短信-本人要求'}
    tools=[{'type':'function','function':{'name':'submit_member_analysis','parameters':{'type':'object',
            'properties':{'quote':{'const':raw}},'required':['quote']}}}]
    # The existing invariant forbids silently rewriting a fixed final contract.
    with pytest.raises(ModelError,match='W06_EGRESS_BLOCKED'):
        p.before_model(HQ,[],tools,'s','agent')
