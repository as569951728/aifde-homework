import hashlib
import sqlite3
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from fde_product.w06.budget import BudgetError, BudgetLedger


BATCH = "test-batch"
PAYLOAD_SHA = hashlib.sha256(b"synthetic request").hexdigest()
CAP = 30_000_000
RESERVE = 2_230_000
MAX_USAGE = {"prompt_tokens": 1_048_576, "completion_tokens": 16_384, "total_tokens": 1_064_960}
EMPTY_USAGE = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "budget" / "ledger.sqlite3"


@pytest.fixture
def ledger(path):
    return BudgetLedger(path, BATCH, create=True)


def test_reaching_remaining_budget_stops_and_reopens_without_reset(path, ledger):
    for i in range(13):
        ledger.reserve(str(i), PAYLOAD_SHA)
        assert ledger.settle(str(i), MAX_USAGE) == 2_228_224

    reopened = BudgetLedger(path, BATCH)
    assert reopened.snapshot()["remaining_micro_cny"] == 1_033_088
    with pytest.raises(BudgetError) as exc:
        reopened.reserve("over-cap", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_INSUFFICIENT"

    snapshot = BudgetLedger(path, BATCH).snapshot()
    assert snapshot["physical_requests"] == 13
    assert snapshot["spent_micro_cny"] == 28_966_912
    assert snapshot["reserved_micro_cny"] == 0
    assert snapshot["stop_code"] == "BUDGET_INSUFFICIENT"


def test_two_independent_instances_cannot_reserve_together(path, ledger):
    ready = Barrier(2)

    def reserve(attempt_id):
        instance = BudgetLedger(path, BATCH)
        ready.wait(timeout=5)
        try:
            instance.reserve(attempt_id, PAYLOAD_SHA)
        except BudgetError as exc:
            return exc.code, instance, attempt_id
        return "reserved", instance, attempt_id

    with ThreadPoolExecutor(max_workers=2) as executor:
        contenders = list(executor.map(reserve, ("one", "two")))

    assert sorted(item[0] for item in contenders) == ["BUDGET_PENDING", "reserved"]
    snapshot = BudgetLedger(path, BATCH).snapshot()
    assert snapshot["physical_requests"] == 1
    assert snapshot["reserved_micro_cny"] == RESERVE
    assert snapshot["stopped"] is False
    assert snapshot["attempts"][0]["status"] == "pending"
    assert snapshot["attempts"][0]["payload_sha256"] == PAYLOAD_SHA
    _, winner, attempt_id = next(item for item in contenders if item[0] == "reserved")
    assert winner.settle(attempt_id, EMPTY_USAGE) == 0
    assert ledger.snapshot()["reserved_micro_cny"] == 0


@pytest.mark.parametrize(
    "usage",
    [
        None,
        {},
        {"prompt_tokens": 1, "completion_tokens": 0},
        dict(EMPTY_USAGE, prompt_tokens=True, total_tokens=1),
        dict(EMPTY_USAGE, completion_tokens=0.0),
        dict(EMPTY_USAGE, completion_tokens=-1, total_tokens=-1),
        dict(EMPTY_USAGE, prompt_tokens=1),
        dict(EMPTY_USAGE, prompt_tokens=1_048_577, total_tokens=1_048_577),
        dict(EMPTY_USAGE, completion_tokens=16_385, total_tokens=16_385),
    ],
)
def test_invalid_usage_keeps_reservation_and_stops(path, ledger, usage):
    ledger.reserve("attempt", PAYLOAD_SHA)
    with pytest.raises(BudgetError) as exc:
        ledger.settle("attempt", usage)
    assert exc.value.code == "BUDGET_INVALID_USAGE"

    reopened = BudgetLedger(path, BATCH)
    snapshot = reopened.snapshot()
    assert snapshot["spent_micro_cny"] == 0
    assert snapshot["reserved_micro_cny"] == RESERVE
    assert snapshot["stop_code"] == "BUDGET_INVALID_USAGE"
    assert snapshot["attempts"][0]["status"] == "unknown"
    with pytest.raises(BudgetError) as exc:
        reopened.reserve("another", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_STOPPED"


def test_timeout_and_later_stop_retain_first_stop_and_attempt(path, ledger):
    ledger.reserve("attempt", PAYLOAD_SHA)
    ledger.fail("attempt", "MODEL_TIMEOUT")
    reopened = BudgetLedger(path, BATCH)
    reopened.stop("MANUAL_STOP")

    snapshot = reopened.snapshot()
    assert snapshot["stop_code"] == "MODEL_TIMEOUT"
    assert snapshot["reserved_micro_cny"] == RESERVE
    assert snapshot["attempts"][0]["status"] == "unknown"
    assert snapshot["attempts"][0]["code"] == "MODEL_TIMEOUT"
    with pytest.raises(BudgetError):
        ledger.settle("attempt", EMPTY_USAGE)
    assert ledger.snapshot() == snapshot


@pytest.mark.parametrize("recovery", ["reopen", "reserve", "snapshot"])
def test_abrupt_exit_retains_reservation_and_permanently_stops(path, ledger, recovery):
    program = """
import os
import sys
from fde_product.w06.budget import BudgetLedger
ledger = BudgetLedger(sys.argv[1], sys.argv[2])
ledger.reserve("crashed", sys.argv[3])
os._exit(0)
"""
    subprocess.run(
        [sys.executable, "-B", "-c", program, str(path), BATCH, PAYLOAD_SHA],
        check=True,
        timeout=10,
    )
    if recovery == "reopen":
        ledger = BudgetLedger(path, BATCH)
    elif recovery == "reserve":
        with pytest.raises(BudgetError) as exc:
            ledger.reserve("attempt-before-reopen", PAYLOAD_SHA)
        assert exc.value.code == "BUDGET_STOPPED"
    snapshot = ledger.snapshot()
    assert snapshot["physical_requests"] == 1
    assert snapshot["reserved_micro_cny"] == RESERVE
    assert snapshot["stop_code"] == "BUDGET_INTERRUPTED"
    assert snapshot["attempts"][0]["status"] == "unknown"
    with pytest.raises(BudgetError) as exc:
        ledger.reserve("later", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_STOPPED"


def test_manual_stop_during_live_attempt_retains_reservation(path, ledger):
    ledger.reserve("in-flight", PAYLOAD_SHA)
    monitor = BudgetLedger(path, BATCH)
    monitor.stop("MANUAL_STOP")
    with pytest.raises(BudgetError) as exc:
        ledger.settle("in-flight", EMPTY_USAGE)
    assert exc.value.code == "BUDGET_STOPPED"
    snapshot = BudgetLedger(path, BATCH).snapshot()
    assert snapshot["reserved_micro_cny"] == RESERVE
    assert snapshot["stop_code"] == "MANUAL_STOP"
    assert snapshot["attempts"][0]["status"] == "unknown"


def test_closing_an_instance_without_a_request_has_no_effect(path, ledger):
    other = BudgetLedger(path, BATCH)
    ledger.close()
    ledger.close()
    with pytest.raises(BudgetError) as exc:
        ledger.snapshot()
    assert exc.value.code == "BUDGET_CLOSED"
    other.reserve("next", PAYLOAD_SHA)
    assert other.settle("next", EMPTY_USAGE) == 0


def test_closing_an_instance_with_an_unresolved_request_stops(path, ledger):
    ledger.reserve("in-flight", PAYLOAD_SHA)
    ledger.close()
    ledger.close()
    snapshot = BudgetLedger(path, BATCH).snapshot()
    assert snapshot["stop_code"] == "BUDGET_INTERRUPTED"
    assert snapshot["reserved_micro_cny"] == RESERVE


def test_reopening_preserves_physical_request_limit(path, ledger):
    for i in range(60):
        ledger.reserve(str(i), PAYLOAD_SHA)
        ledger.settle(str(i), EMPTY_USAGE)

    reopened = BudgetLedger(path, BATCH)
    assert reopened.snapshot()["physical_requests"] == 60
    with pytest.raises(BudgetError) as exc:
        reopened.reserve("over-limit", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_REQUEST_LIMIT"
    assert BudgetLedger(path, BATCH).snapshot()["stop_code"] == "BUDGET_REQUEST_LIMIT"


def test_duplicate_settlement_cannot_charge_twice(ledger):
    usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    ledger.reserve("one", PAYLOAD_SHA)
    assert ledger.settle("one", usage) == 38
    with pytest.raises(BudgetError) as exc:
        ledger.settle("one", usage)
    assert exc.value.code == "BUDGET_ATTEMPT_STATE"

    with pytest.raises(BudgetError) as exc:
        ledger.reserve("one", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_DUPLICATE_ATTEMPT"
    snapshot = ledger.snapshot()
    assert snapshot["physical_requests"] == 1
    assert snapshot["spent_micro_cny"] == 38
    assert snapshot["reserved_micro_cny"] == 0
    assert snapshot["remaining_micro_cny"] == CAP - 38


@pytest.mark.parametrize(
    "column",
    [
        "schema_version",
        "cap_micro_cny",
        "reserve_micro_cny",
        "max_physical_requests",
        "prompt_token_micro_cny",
        "completion_token_micro_cny",
        "max_prompt_tokens",
        "max_completion_tokens",
    ],
)
def test_reopen_and_existing_instance_refuse_tampered_metadata(path, ledger, column):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute(f"UPDATE metadata SET {column} = {column} + 1")

    for run in (lambda: BudgetLedger(path, BATCH), ledger.snapshot):
        with pytest.raises(BudgetError) as exc:
            run()
        assert exc.value.code == "BUDGET_METADATA_MISMATCH"


def test_create_cannot_overwrite_a_prior_batch_or_reopen_as_another(path, ledger):
    ledger.stop("MANUAL_STOP")
    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH, create=True)
    assert exc.value.code == "BUDGET_EXISTS"
    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH + "-wrong")
    assert exc.value.code == "BUDGET_METADATA_MISMATCH"
    assert ledger.snapshot()["stop_code"] == "MANUAL_STOP"


def test_path_permissions_and_symlinks(path, ledger):
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.with_name(path.name + ".request.lock").stat().st_mode) == 0o600
    file_link = path.with_name("file-link")
    file_link.symlink_to(path)
    dir_link = path.parent.with_name("dir-link")
    dir_link.symlink_to(path.parent, target_is_directory=True)
    for link in (file_link, dir_link / path.name):
        with pytest.raises(BudgetError) as exc:
            BudgetLedger(link, BATCH)
        assert exc.value.code == "BUDGET_UNSAFE_PATH"

    path.chmod(0o644)
    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH)
    assert exc.value.code == "BUDGET_UNSAFE_PATH"


def test_existing_instance_rejects_an_ancestor_replaced_by_a_symlink(path, ledger):
    ancestor = path.parent.parent
    moved = ancestor.with_name(ancestor.name + "-moved")
    ancestor.rename(moved)
    ancestor.symlink_to(moved, target_is_directory=True)
    try:
        with pytest.raises(BudgetError) as exc:
            ledger.reserve("attempt", PAYLOAD_SHA)
        assert exc.value.code == "BUDGET_UNSAFE_PATH"
    finally:
        ancestor.unlink()
        moved.rename(ancestor)
    assert ledger.snapshot()["physical_requests"] == 0


def test_sqlite_sidecar_symlink_is_rejected(path, ledger):
    target = path.with_name("target")
    target.write_bytes(b"untouched")
    path.with_name(path.name + "-journal").symlink_to(target)
    with pytest.raises(BudgetError) as exc:
        ledger.reserve("one", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_UNSAFE_PATH"
    assert target.read_bytes() == b"untouched"


def test_tampered_cost_cannot_restore_allowance(path, ledger):
    for i in range(13):
        ledger.reserve(str(i), PAYLOAD_SHA)
        ledger.settle(str(i), MAX_USAGE)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("UPDATE attempts SET cost_micro_cny = 0 WHERE seq = 1")

    for run in (
        lambda: BudgetLedger(path, BATCH),
        ledger.snapshot,
        lambda: ledger.reserve("another", PAYLOAD_SHA),
        lambda: ledger.settle("0", EMPTY_USAGE),
        lambda: ledger.fail("0", "MODEL_TIMEOUT"),
        lambda: ledger.stop("MANUAL_STOP"),
    ):
        with pytest.raises(BudgetError) as exc:
            run()
        assert exc.value.code == "BUDGET_CORRUPT"

    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT COUNT(*) FROM attempts").fetchone() == (13,)
        assert con.execute("SELECT stop_code FROM metadata").fetchone() == (None,)
        assert con.execute("SELECT cost_micro_cny, prompt_tokens FROM attempts WHERE seq = 1").fetchone() == (
            0, MAX_USAGE["prompt_tokens"],
        )


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE attempts SET seq = 2",
        "UPDATE attempts SET attempt_id = ''",
        "UPDATE attempts SET payload_sha256 = 'bad hash'",
        "UPDATE attempts SET payload_sha256 = CAST(x'80' AS TEXT)",
        "UPDATE attempts SET status = 'unexpected'",
        "UPDATE attempts SET cost_micro_cny = 'zero'",
        "UPDATE attempts SET total_tokens = 1",
        "UPDATE attempts SET prompt_tokens = 1048577, total_tokens = 1048577, cost_micro_cny = 2097154",
        "UPDATE attempts SET status = 'unknown', code = 'UNKNOWN', cost_micro_cny = NULL, "
        "prompt_tokens = NULL, completion_tokens = NULL, total_tokens = NULL",
        "UPDATE attempts SET status = 'pending'",
        "UPDATE attempts SET code = 'BAD_STATE'",
    ],
)
def test_persisted_attempt_shape_is_validated(path, ledger, mutation):
    ledger.reserve("first", PAYLOAD_SHA)
    ledger.settle("first", EMPTY_USAGE)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("PRAGMA ignore_check_constraints = ON")
        con.execute(mutation)

    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH)
    assert exc.value.code == "BUDGET_CORRUPT"


