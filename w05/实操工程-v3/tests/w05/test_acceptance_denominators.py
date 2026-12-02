"""Check the actual delivered data table against independent, frozen inputs.

AC01 is covered for the currently delivered batch. AC02 is covered only for
separating order gaps from the disjoint object partitions. This does not claim
arbitrary overlapping issue populations or a dynamic zero-denominator renderer.
No expected count or percentage is extracted from the HTML under test.
"""
from pathlib import Path
from html.parser import HTMLParser
from decimal import Decimal, ROUND_HALF_UP
import csv
import hashlib
import json
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT.parents[1] / 'W05-rebuild-validation.html'
if not REPORT.is_file():
    # The submitted runtime carries the same delivered report for relocation.
    REPORT = ROOT / 'reports/W05-rebuild-validation.html'
REVIEW = ROOT / 'artifacts/w05/data-review-20261201-run01'
INDEPENDENT_COHORT = ROOT / 'setup/20261201-service-integration/expected-before-service.json'


def read(path):
    return json.loads(path.read_text())


def independent_expected():
    """Raw exports -> reviewed records; pre-service expectation -> object sets."""
    raw = read(ROOT / 'data/w05-v2/manifest.json')
    review = read(REVIEW / 'manifest.json')
    for name in ['orders_review.csv', 'quarantine.json', 'duplicates.json']:
        if hashlib.sha256((REVIEW / name).read_bytes()).hexdigest() != review['outputs'][name]:
            raise AssertionError('Independent reviewed input changed: ' + name)
    if review['source_hashes'] != raw['sha256']:
        raise AssertionError('Reviewed records and raw exports must be the same batch')
    with (REVIEW / 'orders_review.csv').open(newline='', encoding='utf-8-sig') as f:
        orders = sum(1 for _ in csv.DictReader(f))
    order_groups = {
        '合格': orders,
        '隔离': len(read(REVIEW / 'quarantine.json')),
        '完全重复': len(read(REVIEW / 'duplicates.json')),
    }
    raw_total = sum(raw['counts'][name] for name in ['crm_order_export.csv', 'pos_order_export.csv'])
    if sum(order_groups.values()) != raw_total:
        raise AssertionError('Independent order populations do not reconcile')
    frozen = read(INDEPENDENT_COHORT)
    if frozen['basis'] != 'previous_frozen_accepted_orders_identity_S2_and_validated_query_impact; independent_Python_main_query':
        raise AssertionError('Use the pre-service independent main-query expectation')
    groups = frozen['partitions']['sms']
    sets = [set(groups[name]) for name in ['candidate', 'pending', 'not_recommended']]
    if sum(map(len, sets)) != len(set().union(*sets)):
        raise AssertionError('Independent review partitions must be disjoint')
    return {
        'order_total': raw_total,
        'order_groups': order_groups,
        'object_total': len(set().union(*sets)),
        'object_groups': {label: len(groups[name]) for label, name in [
            ('候选', 'candidate'), ('待核', 'pending'), ('不推荐', 'not_recommended')]},
        'batch_gap_orders': frozen['main_query_gap_orders'],
    }


class DataTable(HTMLParser):
    """Read the published table, including its visible counts and units."""
    def __init__(self):
        super().__init__()
        self.active = False
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'section' and attrs.get('id') == 'data':
            self.active = True
        if not self.active:
            return
        if tag == 'tr':
            self.row = []
        if tag in ('td', 'th'):
            self.cell = []
        if tag == 'br' and self.cell is not None:
            self.cell.append(' ')

    def handle_data(self, data):
        if self.active and self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if not self.active:
            return
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(re.sub(r'\s+', ' ', ''.join(self.cell)).strip())
            self.cell = None
        if tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        if tag == 'section':
            self.active = False


