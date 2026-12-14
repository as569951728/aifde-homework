"""Task replanning must not turn a runtime/transport stop into another request."""
from copy import deepcopy
import pytest
from fde_product.w06.member_task import MemberTaskGuard
from test_live005 import task

@pytest.mark.parametrize('code', ['W06_TRANSPORT_OR_EVIDENCE_FAILED', 'W06_BUDGET_EXCEEDED', 'CALL_LIMIT'])
def test_runtime_stop_is_preserved_without_task_recovery(code):
    expected={'result':{'status':'incomplete','summary':code},'steps':2}
    class Base:
        def model_node(self,state):return deepcopy(expected)
    class Guard(MemberTaskGuard,Base):
        current_member_task=task()
        task_recoveries=0
        task_rejections=[]
    agent=Guard()
    out=agent.model_node({'messages':[],'observations':[],'steps':1})
    assert out==expected
    assert agent.task_recoveries==0