def test_persisted_stopped_batch_cannot_have_pending_attempt(path, ledger):
    ledger.reserve("first", PAYLOAD_SHA)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("UPDATE metadata SET stop_code = 'MANUAL_STOP'")
        con.execute("INSERT INTO stop_event VALUES (1, 'MANUAL_STOP')")

    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH)
    assert exc.value.code == "BUDGET_CORRUPT"
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT status FROM attempts").fetchone() == ("pending",)


@pytest.mark.parametrize("altered_code", [None, "ALTERED_STOP"])
def test_persisted_stop_marker_cannot_be_erased_or_changed(path, ledger, altered_code):
    ledger.stop("MANUAL_STOP")
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("UPDATE metadata SET stop_code = ?", (altered_code,))

    for run in (
        lambda: BudgetLedger(path, BATCH),
        ledger.snapshot,
        lambda: ledger.reserve("another", PAYLOAD_SHA),
    ):
        with pytest.raises(BudgetError) as exc:
            run()
        assert exc.value.code == "BUDGET_CORRUPT"
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT stop_code FROM metadata").fetchone() == (altered_code,)
        assert con.execute("SELECT code FROM stop_event").fetchone() == ("MANUAL_STOP",)
        assert con.execute("SELECT COUNT(*) FROM attempts").fetchone() == (0,)


