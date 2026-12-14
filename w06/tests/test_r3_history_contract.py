"""Persisted application state must be usable before it leaves the history boundary."""
import pytest
from langgraph.checkpoint.base import empty_checkpoint
from fde_product.actions import ActionError
from test_r3_checkpoint_shape import saver

BAD = [
 ('messages', 1), ('messages', None), ('messages', {}), ('messages', [None]),
 ('messages', [{}]), ('messages', [{'role': 1, 'content': 'x'}]),
 ('messages', [{'role': 'assistant', 'content': {}}]),
 ('messages', [{'role': 'assistant', 'tool_calls': {}}]),
 ('messages', [{'role': 'assistant', 'tool_calls': [None]}]),
 ('messages', [{'role': 'assistant', 'tool_calls': [{'id':'c','function':{'name':1,'arguments':'{}'}}]}]),
 ('messages', [{'role': 'tool', 'content': 'ok'}]),
 ('time_options', None), ('time_options', [{}]),
 ('time_options', [{'id':'T1','label':'x','windows':1}]),
 ('confirmed_windows', {}), ('confirmed_windows', [['2026-01-01']]),
 ('steps', 'one'), ('repairs', True), ('usage', {'prompt_tokens':None}),
 ('observations', [None]), ('observations', [{'name':'get_member','result':None}]),
 ('draft', []), ('result', []), ('action_mode', 1), ('session', None), ('identity', []),
 ('__start__', {'messages':None}),
]

@pytest.mark.parametrize('channel,value', BAD)
@pytest.mark.parametrize('entry', ['get_tuple', 'list'])
def test_bad_saved_state_is_checkpoint_error(saver, channel, value, entry):
 reader,connection,config=saver
 checkpoint=empty_checkpoint();checkpoint['channel_values']={channel:value}
 kind,data=reader.serde.dumps_typed(checkpoint)
 connection.execute('UPDATE checkpoints SET type=?,checkpoint=?',(kind,data));connection.commit()
 with pytest.raises(ActionError,match='^W06_CHECKPOINT_UNAVAILABLE$'):
  result=getattr(reader,entry)(config)
  if entry=='list':list(result)

@pytest.mark.parametrize('value', [1,None,{}])
def test_bad_pending_history_write_is_checked_before_replay(saver,value):
 reader,_,config=saver
 saved=reader.get_tuple(config)
 reader.put_writes(saved.config,[('messages',value)],'model-task')
 with pytest.raises(ActionError,match='^W06_CHECKPOINT_UNAVAILABLE$'):reader.get_tuple(config)

def test_valid_pending_messages_are_preserved(saver):
 reader,_,config=saver
 saved=reader.get_tuple(config)
 messages=[{'role':'assistant','content':'done'}]
 reader.put_writes(saved.config,[('messages',messages)],'model-task')
 assert reader.get_tuple(config).pending_writes==[('model-task','messages',messages)]

@pytest.mark.parametrize('values', [{}, {'messages':[]}, {'steps':0},
 {'messages':[{'role':'user','content':'hi'},{'role':'assistant','content':None,'tool_calls':[{'id':'c','type':'function','function':{'name':'get_member','arguments':'{}'}}]},{'role':'tool','tool_call_id':'c','content':'{}'},{'role':'assistant','content':'done','tool_calls':None}]},
 {'time_options':[{'id':'T1','label':'窗口','windows':[['2025-01-01','2025-02-01'],['2026-01-01','2026-02-01']]}],'confirmed_windows':[]},
 {'__start__':{'messages':[{'role':'user','content':'hi'}],'steps':0}},
])
def test_empty_partial_and_valid_tool_history_stays_readable(saver,values):
 reader,connection,config=saver
 checkpoint=empty_checkpoint();checkpoint['channel_values']=values
 kind,data=reader.serde.dumps_typed(checkpoint)
 connection.execute('UPDATE checkpoints SET type=?,checkpoint=?',(kind,data));connection.commit()
 assert reader.get_tuple(config).checkpoint['channel_values']==values
 assert len(list(reader.list(config)))==1