def report_findings(text, expected):
    """A regression oracle over the actual document, not a renderer under test."""
    parser = DataTable()
    parser.feed(text)
    findings = []
    rows = parser.rows
    if len(rows) != 4 or any(len(row) != 3 for row in rows):
        return ['structure:data_table']
    if '总量' not in rows[0][0] or '分类' not in rows[0][1]:
        findings.append('structure:total_before_categories')

    def count(text, unit):
        m = re.search(r'([\d,]+)\s*' + unit, text)
        return int(m[1].replace(',', '')) if m else None

    def check_group(row, kind, title, unit):
        total = expected[kind + '_total']
        if title not in row[0] or count(row[0], unit) != total:
            findings.append(kind + ':total')
        for label, wanted in expected[kind + '_groups'].items():
            m = re.search(re.escape(label) + r'\s*([\d,]+)\s*[（(]\s*(\d+(?:\.\d+)?)%\s*[）)]', row[1])
            if not m:
                findings.append(kind + ':missing_category:' + label)
                continue
            if int(m[1].replace(',', '')) != wanted:
                findings.append(kind + ':count:' + label)
            ratio = (Decimal(wanted) * 100 / Decimal(total)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if Decimal(m[2]) != ratio:
                findings.append(kind + ':percentage:' + label)

    check_group(rows[1], 'order', '原始订单', '笔')
    check_group(rows[2], 'object', '核对对象', '个')
    if '无法归属' not in rows[3][0] or count(rows[3][1], '笔订单') != expected['batch_gap_orders']:
        findings.append('gap:separate_order_count')
    if '%' in rows[3][1] or '单独披露' not in rows[3][1]:
        findings.append('gap:separate_order_unit')
    notice = rows[3][2]
    if '订单口径' not in notice or f"不能加进{expected['object_total']}个对象的分母" not in notice:
        findings.append('gap:denominator_notice')
    return findings


class ReportDenominators(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.expected = independent_expected()
        cls.report = REPORT.read_text()

    def test_delivered_order_totals_and_percentages_match_reviewed_records(self):
        errors = report_findings(self.report, self.expected)
        self.assertEqual([e for e in errors if e.startswith(('order:', 'structure:'))], [])

    def test_delivered_object_percentages_match_pre_service_independent_sets(self):
        errors = report_findings(self.report, self.expected)
        self.assertEqual([e for e in errors if e.startswith(('object:', 'structure:'))], [])

    def test_unassigned_orders_are_separate_from_object_denominator(self):
        self.assertEqual(report_findings(self.report, self.expected), [])

    def test_mutation_wrong_order_total_is_rejected(self):
        original = f"{self.expected['order_total']:,}笔"
        changed = self.report.replace(original, f"{self.expected['order_total'] + 1:,}笔", 1)
        self.assertNotEqual(changed, self.report, 'Mutation must actually change the delivered table')
        self.assertIn('order:total', report_findings(changed, self.expected))

    def test_mutation_wrong_percentage_is_rejected_with_correct_counts(self):
        for old, new, error in [('99.70%', '99.71%', 'order:percentage:合格'),
                                ('50.96%', '53.00%', 'object:percentage:待核')]:
            with self.subTest(percentage=old):
                changed = self.report.replace(old, new, 1)
                self.assertNotEqual(changed, self.report, 'Mutation must hit the actual visible percentage')
                self.assertIn(error, report_findings(changed, self.expected))

    def test_mutation_adding_gap_orders_to_objects_is_rejected(self):
        e = self.expected
        wrong_total = e['object_total'] + e['batch_gap_orders']
        changed = self.report.replace(f"{e['object_total']}个", f'{wrong_total}个', 1)
        # Make the wrong percentages internally plausible, so merely checking
        # arithmetic against the document's own false denominator would pass.
        for label, value in e['object_groups'].items():
            wrong_ratio = Decimal(value) * 100 / Decimal(wrong_total)
            pattern = re.escape(label) + r'\d+[（(][\d.]+%[）)]'
            changed = re.sub(pattern, f'{label}{value}（{wrong_ratio:.2f}%）', changed, count=1)
        self.assertNotEqual(changed, self.report)
        errors = report_findings(changed, e)
        self.assertIn('object:total', errors)
        self.assertIn('object:percentage:候选', errors)
        self.assertIn('object:percentage:待核', errors)


if __name__ == '__main__':
    unittest.main(verbosity=2)
