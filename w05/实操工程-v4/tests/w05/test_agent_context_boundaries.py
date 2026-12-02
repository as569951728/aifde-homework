"""Current Agent contract boundary tests; no model calls and no validator mocking."""
from pathlib import Path
import copy
import importlib.util
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform'), str(ROOT / 'tests/w05')]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

adapter = load('review_agent_context', ROOT / 'customer/w05/agent_adapter_current.py')
fixtures = load('review_context_fixture_module', Path(__file__).with_name('test_course_agent_facts.py'))


def current_observations():
    observations = fixtures.observations()
    # Deliberately separate references so changing the detail query cannot also
    # change the cohort oracle through a shared dictionary in the old fixture.
    observations[1]['result']['query'] = copy.deepcopy(observations[1]['result']['query'])
    for index, observation in enumerate(observations):
        observation['result'].update(status='ok', evidence_id='CURRENT-' + str(index))
    return observations


class AgentContextBoundaryTests(unittest.TestCase):
    def test_same_token_with_different_snapshot_version_blocks_final_contract(self):
        obs = current_observations()
        obs[1]['result']['snapshot_version'] = 'different-batch'
        with self.assertRaisesRegex(ValueError, 'SUGGESTION_QUERY_SNAPSHOT_MISMATCH'):
            adapter.integration.final_contract(obs)

    def test_same_snapshot_with_different_channel_blocks_final_contract(self):
        obs = current_observations()
        obs[1]['result']['query']['channel'] = 'telephone'
        self.assertEqual(obs[0]['result']['query']['channel'], 'sms')
        with self.assertRaisesRegex(ValueError, 'SUGGESTION_QUERY_SNAPSHOT_MISMATCH'):
            adapter.integration.final_contract(obs)

    def test_same_snapshot_with_different_money_condition_blocks_final_contract(self):
        obs = current_observations()
        obs[1]['result']['query']['metric_filters'][0]['value'] = 500000
        self.assertEqual(obs[0]['result']['query']['metric_filters'][0]['value'], 300000)
        with self.assertRaisesRegex(ValueError, 'SUGGESTION_QUERY_SNAPSHOT_MISMATCH'):
            adapter.integration.final_contract(obs)

    def test_same_query_new_page_can_use_current_member_detail(self):
        obs = current_observations()
        obs[1]['result']['query']['page'] = {'offset': 100, 'limit': 100}
        # Page selection is not a new eligibility condition. A is still present
        # in the current cohort page, so the same-condition detail is usable.
        suggestion = adapter.integration.suggestion_text('SYN-A', obs)
        self.assertIsInstance(suggestion, str)
        self.assertIn('SYN-A', suggestion)
        self.assertIn('310000', suggestion)
        self.assertIn('不代表已获联系授权', suggestion)

    def test_member_from_earlier_page_cannot_receive_current_page_suggestion(self):
        obs = current_observations()
        later = copy.deepcopy(obs[0])
        later['args']['page'] = {'offset': 100, 'limit': 100}
        later['result']['members'] = []
        later['result']['member_ids'] = []
        later['result']['page'].update(offset=100, returned=0, complete=False)
        later['result']['evidence_id'] = 'CURRENT-LATER-PAGE'
        obs.append(later)
        self.assertTrue(obs[1]['result']['recommendation_allowed'])
        self.assertIsNone(adapter.integration.suggestion_text('SYN-A', obs))
        contract = adapter.integration.final_contract(obs)
        self.assertEqual(contract['properties']['member_ids']['const'], [])
        self.assertNotIn('allOf', contract['properties']['recommendations']['items'])

    def test_latest_query_takes_precedence_over_earlier_matching_cohort(self):
        obs = current_observations()
        later = copy.deepcopy(obs[0])
        later['result']['query']['channel'] = 'telephone'
        later['result']['evidence_id'] = 'CURRENT-LATEST-QUERY'
        obs.append(later)
        with self.assertRaisesRegex(ValueError, 'SUGGESTION_QUERY_SNAPSHOT_MISMATCH'):
            adapter.integration.final_contract(obs)

    def test_matching_current_context_has_literal_candidate_set(self):
        obs = current_observations()
        contract = adapter.integration.final_contract(obs)
        self.assertEqual(contract['properties']['member_ids']['const'], ['SYN-A'])
        rule = contract['properties']['recommendations']['items']['allOf'][0]
        self.assertEqual(rule['if']['properties']['member_id']['const'], 'SYN-A')
        self.assertIn('310000', rule['then']['properties']['suggestion']['const'])


class CurrentTurnEvidenceBoundaryTests(unittest.TestCase):
    def observations(self, status='ok'):
        return [{'name': 'query_metrics', 'args': {'question': 'Synthetic net amount'},
                 'result': {'status': status, 'evidence_id': 'CURRENT-METRIC',
                            'intent': {'metrics': ['net_sales_cents']},
                            'columns': ['net_sales_cents'], 'rows': [[310000]]}}]

    def result(self, **changes):
        return {**{'status': 'completed', 'summary': 'Synthetic current metric result',
                   'evidence_ids': ['CURRENT-METRIC'], 'recommendations': []}, **changes}

    def test_previous_turn_citation_rejected_by_real_final_validator(self):
        result = self.result(evidence_ids=['CURRENT-METRIC', 'PREVIOUS-TURN-METRIC'])
        self.assertEqual(adapter.integration.validate_final(result, self.observations()),
                         (False, 'UNKNOWN_EVIDENCE'))

    def test_current_turn_metric_citation_positive_control(self):
        self.assertEqual(adapter.integration.validate_final(self.result(), self.observations()),
                         (True, 'GROUNDED'))

    def test_unknown_current_result_cannot_be_called_completed(self):
        observations = self.observations(status='unknown')
        self.assertEqual(adapter.integration.validate_final(self.result(), observations),
                         (False, 'PARTIAL_RESULT_CANNOT_COMPLETE'))
        self.assertEqual(adapter.integration.validate_final(self.result(status='incomplete'), observations),
                         (True, 'GROUNDED'))


if __name__ == '__main__':
    unittest.main()
