"""Independent capability-boundary cases: confirmation cannot add capabilities.

These test the actual current adapter's final schema and validator before a model
submits its answer. They do not rewrite outputs or mock the validator.
"""
from pathlib import Path
import copy
import importlib.util
import json
import sys
import unittest
from jsonschema import validate, ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform'), str(ROOT / 'tests/w05')]
spec = importlib.util.spec_from_file_location('scope_followup_adapter', ROOT / 'customer/w05/agent_adapter_current.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
from test_course_agent_facts import observations as supported_observations

SUPPORTED = '1～3 条指标条件同时满足；指标窗口、最近有效购买间隔、会员等级、注册门店、联系渠道'
OR = '注册门店为1203，或者会员等级为金卡，二者满足其一即可'
FOUR = ['净消费不少于3000元（net_sales_cents>=300000分）',
        '有效订单数至少2笔（valid_order_count>=2）',
        '退款订单数不超过1笔（refund_order_count<=1）',
        '实付金额不少于3500元（payment_cents>=350000分）']


def rejected(conditions=None, metrics=True):
    conditions = list(conditions if conditions is not None else [OR])
    args = {'reference_date': '2026-09-01', 'start': '2025-09-01', 'end': '2026-09-01',
            'dormant_days': 60, 'channel': 'sms', 'unsupported_conditions': conditions}
    if metrics:
        args['metric_filters'] = [{'metric': 'net_sales_cents', 'op': 'gte', 'value': 300000}]
    return {'name': 'member_cohort', 'args': args, 'result': {
        'status': 'unsupported', 'code': 'CONDITION_NOT_SUPPORTED', 'member_ids': [],
        'unsupported_conditions': list(conditions), 'supported_conditions': SUPPORTED,
        'evidence_id': 'SYN-UNSUPPORTED'}}


def final_result(observations, summary):
    return {'status': 'clarification', 'summary': summary,
            'evidence_ids': ['SYN-UNSUPPORTED'], 'recommendations': [],
            'member_ids': [], 'unknown_member_ids': [], 'blocked_member_ids': [],
            'unresolved_source_ids': []}


class ScopeFollowupContract(unittest.TestCase):
    def summary(self, obs):
        value = adapter.integration.final_contract(obs)['properties']['summary']
        self.assertIn('const', value)
        return value['const']

    def test_or_keeps_both_branches_and_full_original_tool_conditions(self):
        obs = [rejected()]
        text = self.summary(obs)
        self.assertIn(OR, text)
        for term in ['2026-09-01', '2025-09-01', 'dormant_days', '60', 'sms',
                     'net_sales_cents', 'gte', '300000']:
            self.assertIn(term, text)
        self.assertIn('未完成', text)
        self.assertIn('用户确认不会增加系统能力', text)
        self.assertIn('未实现自动拆批、合并去重', text)

    def test_four_conditions_are_all_preserved_without_repeating_channel_question(self):
        text = self.summary([rejected(FOUR, metrics=False)])
        for condition in FOUR:
            self.assertIn(condition, text)
        self.assertIn('1～3', text)
        self.assertIn('sms', text)
        self.assertIn('超出工具上限', text)
        self.assertNotIn('请确认短信', text)

    def test_card_condition_is_preserved_and_manual_review_is_not_system_result(self):
        text = self.summary([rejected(['参考日仍持有有效年卡'])])
        self.assertIn('参考日仍持有有效年卡', text)
        self.assertIn('人工核对须由业务另行安排', text)
        self.assertIn('不视为系统已完成原题', text)
        self.assertIn('未授权联系、发券或修改记录', text)

    def test_new_implementation_is_required_before_claiming_same_full_request(self):
        text = self.summary([rejected()])
        self.assertIn('设计、实现并验证缺失能力', text)
        self.assertIn('用户明确修改需求', text)
        self.assertIn('修改后的新请求', text)

    def test_unsafe_or_future_promise_fails_schema_and_program_validation(self):
        obs = [rejected()]
        bad = final_result(obs, '确认后我会拆成两批、去重合并，按全部条件给出名单。')
        with self.assertRaises(ValidationError):
            validate(bad, adapter.integration.final_contract(obs))
        self.assertEqual(adapter.integration.validate_final(bad, obs),
                         (False, 'FACT_SUMMARY_SCOPE_MISMATCH'))

    def test_unsafe_four_future_promise_fails_schema_and_program_validation(self):
        obs = [rejected(FOUR, metrics=False)]
        bad = final_result(obs, '确认后我再按全部四个指标条件重新圈选。')
        with self.assertRaises(ValidationError):
            validate(bad, adapter.integration.final_contract(obs))
        self.assertEqual(adapter.integration.validate_final(bad, obs),
                         (False, 'FACT_SUMMARY_SCOPE_MISMATCH'))

    def test_fixed_summary_is_accepted_through_real_final_contract(self):
        obs = [rejected()]
        result = final_result(obs, self.summary(obs))
        validate(result, adapter.integration.final_contract(obs))
        self.assertEqual(adapter.integration.validate_final(result, obs), (True, 'GROUNDED'))
        result['status'] = 'completed'
        self.assertEqual(adapter.integration.validate_final(result, obs),
                         (False, 'PARTIAL_RESULT_CANNOT_COMPLETE'))

    def test_rejected_scope_cannot_offer_candidate_or_recommendation(self):
        obs = [rejected()]
        result = final_result(obs, self.summary(obs))
        result['member_ids'] = ['SYN-FAKE']
        self.assertEqual(adapter.integration.validate_final(result, obs),
                         (False, 'MEMBER_SET_MISMATCH'))

    def test_no_mutation_of_tool_inputs_or_results(self):
        obs = [rejected()]
        before = copy.deepcopy(obs)
        self.summary(obs)
        self.assertEqual(obs, before)

    def test_no_scope_rejection_from_other_tool_or_error_code(self):
        for field, value in [('name', 'query_metrics'), ('status', 'error'), ('code', 'OTHER_ERROR')]:
            with self.subTest(field=field):
                item = rejected()
                target = item if field == 'name' else item['result']
                target[field] = value
                self.assertIsNone(adapter.integration.fact_summary([item]))

    def test_supported_later_query_keeps_supported_summary_and_candidate(self):
        obs = supported_observations()
        obs[0]['result'].update(status='ok', evidence_id='SYN-SUPPORTED')
        obs[1]['result']['evidence_id'] = 'SYN-DETAIL'
        expected = adapter.integration.fact_summary(obs)
        actual = adapter.integration.fact_summary([rejected()] + obs)
        self.assertEqual(actual, expected)
        contract = adapter.integration.final_contract([rejected()] + obs)
        self.assertEqual(contract['properties']['member_ids']['const'], ['SYN-A'])
        self.assertNotIn('用户确认不会增加系统能力', actual)

    def test_latest_rejection_does_not_display_an_earlier_candidate_list(self):
        obs = supported_observations()
        for i, item in enumerate(obs):
            item['result'].update(status='ok', evidence_id='SYN-PREVIOUS-' + str(i))
        obs.append(rejected())
        text = self.summary(obs)
        self.assertIn(OR, text)
        self.assertNotIn('候选 SYN-A', text)
        self.assertEqual(adapter.integration.final_contract(obs)['properties']['member_ids']['const'], [])

    def test_unrelated_later_tool_does_not_erase_latest_rejection(self):
        obs = [rejected(), {'name': 'query_metrics', 'args': {'question': 'q'},
                           'result': {'status': 'error', 'code': 'NO_DATA'}}]
        self.assertIn(OR, self.summary(obs))

    def test_old_turn_does_not_leak_to_next_supported_turn(self):
        self.summary([rejected()])
        text = adapter.integration.fact_summary(supported_observations())
        self.assertNotIn(OR, text)
        self.assertIn('候选1', text)


if __name__ == '__main__':
    unittest.main()
