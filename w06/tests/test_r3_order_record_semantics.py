"""WEB001: raw order records must never be described as completed purchases."""
import json
import csv
from pathlib import Path

import duckdb
import pytest

import test_r1_scope as support
from fde_product.w06.policy import load_module
from fde_product.w05.integration import final_contract
from fde_product.w06.recording import RecordingModel
from fde_product.w05.registry import product_extension
from test_r3_bound import installation, home
from test_r3_review1 import web

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def local_service():
    case = support.R1LocalServiceTests(methodName='runTest')
    case.setUp()
    try:
        yield case
    finally:
        case.doCleanups()


@pytest.mark.parametrize('scenario', ['all_cancelled', 'mixed', 'empty'])
def test_order_records_keep_status_amount_scope_and_pagination(local_service, scenario):
    c = local_service
    if scenario == 'all_cancelled':
        with duckdb.connect(str(c.project/'data.duckdb')) as db:
            db.execute("update raw_orders set status='cancelled',paid_cents=0,refund_cents=0 where store_id='1203'")
    mid = 'empty' if scenario == 'empty' else 'multi'
    expected_count = 0 if scenario == 'empty' else 2
    expected_money = (None, None) if scenario == 'empty' else (200, 50) if scenario == 'mixed' else (0, 0)
    detail = c.service.scoped_detail({'member_id': mid}, c.who)
    assert detail['local_consumption'] == dict(order_count=expected_count,
        recorded_paid_cents=expected_money[0], recorded_refund_cents=expected_money[1])
    pages = [c.service.scoped_relations({'member_id': mid, 'page': {'offset': i, 'limit': 1}}, c.who)
             for i in range(max(1, expected_count))]
    assert all(p['page']['total'] == expected_count for p in pages)
    orders = [o for p in pages for o in p['orders']]
    assert [o['order_id'] for o in orders] == ([] if scenario == 'empty' else ['a', 'c'])
    assert [o['status'] for o in orders] == ([] if scenario == 'empty' else ['paid', 'cancelled'] if scenario == 'mixed' else ['cancelled', 'cancelled'])
    assert all(o['store_id'] == '1203' and o['provenance']['source_row'] == o['order_id'] for o in orders)
    presentation = load_module(ROOT/'customer/w06/presentation.py', 'web001_')
    summaries = []
    for tool, result in [('get_member', detail), *[('member_relations', p) for p in pages]]:
        observation = {'name': tool, 'args': {}, 'result': {**result, 'evidence_id': 'fact'}}
        summaries.append(final_contract([observation], presentation=presentation)['properties']['summary']['const'])
    # This field counts raw records, including cancelled orders; it is not a purchase metric.
    assert all('成交订单' not in s for s in summaries)
    assert f'本店订单记录 {expected_count} 条' in summaries[0]
    assert all('本店订单记录' in p['order_scope'] for p in pages)
    assert all('本店关联订单记录本页' in s for s in summaries[1:])
    assert c.service.company.mock_calls == []


class ContractRecording(RecordingModel):
    """Return the production answer contract; assertions below come from original CSV."""
    def reply(self, kind, messages, tools):
        if self.plan:
            return super().reply(kind, messages, tools)
        schema = next(t['function']['parameters'] for t in tools
                      if t['function']['name'] == 'submit_member_analysis')
        props = schema['properties']
        result = {k: v['const'] for k, v in props.items() if 'const' in v}
        result.update(status='incomplete', evidence_ids=props['evidence_ids']['items']['enum'],
                      recommendations=[])
        return {'role': 'assistant', 'content': json.dumps(result, ensure_ascii=False)}


def test_original_cancelled_orders_through_http_agent_model_and_ui(home):
    mid = 'U20f54d27ce5c668e409ab45d'
    with (ROOT/'inputs/w05-v6.1/evidence/inputs/raw/crm_order_export.csv').open(newline='', encoding='utf-8-sig') as f:
        original = [r for r in csv.DictReader(f) if r['hy_id'] == 'QH10081487']
    assert len(original) == 3
    local = [r for r in original if r['shop_cd'] == '1203']
    assert {r['ord_no'] for r in local} == {'O20250612000163', 'O20260611000023'}
    assert len(local) == 2 and all(r['ord_stat'] == '已取消' and float(r['amt_pay']) == 0 and float(r['amt_rfd']) == 0 for r in local)
    cls, options = product_extension(home)
    model = ContractRecording(home/'requests', plan=[[
        {'name': 'get_member', 'args': {'member_id': mid}},
        *[{'name': 'member_relations', 'args': {'member_id': mid, 'page': {'offset': i, 'limit': 1}}} for i in (0, 1)]
    ]])
    agent = cls(home, model, **options)
    try:
        with web(agent) as post:
            assert post('/api/login', {'account_id': 'store-1203-01'})[0] == 200
            status, body = post('/api/run', {'session_id': 'cancelled-orders', 'text': '核本店订单记录及关联来源'})
        assert status == 200 and body['account_id'] == 'store-1203-01' and body['audit_event']
        assert body['result']['status'] == 'incomplete'  # card/source scopes remain pending.
        detail = next(o['result'] for o in body['observations'] if o['name'] == 'get_member')
        assert detail['local_consumption'] == {'order_count': 2, 'recorded_paid_cents': 0, 'recorded_refund_cents': 0}
        pages = [o['result'] for o in body['observations'] if o['name'] == 'member_relations']
        assert [p['page']['total'] for p in pages] == [2, 2]
        orders = [r for p in pages for r in p['orders']]
        assert {r['order_id'] for r in orders} == {'CRM:'+r['ord_no'] for r in local}
        assert all(r['status'] == 'cancelled' and r['store_id'] == '1203' and r['provenance']['source_row'] for r in orders)
        assert '本店订单记录 2 条' in body['result']['summary'] and '成交订单' not in body['result']['summary']
        requests = list((home/'requests').glob('*.json'))
        assert model.count >= 2 and len(requests) == model.count
        final_request = json.loads(sorted(requests)[-1].read_text())
        summary = next(t['function']['parameters']['properties']['summary']['const']
                       for t in final_request['tools'] if t['function']['name'] == 'submit_member_analysis')
        assert '本店订单记录 2 条' in summary and '成交订单' not in summary
        assert all('CRM:'+r['ord_no'] not in json.dumps(body, ensure_ascii=False)
                   for r in original if r['shop_cd'] != '1203')
    finally:
        agent.close()
