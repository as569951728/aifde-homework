"""Durable per-batch accounting for controlled W06 model requests."""

import fcntl
import os
import re
import sqlite3
import stat
from collections.abc import Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from threading import RLock


CAP_MICRO_CNY = None
MAX_PHYSICAL_REQUESTS = 60
PROMPT_TOKEN_MICRO_CNY = 2
COMPLETION_TOKEN_MICRO_CNY = 8
MAX_PROMPT_TOKENS = 1_048_576
MAX_COMPLETION_TOKENS = 65_536
RESERVE_MICRO_CNY = (MAX_PROMPT_TOKENS * PROMPT_TOKEN_MICRO_CNY
                     + MAX_COMPLETION_TOKENS * COMPLETION_TOKEN_MICRO_CNY)

_FIXED_METADATA = (
    3,
    CAP_MICRO_CNY,
    RESERVE_MICRO_CNY,
    MAX_PHYSICAL_REQUESTS,
    PROMPT_TOKEN_MICRO_CNY,
    COMPLETION_TOKEN_MICRO_CNY,
    MAX_PROMPT_TOKENS,
    MAX_COMPLETION_TOKENS,
)
_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")
_PAYLOAD_SHA256 = re.compile(r"[0-9a-f]{64}")
_METADATA_SCHEMA = """
CREATE TABLE metadata (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    batch_id TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    cap_micro_cny INTEGER,
    reserve_micro_cny INTEGER NOT NULL,
    max_physical_requests INTEGER NOT NULL,
    prompt_token_micro_cny INTEGER NOT NULL,
    completion_token_micro_cny INTEGER NOT NULL,
    max_prompt_tokens INTEGER NOT NULL,
    max_completion_tokens INTEGER NOT NULL,
    physical_requests INTEGER NOT NULL,
    stop_code TEXT
)
"""
_STOP_EVENT_SCHEMA = """
CREATE TABLE stop_event (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    code TEXT NOT NULL
)
"""
_ATTEMPTS_SCHEMA = """
CREATE TABLE attempts (
    seq INTEGER PRIMARY KEY,
    attempt_id TEXT NOT NULL UNIQUE,
    payload_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'settled', 'unknown')),
    cost_micro_cny INTEGER,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    code TEXT,
    CHECK (
        (status = 'settled' AND cost_micro_cny IS NOT NULL
         AND prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL AND total_tokens IS NOT NULL)
        OR (status != 'settled' AND cost_micro_cny IS NULL
            AND prompt_tokens IS NULL AND completion_tokens IS NULL AND total_tokens IS NULL)
    ),
    CHECK ((status = 'unknown') = (code IS NOT NULL))
)
"""


class BudgetError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _check_path(path, *, directory=False, mode=None):
    info = path.lstat()
    is_expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not is_expected_type(info.st_mode):
        raise BudgetError("BUDGET_UNSAFE_PATH")
    if mode is not None and (stat.S_IMODE(info.st_mode) != mode or info.st_uid != os.geteuid()):
        raise BudgetError("BUDGET_UNSAFE_PATH")
    if not directory and info.st_nlink != 1:
        raise BudgetError("BUDGET_UNSAFE_PATH")


def _usage_tokens(usage):
    if isinstance(usage, Mapping):
        prompt, completion, total = (usage.get(field) for field in _USAGE_FIELDS)
        if (
            all(type(value) is int and value >= 0 for value in (prompt, completion, total))
            and total == prompt + completion
            and prompt <= MAX_PROMPT_TOKENS
            and completion <= MAX_COMPLETION_TOKENS
        ):
            return prompt, completion, total
    return None


def _usage_cost(tokens):
    prompt, completion, _ = tokens
    return prompt * PROMPT_TOKEN_MICRO_CNY + completion * COMPLETION_TOKEN_MICRO_CNY


def _read_state(con, sql, params=()):
    try:
        return con.execute(sql, params).fetchall()
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_ERROR:
            raise BudgetError("BUDGET_CORRUPT") from exc
        raise


