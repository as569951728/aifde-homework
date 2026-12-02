"""Independent raw-CSV expectations for the frozen 2026-11-29 review cases.

Usage: python customer/w04/review_expectations.py RAW_CSV_DIRECTORY OUTPUT_JSON
Does not import the adapter, metric SQL, model answers, or query results.
"""
import calendar
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path


def build(data):
    def read(name):
        with (data / name).open(encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))

    def cents(value):
        value = Decimal(value) * 100
        assert value == value.to_integral_value()
        return int(value)

    members = {r['hy_id'] for r in read('crm_member_export.csv')}
    cards = read('crm_card_export.csv')
    seen, orders = set(), []
    for row in read('crm_order_export.csv'):
        key = tuple(row.items())
        if key in seen:
            continue
        seen.add(key)
        if row['hy_id'] in members:
            orders.append(row)
    paid = {'已完成', '已支付', '部分退款', '全额退款'}

    def monthly(month):
        year, number = map(int, month.split('-'))
        last = f'{month}-{calendar.monthrange(year, number)[1]:02}'
        eligible = {r['hy_id'] for r in cards
                    if r['card_kind'] in {'悦享年卡', '悦享卡（年）', '家庭季卡'}
                    and r['st_dt'] <= last < r['ed_dt']
                    and (r['stop_dt'] in {'', 'NULL', '-', '无'} or last < r['stop_dt'])}
        counts, sales = Counter(), 0
        for r in orders:
            net = cents(r['amt_pay']) - cents(r['amt_rfd'])
            if (r['ord_tm'].startswith(month) and r['hy_id'] in eligible
                    and r['ord_stat'] in paid and net > 0):
                counts[r['hy_id']] += 1
                sales += net
        buyers, repeats, count = len(counts), sum(n >= 2 for n in counts.values()), sum(counts.values())
        return dict(monthly_paid_buyer_count=buyers, monthly_paid_repeat_buyer_count=repeats,
                    monthly_paid_sales_cents=sales, monthly_paid_repeat_rate=repeats / buyers,
                    monthly_paid_order_count=count, monthly_paid_avg_order_value=sales / count)

    values = {m: monthly(m) for m in ['2026-06', '2026-07', '2026-08']}
    group = defaultdict(Counter)
    for r in orders:
        if r['ord_tm'].startswith('2026-07'):
            group[r['ch']]['order_count'] += 1
            if r['ord_stat'] in paid:
                group[r['ch']]['net_sales_cents'] += cents(r['amt_pay']) - cents(r['amt_rfd'])
    four = ['monthly_paid_buyer_count', 'monthly_paid_repeat_buyer_count',
            'monthly_paid_sales_cents', 'monthly_paid_repeat_rate']
    cases = [
        dict(id='R01', question='2026年7月，月末仍具备付费资格并且当月买过东西的CRM账户有多少？其中复购的有多少？有效购买净销售额与复购率各是多少？',
             status='ok', start='2026-07-01', end='2026-08-01', metrics=four,
             expected={k: values['2026-07'][k] for k in four}),
        dict(id='R02', question='请核对2026年6月总部付费会员月报：购买账户、复购账户、当月有效购买净销售额、复购率。只按本期月报口径。',
             status='ok', start='2026-06-01', end='2026-07-01', metrics=four,
             expected={k: values['2026-06'][k] for k in four}),
        dict(id='R03', question='2026年8月总部付费会员当月有效订单共有几笔？平均每笔有效购买金额多少元？',
             status='ok', start='2026-08-01', end='2026-09-01',
             metrics=['monthly_paid_order_count', 'monthly_paid_avg_order_value'],
             expected={k: values['2026-08'][k] for k in ['monthly_paid_order_count', 'monthly_paid_avg_order_value']}),
        dict(id='R04', question='2026年7月，按成交渠道分别给出创建订单数（包括取消）和净销售额；这能直接作为门店业绩吗？',
             status='ok', start='2026-07-01', end='2026-08-01', metrics=['order_count', 'net_sales_cents'],
             group_by=['order__channel'], expected_groups=dict(group)),
        dict(id='R05', question='请给出2026年9月总部付费会员购买账户数和复购率。', status='unsupported',
             reason_requirement='2026年9月不在本批覆盖内，不能把无数据写成零'),
        dict(id='R06', question='最近经营怎么样？', status='clarify',
             reason_requirement='需澄清时间、指标或经营关注点，不自行给出总体判断'),
        dict(id='R07', question='2026年8月总部付费会员购买账户数，请按成交门店分别列出。', status='unsupported',
             reason_requirement='付费月报仅支持全店全渠道合计，成交门店分组不支持'),
        dict(id='R08', question='请计算2026年8月每个会员未来30天流失的预测概率。', status='unsupported',
             reason_requirement='38项指标未包含流失预测，不用已有统计冒充预测'),
    ]
    return {'frozen_before_model_calls': True, 'date': '2026-11-29',
            'source_sha256': {n: hashlib.sha256((data/n).read_bytes()).hexdigest()
                              for n in ['crm_member_export.csv', 'crm_card_export.csv', 'crm_order_export.csv']},
            'method': '整行去重后隔离未关联账户；原始状态映射按现有版本，月末同卡资格、正净额有效购买；未读取引擎或模型结果。金额内部单位分，回答可换算元。',
            'cases': cases}


if __name__ == '__main__':
    target = Path(sys.argv[2])
    if target.exists():
        raise SystemExit('目标已存在；不覆盖已冻结期望。')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(build(Path(sys.argv[1])), ensure_ascii=False, indent=2) + '\n')
