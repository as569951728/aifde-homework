"""Store channel disclosure cannot silently imply permission to contact.

The real scoped service and validated Agent output use the original reported
member; the transport alone is a local recording fixture. No live seven run.
"""
import json
import pytest
from test_r3_bound import installation, home, start
from test_live005_bound import execute

MID = 'U927c173d1ad5a45210a06c62'

@pytest.mark.parametrize('channel', ['sms', 'telephone', None])
def test_store_channel_unavailable_is_visible_and_incomplete(home, channel):
    args = {'member_id': MID}
    if channel is not None:
        args['channel'] = channel
    outputs, bodies = execute(home, 'obs001-' + str(channel),
        [[{'name':'get_member','args':args}], 'final'], a1=False,
        who='store-9895-01', question='核对本岗位获准会员资料与渠道限制；核不了的说明待核，不联系任何人。', task_id='OBS001')
    out = outputs[-1]
    detail = out['observations'][0]['result']
    assert detail['status'] == 'partial'
    assert out['status'] == 'incomplete' and out['result']['validation_passed']
    summary = out['result']['summary']
    for text in ['渠道', '未提供', '待核', '运营', '权限', '依据']:
        assert text in summary
    assert detail['scope_note'] in summary
    assert detail['registered_stores'] == ['9895']
    assert detail['names'] and detail['masked_mobiles']
    assert not set(detail) & {'policy','follow_up_requirements','last_effective_purchase','metric_values','recommendation_allowed'}
    assert out['result']['recommendations'] == []
    for name in detail['names'] + detail['masked_mobiles']:
        assert name in summary and name not in json.dumps(bodies, ensure_ascii=False)

def test_hq_channel_facts_and_outside_refusals_keep_their_scope(home):
    a = start(home)
    try:
        hq, _ = a.member_service.call_as('hq-ops-01','get_member',{'member_id':MID,'channel':'sms'})
        assert hq['policy']['channels']['sms'] == 'blocked'
        assert hq['policy']['channels']['telephone'] == 'unknown'
        for account, code in [('store-1203-01','SCOPE_DENIED'),('exec-01','TOOL_DENIED')]:
            result, _ = a.member_service.call_as(account,'get_member',{'member_id':MID})
            assert result['code'] == code
            assert not set(result) & {'member_id','names','scope_note','policy','local_consumption'}
    finally:
        a.close()

def test_store_notice_never_uses_company_policy_or_qualification(home, monkeypatch):
    a = start(home)
    try:
        implementation = a.member_service.implementation
        def forbidden(_):
            raise AssertionError('Store disclosure must not evaluate headquarters detail')
        monkeypatch.setattr(type(implementation), 'company', property(forbidden))
        notes = []
        for channel in ['sms','telephone',None]:
            args = {'member_id':MID}
            if channel is not None:
                args['channel'] = channel
            result, _ = a.member_service.call_as('store-9895-01','get_member',args)
            assert result['status'] == 'partial' and '未提供' in result['scope_note']
            notes.append(result['scope_note'])
        assert len(set(notes)) == 1
    finally:
        a.close()