class BudgetLedger:
    """An attempt's reserving instance owns its active lock through settlement."""

    def __init__(self, path, batch_id, *, create=False):
        if not isinstance(batch_id, str) or not batch_id:
            raise BudgetError("BUDGET_INVALID_BATCH")
        self.path = Path(path).absolute()
        self.batch_id = batch_id
        self._lock_path = self.path.with_name(self.path.name + ".request.lock")
        self._active = None
        self._closed = False
        self._guard = RLock()

        self._prepare_paths(create)
        with self._transaction(create=create) as (con, stop_code, attempts):
            if create:
                con.execute(_METADATA_SCHEMA)
                con.execute(_STOP_EVENT_SCHEMA)
                con.execute(_ATTEMPTS_SCHEMA)
                con.execute("CREATE UNIQUE INDEX one_pending ON attempts(status) WHERE status = 'pending'")
                con.execute("INSERT INTO metadata VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)",
                            (self.batch_id, *_FIXED_METADATA))
            elif stop_code is None:
                self._recover_interrupted(con, attempts)

    def _prepare_paths(self, create):
        try:
            self._check_directories(create=create)
            if create:
                try:
                    _check_path(self.path, mode=0o600)
                except FileNotFoundError:
                    pass
                else:
                    raise BudgetError("BUDGET_EXISTS")
                self._create_private_file(self._lock_path, allow_existing=True)
                self._create_private_file(self.path)
            _check_path(self.path, mode=0o600)
            _check_path(self._lock_path, mode=0o600)
        except FileNotFoundError as exc:
            raise BudgetError("BUDGET_MISSING") from exc
        except OSError as exc:
            raise BudgetError("BUDGET_UNSAFE_PATH") from exc

    def _check_directories(self, *, create=False):
        for directory in reversed(self.path.parents):
            mode = 0o700 if directory == self.path.parent else None
            try:
                _check_path(directory, directory=True, mode=mode)
            except FileNotFoundError:
                if not create:
                    raise
                directory.mkdir(mode=0o700, exist_ok=True)
                _check_path(directory, directory=True, mode=mode)

    @staticmethod
    def _create_private_file(path, *, allow_existing=False):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError as exc:
            _check_path(path, mode=0o600)
            if not allow_existing:
                raise BudgetError("BUDGET_EXISTS") from exc
            return
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)

    @contextmanager
    def _transaction(self, *, create=False):
        if self._closed:
            raise BudgetError("BUDGET_CLOSED")
        try:
            self._check_directories()
            _check_path(self.path, mode=0o600)
            _check_path(self._lock_path, mode=0o600)
            for suffix in ("-journal", "-wal", "-shm"):
                try:
                    _check_path(self.path.with_name(self.path.name + suffix), mode=0o600)
                except FileNotFoundError:
                    pass

            with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as con, con:
                con.row_factory = sqlite3.Row
                con.text_factory = lambda raw: raw.decode("utf-8")
                con.execute("PRAGMA trusted_schema = OFF")
                con.execute("PRAGMA synchronous = FULL")
                con.execute("PRAGMA fullfsync = ON")
                con.execute("BEGIN IMMEDIATE")
                stop_code, request_count = (None, 0) if create else self._read_metadata(con)
                attempts = [] if create else self._verified_attempts(con, stop_code, request_count)
                yield con, stop_code, attempts
        except FileNotFoundError as exc:
            raise BudgetError("BUDGET_MISSING") from exc
        except OSError as exc:
            raise BudgetError("BUDGET_UNSAFE_PATH") from exc
        except UnicodeDecodeError as exc:
            raise BudgetError("BUDGET_CORRUPT") from exc
        except sqlite3.Error as exc:
            error_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if error_code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise BudgetError("BUDGET_CORRUPT") from exc
            raise BudgetError("BUDGET_STORAGE_ERROR") from exc

    def _read_metadata(self, con):
        rows = _read_state(
            con,
            """SELECT id, batch_id, schema_version, cap_micro_cny, reserve_micro_cny,
                      max_physical_requests, prompt_token_micro_cny, completion_token_micro_cny,
                      max_prompt_tokens, max_completion_tokens, physical_requests, stop_code
               FROM metadata LIMIT 2""",
        )
        if len(rows) != 1:
            raise BudgetError("BUDGET_METADATA_MISMATCH")
        row = rows[0]
        expected = (1, self.batch_id, *_FIXED_METADATA)
        fixed = tuple(row)[:-2]
        if fixed != expected or any(type(a) is not type(b) for a, b in zip(fixed, expected)):
            raise BudgetError("BUDGET_METADATA_MISMATCH")
        request_count = row["physical_requests"]
        if type(request_count) is not int or not 0 <= request_count <= MAX_PHYSICAL_REQUESTS:
            raise BudgetError("BUDGET_CORRUPT")
        code = row["stop_code"]
        if code is not None and (not isinstance(code, str) or not code):
            raise BudgetError("BUDGET_CORRUPT")
        events = _read_state(con, "SELECT id, code FROM stop_event LIMIT 2")
        expected_events = [] if code is None else [(1, code)]
        if [tuple(event) for event in events] != expected_events or any(type(event["id"]) is not int for event in events):
            raise BudgetError("BUDGET_CORRUPT")
        return code, request_count

    @staticmethod
    def _verified_attempts(con, stop_code, request_count):
        rows = _read_state(
            con,
            """SELECT seq, attempt_id, payload_sha256, status, cost_micro_cny,
                      prompt_tokens, completion_tokens, total_tokens, code
               FROM attempts ORDER BY seq LIMIT ?""",
            (MAX_PHYSICAL_REQUESTS + 1,),
        )
        if len(rows) != request_count:
            raise BudgetError("BUDGET_CORRUPT")

        attempt_ids = set()
        for seq, row in enumerate(rows, 1):
            attempt_id = row["attempt_id"]
            sha256 = row["payload_sha256"]
            if (
                type(row["seq"]) is not int
                or row["seq"] != seq
                or not isinstance(attempt_id, str)
                or not attempt_id
                or attempt_id in attempt_ids
                or not isinstance(sha256, str)
                or not _PAYLOAD_SHA256.fullmatch(sha256)
            ):
                raise BudgetError("BUDGET_CORRUPT")
            attempt_ids.add(attempt_id)

            if row["status"] == "settled":
                tokens = _usage_tokens(dict(row))
                cost = row["cost_micro_cny"]
                if (
                    tokens is None
                    or type(cost) is not int
                    or cost != _usage_cost(tokens)
                    or cost > RESERVE_MICRO_CNY
                    or row["code"] is not None
                ):
                    raise BudgetError("BUDGET_CORRUPT")
            elif (
                seq != len(rows)
                or row["status"] != ("unknown" if stop_code is not None else "pending")
                or row["code"] != stop_code
                or row["cost_micro_cny"] is not None
                or any(row[field] is not None for field in _USAGE_FIELDS)
            ):
                raise BudgetError("BUDGET_CORRUPT")

        return rows

    def _try_lock_attempt(self):
        handle = open(self._lock_path, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW))
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        except BaseException:
            handle.close()
            raise
        return handle

    @staticmethod
    def _set_stop(con, code):
        updated = con.execute("UPDATE metadata SET stop_code = ? WHERE stop_code IS NULL", (code,))
        if updated.rowcount != 1:
            raise BudgetError("BUDGET_CORRUPT")
        con.execute("INSERT INTO stop_event VALUES (1, ?)", (code,))
        con.execute("UPDATE attempts SET status = 'unknown', code = ? WHERE status = 'pending'", (code,))

    def _recover_interrupted(self, con, attempts):
        if not attempts or attempts[-1]["status"] != "pending":
            return False
        handle = self._try_lock_attempt()
        if handle is None:
            return False
        # An unlocked pending row survived its owner. A refund could cause overspend.
        with handle:
            self._set_stop(con, "BUDGET_INTERRUPTED")
        return True

    @staticmethod
    def _totals(attempts):
        spent = sum(row["cost_micro_cny"] for row in attempts if row["status"] == "settled")
        reserved = sum(RESERVE_MICRO_CNY for row in attempts if row["status"] != "settled")
        return len(attempts), spent, reserved

    def reserve(self, attempt_id, payload_sha256):
        if not isinstance(attempt_id, str) or not attempt_id:
            raise BudgetError("BUDGET_INVALID_ATTEMPT")
        if not isinstance(payload_sha256, str) or not _PAYLOAD_SHA256.fullmatch(payload_sha256):
            raise BudgetError("BUDGET_INVALID_PAYLOAD_HASH")
        rejection = None
        handle = None
        with self._guard:
            try:
                with self._transaction() as (con, stop_code, attempts):
                    if stop_code is not None:
                        raise BudgetError("BUDGET_STOPPED")
                    if self._recover_interrupted(con, attempts):
                        rejection = "BUDGET_STOPPED"
                    else:
                        count, spent, reserved = self._totals(attempts)
                        if reserved:
                            raise BudgetError("BUDGET_PENDING")
                        if any(row["attempt_id"] == attempt_id for row in attempts):
                            raise BudgetError("BUDGET_DUPLICATE_ATTEMPT")
                        if count >= MAX_PHYSICAL_REQUESTS:
                            rejection = "BUDGET_REQUEST_LIMIT"

                        if rejection is not None:
                            self._set_stop(con, rejection)
                        else:
                            handle = self._try_lock_attempt()
                            if handle is None:
                                raise BudgetError("BUDGET_PENDING")
                            inserted = con.execute(
                                "INSERT INTO attempts(attempt_id, payload_sha256, status) VALUES (?, ?, 'pending')",
                                (attempt_id, payload_sha256),
                            )
                            updated = con.execute("UPDATE metadata SET physical_requests = ? WHERE id = 1", (count + 1,))
                            if inserted.lastrowid != count + 1 or updated.rowcount != 1:
                                raise BudgetError("BUDGET_CORRUPT")
            except BaseException:
                if handle is not None:
                    handle.close()
                raise
            if rejection is not None:
                raise BudgetError(rejection)
            self._active = (attempt_id, handle)

    def settle(self, attempt_id, usage):
        tokens = _usage_tokens(usage)
        cost = None if tokens is None else _usage_cost(tokens)
        with self._guard:
            with self._transaction() as (con, stop_code, _):
                if stop_code is not None:
                    self._release_attempt()
                    raise BudgetError("BUDGET_STOPPED")
                if self._active is None or self._active[0] != attempt_id:
                    raise BudgetError("BUDGET_ATTEMPT_STATE")
                if cost is None or cost > RESERVE_MICRO_CNY:
                    self._set_stop(con, "BUDGET_INVALID_USAGE")
                else:
                    updated = con.execute(
                        """UPDATE attempts SET status = 'settled', cost_micro_cny = ?,
                           prompt_tokens = ?, completion_tokens = ?, total_tokens = ?
                           WHERE attempt_id = ? AND status = 'pending'""",
                        (cost, *tokens, attempt_id),
                    )
                    if updated.rowcount != 1:
                        raise BudgetError("BUDGET_ATTEMPT_STATE")
            self._release_attempt()
        if cost is None or cost > RESERVE_MICRO_CNY:
            raise BudgetError("BUDGET_INVALID_USAGE")
        return cost

    @staticmethod
    def _check_stop_code(code):
        if not isinstance(code, str) or not code:
            raise BudgetError("BUDGET_INVALID_STOP_CODE")

    def fail(self, attempt_id, code):
        self._check_stop_code(code)
        with self._guard:
            with self._transaction() as (con, stop_code, _):
                row = con.execute("SELECT status FROM attempts WHERE attempt_id = ?", (attempt_id,)).fetchone()
                if row is None or row["status"] == "settled":
                    raise BudgetError("BUDGET_ATTEMPT_STATE")
                if stop_code is None:
                    self._set_stop(con, code)
            self._release_attempt()

    def stop(self, code):
        self._check_stop_code(code)
        with self._guard:
            with self._transaction() as (con, stop_code, _):
                if stop_code is None:
                    self._set_stop(con, code)
            self._release_attempt()

    def _release_attempt(self):
        if self._active is not None:
            _, handle = self._active
            self._active = None
            handle.close()

    def close(self):
        """Release this instance, preserving any unresolved reservation."""
        with self._guard:
            if self._closed:
                return
            try:
                if self._active is not None:
                    self.stop("BUDGET_INTERRUPTED")
            finally:
                self._release_attempt()
                self._closed = True

    def snapshot(self):
        with self._guard, self._transaction() as (con, stop_code, rows):
            if stop_code is None and self._recover_interrupted(con, rows):
                stop_code = "BUDGET_INTERRUPTED"
                rows = self._verified_attempts(con, stop_code, len(rows))
            count, spent, reserved = self._totals(rows)
            attempts = []
            for row in rows:
                attempt = dict(row)
                attempt["reserved_micro_cny"] = 0 if row["status"] == "settled" else RESERVE_MICRO_CNY
                attempts.append(attempt)
            return {
                "batch_id": self.batch_id,
                "cap_micro_cny": CAP_MICRO_CNY,
                "reserve_micro_cny": RESERVE_MICRO_CNY,
                "max_physical_requests": MAX_PHYSICAL_REQUESTS,
                "physical_requests": count,
                "spent_micro_cny": spent,
                "reserved_micro_cny": reserved,
                "remaining_micro_cny": None,
                "stopped": stop_code is not None,
                "stop_code": stop_code,
                "attempts": attempts,
            }
