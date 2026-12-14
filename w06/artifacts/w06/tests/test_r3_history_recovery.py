"""IND001-R05: real saved messages, fresh instances, graph replay and HTTP recovery."""
import sqlite3
import pytest
from test_r3_bound import ACCOUNT, installation, home, start
from test_r3_review1 import web
from test_r3_checkpoint_recovery import cleared
from fde_product.actions import ActionError


def saved_rows(agent):
    return agent.connection.execute("SELECT checkpoint_id,type,checkpoint FROM checkpoints WHERE thread_id='history'").fetchall()


def replace_history(agent, rows, field, value, connection=None):
    connection=connection if connection is not None else agent.connection
    with connection:
        for checkpoint_id, kind, data in rows:
            checkpoint=agent.saver.serde.loads_typed((kind,data))
            checkpoint['channel_values'][field]=value
            new_kind,new_data=agent.saver.serde.dumps_typed(checkpoint)
            connection.execute("UPDATE checkpoints SET type=?,checkpoint=? WHERE thread_id='history' AND checkpoint_id=?",(new_kind,new_data,checkpoint_id))


def test_internal_history_failure_keeps_recovery_contract_after_restart(home):
    agent=start(home)
    agent.run('建立真实历史','history',identity=ACCOUNT)
    rows=saved_rows(agent)
    agent.close()
    variants=[('messages',1),('messages',None),('messages',{}),('messages',[None]),
              ('messages',[{'role':'assistant','tool_calls':[None]}]),('time_options',[{}])]
    for i,(field,value) in enumerate(variants):
        # Corrupt only this isolated test's persisted state, then read in a fresh Agent.
        with sqlite3.connect(home/'checkpoints.sqlite') as connection:
            replace_history(agent,rows,field,value,connection)
        agent=start(home)
        try:
            count=agent.model.inner.count
            with pytest.raises(ActionError,match='^W06_CHECKPOINT_UNAVAILABLE$'):
                agent.run('继续','history',identity=ACCOUNT)
            assert agent.model.inner.count==count
            cleared(agent)
            with web(agent) as post:
                assert post('/api/login',{'account_id':ACCOUNT})[0]==200
                status,body=post('/api/run',{'session_id':'history','text':'继续'})
                assert status==409 and body['error']=='W06_CHECKPOINT_UNAVAILABLE'
                assert body['reset_session'] is True and '新' in body['message']
                assert not {'result','observations'}.intersection(body)
                assert agent.model.inner.count==count
                cleared(agent)
                status,body=post('/api/run',{'session_id':'history','text':5})
                assert status==400 and body['error']=='INVALID_REQUEST'
                status,body=post('/api/run',{'session_id':'recovered-'+str(i),'text':'新任务'})
                assert status==200
            cleared(agent)
        finally:agent.close()


@pytest.mark.parametrize('mutation',['channel','pending-write'])
def test_internal_history_is_checked_on_graph_reload(home,monkeypatch,mutation):
    agent=start(home)
    try:
        agent.run('首次','history',identity=ACCOUNT)
        count=agent.model.inner.count
        rows=saved_rows(agent)
        original=agent.read_history
        def corrupt_after_history(config):
            snapshot=original(config)
            if mutation=='channel':replace_history(agent,rows,'messages',None)
            else:
                saved=agent.saver.get_tuple(config)
                agent.saver.put_writes(saved.config,[('messages',None)],'model-task')
            return snapshot
        monkeypatch.setattr(agent,'read_history',corrupt_after_history)
        with pytest.raises(ActionError,match='^W06_CHECKPOINT_UNAVAILABLE$'):
            agent.run('继续','history',identity=ACCOUNT)
        assert agent.model.inner.count==count
        cleared(agent)
    finally:agent.close()


def test_real_tool_history_remains_usable_on_followup(home):
    agent=start(home)
    try:
        mid=next(mid for mid,m in agent.member_service.implementation.members.items()
                 if '1203' in m.get('registered_stores',[]))
        agent.model.inner.plan=[[{'name':'get_member','args':{'member_id':mid}}],'final']
        first=agent.run('本店资料','tool-history',identity=ACCOUNT)
        count=agent.model.inner.count
        assert count>=2 and first['session_id']=='tool-history'
        second=agent.run('继续','tool-history',identity=ACCOUNT)
        assert second['session_id']=='tool-history' and agent.model.inner.count>count
        cleared(agent)
    finally:agent.close()


def test_corrupt_history_cannot_hide_identity_version_or_retirement_errors(home,monkeypatch):
    from fde_product.w06.runtime import retire_home
    agent=start(home)
    try:
        agent.run('首次','history',identity=ACCOUNT)
        replace_history(agent,saved_rows(agent),'messages',None)
        monkeypatch.setattr(agent.saver.serde,'loads_typed',lambda *_:pytest.fail('decoded before authorization'))
        with pytest.raises(ActionError,match='SESSION_IDENTITY_MISMATCH'):
            agent.run('继续','history',identity='exec-01')
        original=agent.prompt
        agent.prompt+='提示修订'
        with pytest.raises(ActionError,match='SESSION_POLICY_RESTART_REQUIRED'):
            agent.run('继续','history',identity=ACCOUNT)
        agent.prompt=original
        retire_home(home)
        with pytest.raises(ActionError,match='W06_HOME_RETIRED_NEW_HOME_REQUIRED'):
            agent.run('继续','history',identity=ACCOUNT)
    finally:agent.close()