@pytest.mark.parametrize("mutation", ["DELETE FROM stop_event", "UPDATE stop_event SET code = 'ALTERED_STOP'"])
def test_persisted_stop_event_cannot_be_erased_or_changed(path, ledger, mutation):
    ledger.stop("MANUAL_STOP")
    ledger.stop("SECOND_STOP")
    with closing(sqlite3.connect(path)) as con, con:
        assert con.execute("SELECT code FROM stop_event").fetchall() == [("MANUAL_STOP",)]
        con.execute(mutation)

    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH)
    assert exc.value.code == "BUDGET_CORRUPT"


@pytest.mark.parametrize("state", ["settled", "pending", "unknown"])
@pytest.mark.parametrize("settled_prefix", [0, 12])
def test_persisted_last_attempt_cannot_disappear(path, ledger, state, settled_prefix):
    for i in range(settled_prefix):
        ledger.reserve(str(i), PAYLOAD_SHA)
        ledger.settle(str(i), MAX_USAGE)
    ledger.reserve("last", PAYLOAD_SHA)
    if state == "settled":
        ledger.settle("last", MAX_USAGE)
    elif state == "unknown":
        ledger.fail("last", "MODEL_TIMEOUT")
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("DELETE FROM attempts WHERE attempt_id = 'last'")

    for run in (
        lambda: BudgetLedger(path, BATCH),
        ledger.snapshot,
        lambda: ledger.reserve("another", PAYLOAD_SHA),
    ):
        with pytest.raises(BudgetError) as exc:
            run()
        assert exc.value.code == "BUDGET_CORRUPT"
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT COUNT(*) FROM attempts").fetchone() == (settled_prefix,)
        assert con.execute("SELECT physical_requests FROM metadata").fetchone() == (settled_prefix + 1,)


