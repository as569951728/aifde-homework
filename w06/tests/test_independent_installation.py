"""New-operator accounting: no network, no real key, no author ledger mutation."""
import json
import sqlite3
import uuid
import pytest
from fde_product.models import ModelError
from fde_product.w06.budget import BudgetLedger
from fde_product.w06.egress import encoded, private_write, sha
from fde_product.w06.interaction_runtime import (
    open_budget_group, open_installation_budget_group, group_total,
    private_dir, InteractionLedger, validate_prior)


def ledger(root, parent):
    batch=uuid.uuid4().hex
    folder=private_dir(parent/batch)
    inner=BudgetLedger(folder/'budget.sqlite',batch,create=True)
    private_write(root/'runs'/(batch+'.json'),encoded({'batch_id':batch,'ledger':str(folder/'budget.sqlite')}))
    with sqlite3.connect(root/'registry.sqlite') as db:
        db.execute('insert into runs values(?,?)',(batch,str(folder/'budget.sqlite')))
    return InteractionLedger(inner,root,sha(root/'group.json'))


def test_legacy_live_still_rejects_empty_history(tmp_path):
    with pytest.raises(ModelError,match='W06_INTERACTION_PRIOR_REQUIRED'):
        open_budget_group(tmp_path/'author','live',[])
    assert not (tmp_path/'author/group.json').exists()


def test_new_operator_starts_empty_and_reopen_preserves_pool(tmp_path):
    root=open_installation_budget_group(tmp_path/'installation')
    first=(root/'group.json').read_bytes()
    a=ledger(root,tmp_path/'ledgers')
    try:
        token=uuid.uuid4().hex;a.reserve(token,'a'*64)
        a.settle(token,{'prompt_tokens':100,'completion_tokens':10,'total_tokens':110})
        expected=group_total(root)
        reopened=open_installation_budget_group(tmp_path/'installation')
        assert group_total(reopened)==expected
        assert expected['requests']==1 and expected['spent_micro_cny']==280
        assert (root/'group.json').read_bytes()==first
    finally:a.close()


def test_second_home_cannot_reset_unknown_or_cumulative_cap(tmp_path):
    root=open_installation_budget_group(tmp_path/'installation')
    a=ledger(root,tmp_path/'ledgers');b=ledger(root,tmp_path/'ledgers')
    usage={'prompt_tokens':1048576,'completion_tokens':16384,'total_tokens':1064960}
    try:
        token=uuid.uuid4().hex;a.reserve(token,'a'*64);a.fail(token,'NETWORK_FAILED')
        for _ in range(12):
            token=uuid.uuid4().hex;b.reserve(token,'b'*64);b.settle(token,usage)
        snapshot=group_total(root)
        assert snapshot['reserved_micro_cny']==2230000 and snapshot['requests']==13
        with pytest.raises(ModelError,match='W06_CUMULATIVE_BUDGET_EXHAUSTED'):
            b.reserve(uuid.uuid4().hex,'c'*64)
        assert group_total(root)==snapshot
    finally:a.close();b.close()


def test_existing_pool_cannot_be_relabelled(tmp_path):
    root=open_budget_group(tmp_path/'existing','recording',[])
    before=(root/'group.json').read_bytes()
    with pytest.raises(ModelError,match='W06_INTERACTION_BUDGET_GROUP_CHANGED'):
        open_installation_budget_group(root)
    assert (root/'group.json').read_bytes()==before


def test_independent_pool_cannot_reopen_as_legacy(tmp_path):
    root=open_installation_budget_group(tmp_path/'installation')
    with pytest.raises(ModelError,match='W06_INTERACTION_PRIOR_REQUIRED'):
        open_budget_group(root,'live',[])


@pytest.mark.parametrize('change',[{'origin':'arbitrary'},{'prior':[{'batch_id':'foreign'}]},{'mode':'recording'}])
def test_independent_origin_and_history_are_checked(tmp_path,change):
    root=open_installation_budget_group(tmp_path/'installation')
    data=json.loads((root/'group.json').read_text());data.update(change)
    with pytest.raises(ModelError):validate_prior(data)


def test_missing_registered_ledger_does_not_reset(tmp_path):
    root=open_installation_budget_group(tmp_path/'installation');a=ledger(root,tmp_path/'ledgers')
    try:
        (root/'runs'/next((root/'runs').iterdir()).name).unlink()
        with pytest.raises(ModelError,match='W06_INTERACTION_REGISTRY_CHANGED'):group_total(root)
    finally:a.close()


def test_symlink_budget_destination_rejected(tmp_path):
    real=tmp_path/'real';real.mkdir(mode=0o700)
    alias=tmp_path/'alias';alias.symlink_to(real,target_is_directory=True)
    with pytest.raises(ModelError,match='W06_INTERACTION_PATH'):open_installation_budget_group(alias)
