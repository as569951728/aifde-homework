"""Corrupt persisted state must request a new task, before graph use or decoding outside scope."""
import sqlite3
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.base import empty_checkpoint

from fde_product.actions import ActionError
from fde_product.w06.agent import SessionSaver


@pytest.fixture
def saver():
    connection = sqlite3.connect(':memory:')
    agent = SimpleNamespace(current_session='own', current_identity='account',
                            current_fingerprint='bound', runtime_problem=lambda _: None)
    result = SessionSaver(connection, agent)
    config = {'configurable': {'thread_id': 'own', 'checkpoint_ns': ''}}
    result.put(config, empty_checkpoint(), {'step': 0}, {})
    yield result, connection, config
    connection.close()


@pytest.mark.parametrize('payload', [bytes.fromhex(x) for x in ('01', '80', 'c1')], ids=['integer', 'empty-map', 'invalid-msgpack'])
@pytest.mark.parametrize('entry', ['get', 'get_tuple', 'list'])
def test_corrupt_persisted_checkpoint_requires_new_task(saver, payload, entry):
    reader, connection, config = saver
    connection.execute('UPDATE checkpoints SET type=?, checkpoint=?', ('msgpack', payload))
    connection.commit()
    with pytest.raises(ActionError, match='^W06_CHECKPOINT_UNAVAILABLE$'):
        value = getattr(reader, entry)(config)
        if entry == 'list': list(value)


@pytest.mark.parametrize('field,value', [
    ('v', None), ('v', True), ('id', 2), ('ts', []), ('channel_values', []),
    ('channel_versions', []), ('channel_versions', {'x': []}),
    ('versions_seen', []), ('versions_seen', {'node': []}),
    ('pending_sends', 1), ('updated_channels', [1]),
])
def test_invalid_checkpoint_envelope_does_not_reach_graph(saver, field, value):
    reader, connection, config = saver
    checkpoint = empty_checkpoint()
    checkpoint[field] = value
    kind, data = reader.serde.dumps_typed(checkpoint)
    connection.execute('UPDATE checkpoints SET type=?, checkpoint=?', (kind, data))
    connection.commit()
    with pytest.raises(ActionError, match='^W06_CHECKPOINT_UNAVAILABLE$'):
        reader.get_tuple(config)


def test_valid_fresh_and_saved_states_remain_readable(saver):
    reader, connection, config = saver
    assert reader.get(config)['channel_values'] == {}
    assert len(list(reader.list(config))) == 1
    connection.execute('DELETE FROM checkpoints')
    connection.commit()
    assert reader.get_tuple(config) is None
    assert list(reader.list(config)) == []


def test_wrong_session_is_denied_before_decode(saver, monkeypatch):
    reader, _, _ = saver
    def decode(*args): pytest.fail('unauthorized decode')
    monkeypatch.setattr(reader.serde, 'loads_typed', decode)
    other = {'configurable': {'thread_id': 'other'}}
    for operation in (reader.get, reader.get_tuple, lambda c: list(reader.list(c))):
        with pytest.raises(ActionError, match='SESSION_IDENTITY_MISMATCH'):
            operation(other)
