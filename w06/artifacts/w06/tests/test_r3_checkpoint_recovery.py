"""IND-001: exercise actual graph history, loopback HTTP, and a new-task recovery."""
import pytest

from test_r3_bound import ACCOUNT, installation, home, start
from test_r3_review1 import web
from fde_product.actions import ActionError


def corrupt(agent, payload):
    with agent.connection:
        agent.connection.execute(
            "UPDATE checkpoints SET type='msgpack', checkpoint=? WHERE thread_id='broken'", (payload,))


def cleared(agent):
    assert agent.current_identity is None and agent.current_session is None
    assert not agent.raw_results and not agent.ui_receipts


@pytest.mark.parametrize('payload', [bytes.fromhex(x) for x in ('01', '80', 'c1')], ids=['integer', 'empty-map', 'invalid-msgpack'])
def test_corrupt_history_prompts_new_task_in_direct_and_http_entries(home, payload):
    agent = start(home)
    try:
        agent.run('首次', 'broken', identity=ACCOUNT)
        count = agent.model.inner.count
        corrupt(agent, payload)
        with pytest.raises(ActionError, match='^W06_CHECKPOINT_UNAVAILABLE$'):
            agent.run('继续', 'broken', identity=ACCOUNT)
        assert agent.model.inner.count == count
        cleared(agent)
        with web(agent) as post:
            assert post('/api/login', {'account_id': ACCOUNT})[0] == 200
            status, body = post('/api/run', {'session_id': 'broken', 'text': 5})
            assert status == 400 and body['error'] == 'INVALID_REQUEST'
            status, body = post('/api/run', {'session_id': 'broken', 'text': '继续'})
            assert status == 409 and body['error'] == 'W06_CHECKPOINT_UNAVAILABLE'
            assert body['reset_session'] is True
            assert 'result' not in body and 'observations' not in body
            assert '新' in body['message']
            assert agent.model.inner.count == count
            cleared(agent)
            status, body = post('/api/run', {'session_id': 'fresh', 'text': '新任务'})
            assert status == 200 and body['session_id'] == 'fresh'
            assert agent.model.inner.count > count
            cleared(agent)
    finally: agent.close()


@pytest.mark.parametrize('payload', [bytes.fromhex(x) for x in ('01', '80', 'c1')], ids=['integer', 'empty-map', 'invalid-msgpack'])
def test_graph_internal_reload_also_rejects_corruption(home, payload, monkeypatch):
    agent = start(home)
    try:
        agent.run('首次', 'broken', identity=ACCOUNT)
        count = agent.model.inner.count
        original = agent.read_history
        def change_after_explicit_read(config):
            result = original(config)
            corrupt(agent, payload)
            return result
        monkeypatch.setattr(agent, 'read_history', change_after_explicit_read)
        with pytest.raises(ActionError, match='^W06_CHECKPOINT_UNAVAILABLE$'):
            agent.run('继续', 'broken', identity=ACCOUNT)
        assert agent.model.inner.count == count
        cleared(agent)
    finally: agent.close()
