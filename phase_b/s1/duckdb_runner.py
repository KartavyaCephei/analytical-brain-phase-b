"""Read-only DuckDB runner: runs the loader's T-SQL checks on a local DuckDB copy of a warehouse.

Same public interface as `FabricReadOnlyRunner` (dialect "tsql"). Only scripts and tests import
this module; `duckdb` is a dev dependency and is imported lazily, so the main package never
needs it.

Layers:
1. The T-SQL guard `assert_single_select` runs BEFORE anything else (one SELECT, no DML/DDL,
   denylist of server procedures).
2. The text is translated T-SQL -> DuckDB with sqlglot.
3. The file is opened `read_only=True`; DuckDB itself refuses any write.
4. DuckDB has no statement timeout: a timer calls `interrupt()`; the interruption is the same
   `statement_timeout` refusal as on the other runners.

Threads: one read-only database connection (`_conn`) is opened once; each statement runs on its own
`cursor()` of it (a DuckDB connection is not shared between threads; the timer interrupts only that
statement's cursor). The statement counter is thread-safe.

A DuckDB failure becomes a `DuckDbError`, a `FabricError` with code `warehouse_query_failed`
(see the class), so the loader treats it exactly as it treats a Fabric failure.
"""
from __future__ import annotations

import threading
from pathlib import Path

import sqlglot

from phase_b.config import LIMITS
from phase_b.s1.errors import ReadOnlyViolation
from phase_b.s1.fabric_runner import FabricError, StatementBudget, type_probe_sql
from phase_b.s1.runner import LoaderBudgetExceeded, assert_single_select

# DuckDB error class -> the T-SQL SQLSTATE the loader already treats as "names objects only"
_SCHEMA_STATE = {"BinderException": "42S22", "CatalogException": "42S02",
                 "ParserException": "42000"}

_NUMERIC = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
            "UINTEGER", "UBIGINT", "UHUGEINT", "FLOAT", "DOUBLE", "DECIMAL", "REAL")
_DATETIME = ("DATE", "TIME", "TIMESTAMP", "INTERVAL")


def category_of(type_code: object) -> str:
    """Category letter (N, S, D, B, U) of a DuckDB result type, as `fabric_runner.category_of`."""
    name = str(type_code).upper().split("(")[0].strip()
    if name in _NUMERIC:
        return "N"
    if name in ("VARCHAR", "STRING", "TEXT", "CHAR", "BPCHAR", "UUID"):
        return "S"
    if name in ("BOOLEAN", "BOOL"):
        return "B"
    if name.startswith(_DATETIME):
        return "D"
    return "U"


class DuckDbError(FabricError):
    """A DuckDB failure. The code is `warehouse_query_failed` (or `warehouse_connect_failed`) so that
    the loader's existing handling of a failed warehouse statement applies unchanged. The message
    is kept only for schema errors (binder, catalog, parser); it names objects, not values."""


class DuckDbReadOnlyRunner:
    """Runs SELECT statements only, on a DuckDB file opened read-only; refuses everything else.
    Thread-safe: each statement has its own cursor of the one read-only connection.

    `budget` = maximum number of statements; one more raises LoaderBudgetExceeded.
    `statements` = statements run so far. `log` = the T-SQL text of each.
    """

    dialect = "tsql"

    def __init__(self, path: str | Path, budget: int, timeout_seconds: int | None = None):
        self._path = str(path)
        self.budget = budget
        self.timeout_seconds = timeout_seconds or LIMITS.per_query_timeout_seconds
        self._count = StatementBudget()
        self._lock = threading.Lock()
        self.connections_opened = 0
        self._conn = None

    @property
    def statements(self) -> int:
        return self._count.statements

    @statements.setter
    def statements(self, value: int) -> None:
        with self._count.lock:
            self._count.statements = value

    @property
    def log(self) -> list[str]:
        return self._count.log

    @property
    def timeouts_used(self) -> set[int]:
        return self._count.timeouts_used

    def _connection(self):
        with self._lock:
            if self._conn is None:
                import duckdb   # lazy: the main package does not need duckdb
                try:
                    self._conn = duckdb.connect(self._path, read_only=True)
                except duckdb.Error as e:
                    raise DuckDbError("warehouse_connect_failed",
                                      {"error_class": type(e).__name__}) from None
                self.connections_opened += 1
            return self._conn.cursor()      # this statement's own connection to the database

    def close(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:   # closing must never hide the loader's own result
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def run(self, sql: str, params: tuple | list | None = None, *,
            budget: int | None = None, timeout_seconds: int | None = None) -> list[tuple]:
        return self._execute(sql, params, budget, timeout_seconds)[0]

    def run_described(self, sql: str, params: tuple | list | None = None, *,
                      budget: int | None = None, timeout_seconds: int | None = None
                      ) -> tuple[list[tuple], list[str]]:
        """Like `run`, and also the result column names (for the proof runner)."""
        rows, description = self._execute(sql, params, budget, timeout_seconds)
        return rows, [str(col[0]) for col in description or ()]

    def type_categories(self, probes: list[tuple[str, str]], *, budget: int | None = None,
                        timeout_seconds: int | None = None) -> list[str]:
        """Type category (N, S, D, B, U) of each (quoted table, expression); one statement."""
        _, description = self._execute(type_probe_sql(probes), None, budget, timeout_seconds)
        return [category_of(col[1]) for col in description or ()]

    def _execute(self, sql: str, params, budget: int | None, timeout_seconds: int | None):
        assert_single_select(sql, dialect="tsql")          # before anything runs
        effective = self.budget if budget is None else min(self.budget, budget)
        timeout = self.timeout_seconds if timeout_seconds is None \
            else min(self.timeout_seconds, timeout_seconds)
        self._count.reserve(effective)
        self._count.commit(sql, timeout)
        try:
            duck_sql = sqlglot.transpile(sql, read="tsql", write="duckdb")[0]
        except sqlglot.errors.SqlglotError:
            raise ReadOnlyViolation("sql_parse_failed",
                                    {"reason": "the statement does not translate"}) from None
        import duckdb
        conn = self._connection()
        timed_out = threading.Event()

        def _stop() -> None:
            timed_out.set()
            conn.interrupt()

        timer = threading.Timer(timeout, _stop)
        timer.daemon = True
        timer.start()
        try:
            cursor = conn.execute(duck_sql, list(params) if params else None)
            description = cursor.description
            rows = [tuple(r) for r in cursor.fetchall()] if description is not None else []
            return rows, description
        except duckdb.Error as e:
            if timed_out.is_set() or isinstance(e, duckdb.InterruptException):
                raise ReadOnlyViolation("statement_timeout", {"seconds": timeout}) from None
            name = type(e).__name__
            detail = {"error_class": name, "sqlstate": _SCHEMA_STATE.get(name)}
            if name in _SCHEMA_STATE:
                detail["message"] = " ".join(str(e).split())[:300]
            raise DuckDbError("warehouse_query_failed", detail) from None
        finally:
            timer.cancel()
            try:
                conn.close()                                # this statement's cursor only
            except Exception:   # closing must never hide the statement's own result
                pass
