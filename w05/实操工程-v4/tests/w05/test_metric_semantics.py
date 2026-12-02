"""W05 business contracts; formulas and historical evidence must not drift."""
import json
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / 'setup/20261201-metric-semantics/before/work/library'
LIB = ROOT / 'work/library'

def read(root, name):
    return json.loads((root / name).read_text())

def executable(value):
    if isinstance(value, dict):
        return {k: executable(v) for k, v in value.items() if k not in {'description', 'label'}}
    if isinstance(value, list):
        return [executable(x) for x in value]
    return value

class MetricSemantics(unittest.TestCase):
    def setUp(self):
        self.catalog = {x['id']: x for x in read(LIB, 'catalog.json')}
        self.old = {x['id']: x for x in read(OLD, 'catalog.json')}
        self.body = yaml.safe_load((LIB / 'metrics.yml').read_text())
        self.metrics = {x['name']: x for x in self.body['metrics']}
        self.scope = read(LIB, 'scope.json')

    def test_metric_ids_units_and_allowed_query_windows_preserved(self):
        self.assertEqual(set(self.catalog), set(self.old))
        self.assertEqual(len(self.catalog), 38)
        for key, item in self.catalog.items():
            self.assertEqual(item['unit'], self.old[key]['unit'])
            self.assertEqual(item.get('query_policy'), self.old[key].get('query_policy'))

    def test_executable_yaml_and_sql_preserved(self):
        self.assertEqual(executable(self.body), executable(yaml.safe_load((OLD / 'metrics.yml').read_text())))
        for p in OLD.glob('*.sql'):
            self.assertEqual(p.read_bytes(), (LIB / p.name).read_bytes())

    def test_historical_quotes_and_provenance_preserved(self):
        for key, item in self.catalog.items():
            self.assertEqual(item['sources'], self.old[key]['sources'])
        self.assertEqual(read(LIB, 'provenance.json')['batches'], read(OLD, 'provenance.json')['batches'])

    def test_buyer_count_is_financial_entities_not_exact_people(self):
        self.assertEqual(self.catalog['buyer_count']['name'], '购买财务实体数')
        self.assertEqual(self.metrics['buyer_count']['label'], '购买财务实体数')
        for text in [self.metrics['buyer_count']['description'], self.catalog['buyer_count'].get('definition', '')]:
            self.assertIn('已核实统一会员', text)
            self.assertIn('未决来源独立财务桶', text)
            self.assertIn('自然人数', text)
            self.assertIn('待核', text)

    def test_net_sales_explains_combined_sources_and_isolation(self):
        text = self.metrics['net_sales_cents']['description']
        for word in ['CRM', 'POS', '隔离', '原订单', '分', '取消']:
            self.assertIn(word, text)

    def test_scope_has_current_model_and_report_and_no_false_full_coverage(self):
        self.assertEqual(self.scope.get('business_model'), 'docs/w05/business_model.md')
        self.assertEqual(self.scope.get('report'), 'artifacts/w05/mvp_v1_report.json')
        for word in ['CRM', 'POS', '2024-09-01', '2026-09-01', '注册门店', '卡务', '未知']:
            self.assertIn(word, self.scope['scope'])

    def test_all_identity_sensitive_metrics_explain_current_grain(self):
        review = read(ROOT / 'setup/20261201-preinterview-review', 'metric-review.json')
        affected = [x['id'] for x in review['metrics'] if x['identity_affected']]
        self.assertEqual(len(affected), 18)
        for key in affected:
            with self.subTest(metric=key):
                self.assertIn('财务', self.metrics[key]['description'])
                self.assertIn('财务', self.catalog[key].get('definition', ''))

    def test_current_constraints_do_not_retain_old_crm_only_grain(self):
        for key, item in self.catalog.items():
            text = ' '.join(item.get('constraints', [])) + item.get('definition', '')
            with self.subTest(metric=key):
                for stale in ['不跨系统自然人。', '不同 CRM 会员账户数', '每个账户', '账户-自然月', '新注册 CRM 账户数']:
                    self.assertNotIn(stale, text)

    def test_first_purchase_is_covered_history_not_lifetime(self):
        for key in ['first_buyer_count', 'first_order_count', 'first_order_sales_cents', 'repeat_order_count']:
            text = self.metrics[key]['description']
            self.assertIn('覆盖', text)
            self.assertIn('财务', text)
            self.assertIn('历史', text)

    def test_monthly_qualification_does_not_multiply_cards_or_invent_pos_cards(self):
        text = self.catalog['monthly_paid_buyer_count'].get('definition', '')
        for word in ['月末', '不按卡重复', 'POS', '未知']:
            self.assertIn(word, text)
        self.assertEqual(self.catalog['monthly_paid_buyer_count']['query_policy'], {'full_month_only': True})

    def test_registration_uses_known_crm_join_not_migration_creation(self):
        text = self.metrics['new_member_count']['description']
        for word in ['最早', 'CRM', 'POS', '未知', '建档']:
            self.assertIn(word, text)

    def test_registered_store_is_separate_from_transaction_store(self):
        targets = {x['id']: x for x in read(LIB, 'dimension_targets.json')}
        text = targets['home_store']['meaning']
        for word in ['唯一', '多门店', '未知', '购买门店']:
            self.assertIn(word, text)
        self.assertEqual(targets['store'], {x['id']: x for x in read(OLD, 'dimension_targets.json')}['store'])

    def test_operational_exclusions_never_delete_finance(self):
        self.assertIn('运营排除不删除', self.scope['scope'])
        self.assertIn('未决', self.scope['statistics_unit'])

    def test_recency_is_service_condition_not_new_metric_or_self_report(self):
        self.assertNotIn('last_effective_purchase', self.catalog)
        rules = self.scope.get('cohort_rules', {})
        self.assertEqual(rules.get('reference_date'), '2026-09-01')
        self.assertEqual(rules.get('window'), ['2025-09-01', '2026-09-01'])
        self.assertEqual(rules.get('minimum_net_cents'), 300000)
        self.assertEqual(rules.get('dormant_days_gte'), 60)
        self.assertEqual(rules.get('effective_purchase'), "status='paid' and paid_cents>refund_cents")
        self.assertEqual(rules.get('no_record_means_dormant'), False)
        self.assertEqual(rules.get('self_report_is_verified_order'), False)

    def test_library_has_explicit_unresolved_entity_contract(self):
        path = LIB / 'entity_semantics.json'
        self.assertTrue(path.exists(), 'Missing current W05 grain declaration')
        if not path.exists(): return
        data = read(LIB, path.name)
        self.assertEqual(data['grain_version'], 'w05-verified-person-and-unresolved-source-1')
        self.assertEqual(data['unresolved_bucket_policy'], 'retain_financial_records_not_verified_people')

    def test_old_validation_not_presented_as_new_execution(self):
        provenance = read(LIB, 'provenance.json')
        self.assertIn('w05_semantic_revision', provenance)
        self.assertIn('历史', provenance.get('inherited_validation_notice', ''))

if __name__ == '__main__':
    unittest.main(verbosity=2)
