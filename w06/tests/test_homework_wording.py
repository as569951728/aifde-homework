"""Task-book exact wording is an affirmative detail and relationship request."""
import pytest
from fde_product.w06.member_task import explicit_member_task

MEMBER='U079751ebe10b50e22b1aba6b'

@pytest.mark.parametrize('suffix,parameters',[('',{}),('，短信渠道',{'channel':'sms'}),('，电话渠道',{'channel':'telephone'})])
def test_teacher_exact_detail_sentence_requires_both_tools(suffix,parameters):
    task=explicit_member_task('查看会员 '+MEMBER+' 的最近消费、关联门店与订单、卡记录和补证事项'+suffix+'。')
    assert task=={'member_ids':[MEMBER],'tools':['get_member','member_relations'],'parameters':parameters,'exclusive':True}

@pytest.mark.parametrize('text',[
    '不要查看会员 '+MEMBER+' 的最近消费、关联门店与订单、卡记录和补证事项。',
    '请不要查询会员 '+MEMBER+' 的最近消费和卡记录。',
    '查看上一轮会员最近消费和卡记录。'])
def test_negative_or_unspecified_member_is_not_inferred(text):
    assert explicit_member_task(text) is None

def test_prohibited_relation_clause_does_not_add_a_tool():
    task=explicit_member_task('查看会员 '+MEMBER+' 的最近消费，请不要查看会员 '+MEMBER+' 的卡记录。')
    assert task['tools']==['get_member']

def test_card_only_request_does_not_grant_detail_or_expand_identity():
    task=explicit_member_task('查看会员 '+MEMBER+' 的卡记录。')
    assert task['tools']==['member_relations'] and task['member_ids']==[MEMBER]