@pytest.mark.parametrize("altered_count", [0, 2, -1, 1.5, "wrong"])
def test_persisted_request_counter_cannot_change_independently(path, ledger, altered_count):
    ledger.reserve("attempt", PAYLOAD_SHA)
    ledger.settle("attempt", EMPTY_USAGE)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("UPDATE metadata SET physical_requests = ?", (altered_count,))

    with pytest.raises(BudgetError) as exc:
        ledger.snapshot()
    assert exc.value.code == "BUDGET_CORRUPT"


def test_request_row_rolls_back_when_its_counter_cannot_be_updated(path, ledger):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("""
            CREATE TRIGGER fail_counter_update
            BEFORE UPDATE OF physical_requests ON metadata
            BEGIN SELECT RAISE(ABORT, 'simulated counter write failure'); END
        """)
    with pytest.raises(BudgetError) as exc:
        ledger.reserve("failed", PAYLOAD_SHA)
    assert exc.value.code == "BUDGET_STORAGE_ERROR"
    assert ledger.snapshot()["physical_requests"] == 0

    with closing(sqlite3.connect(path)) as con, con:
        con.execute("DROP TRIGGER fail_counter_update")
    ledger.reserve("next", PAYLOAD_SHA)
    ledger.settle("next", EMPTY_USAGE)
    assert ledger.snapshot()["physical_requests"] == 1


@pytest.mark.parametrize(
    ("count", "usage", "add_pending"),
    [(61, EMPTY_USAGE, False), (14, MAX_USAGE, False), (13, MAX_USAGE, True)],
)
def test_persisted_attempts_respect_aggregate_limits(path, ledger, count, usage, add_pending):
    prompt, completion, total = (usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
    cost = prompt * 2 + completion * 8
    with closing(sqlite3.connect(path)) as con, con:
        con.executemany(
            """INSERT INTO attempts (attempt_id, payload_sha256, status, cost_micro_cny, prompt_tokens,
               completion_tokens, total_tokens) VALUES (?, ?, 'settled', ?, ?, ?, ?)""",
            ((str(i), PAYLOAD_SHA, cost, prompt, completion, total) for i in range(count)),
        )
        if add_pending:
            con.execute(
                "INSERT INTO attempts(attempt_id, payload_sha256, status) VALUES (?, ?, 'pending')",
                ("pending", PAYLOAD_SHA),
            )
        con.execute("UPDATE metadata SET physical_requests = ?", (count + int(add_pending),))
    with pytest.raises(BudgetError) as exc:
        BudgetLedger(path, BATCH)
    assert exc.value.code == "BUDGET_CORRUPT"
