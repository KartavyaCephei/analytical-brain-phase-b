"""Thin read-only SQL runner for the loader checks. Replaced by the gateway in Step 3a.

Layers (each one alone is not enough):
1. AST check (sqlglot): exactly one SELECT / set operation; no DML, DDL, locks, INTO, SET;
   a denylist of dangerous functions.
2. The server: the session is `default_transaction_read_only=on` with a `statement_timeout`.
3. In production the login is a SELECT-only role (the fixtures create one).
"""
from __future__ import annotations

import re
from typing import Literal, Protocol

import psycopg
import sqlglot
from sqlglot import exp

from phase_b.config import LIMITS
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation

_PLACEHOLDER = re.compile(r"%s|%\(\w+\)s")
# explicit: a missing class is an import error, never a silent skip
_FORBIDDEN_NODES = (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Copy, exp.Set, exp.Use, exp.Lock)
_ROOTS = (exp.Select, exp.SetOperation, exp.Subquery)

# function names (lower case) refused by exact prefix or suffix; current_setting stays allowed
_FORBIDDEN_PREFIXES = (
    "pg_sleep", "pg_terminate_backend", "pg_cancel_backend", "pg_read_file",
    "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "pg_reload_conf", "pg_advisory",
    "pg_try_advisory", "set_config", "dblink", "lo_", "query_to_xml",
)
_FORBIDDEN_SUFFIXES = ("_to_xml",)
# T-SQL: server procedures and remote/ad-hoc row sources (EXEC and INTO are caught by the AST)
_TSQL_FORBIDDEN_PREFIXES = (
    "sp_", "xp_", "openrowset", "openquery", "opendatasource", "openxml", "fn_xe_", "fn_get_",
)
_DIALECT_PREFIXES = {"postgres": _FORBIDDEN_PREFIXES, "tsql": _TSQL_FORBIDDEN_PREFIXES}
_DIALECT_SUFFIXES = {"postgres": _FORBIDDEN_SUFFIXES, "tsql": ()}
_TSQL_PLACEHOLDER = re.compile(r"\?")


class LoaderBudgetExceeded(LoaderRefusal):
    def __init__(self, detail: dict | str | None = None):
        super().__init__("loader_budget_exceeded", detail)


def _function_names(tree: exp.Expression):
    for node in tree.find_all(exp.Func):
        name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
        yield str(name).lower()


def assert_single_select(sql: str, dialect: str = "postgres") -> None:
    """Raise ReadOnlyViolation unless `sql` is exactly one SELECT (checked on the sqlglot AST).

    `dialect` is "postgres" (default) or "tsql"; each has its own function denylist."""
    if dialect not in _DIALECT_PREFIXES:
        raise ValueError("unsupported dialect")
    placeholder = _TSQL_PLACEHOLDER if dialect == "tsql" else _PLACEHOLDER
    probe = placeholder.sub("NULL", sql)  # the executed text is never changed
    try:
        trees = [t for t in sqlglot.parse(probe, read=dialect) if t is not None]
    except sqlglot.errors.SqlglotError:
        raise ReadOnlyViolation("sql_parse_failed", {"reason": "the statement does not parse"}) \
            from None
    if len(trees) != 1:
        raise ReadOnlyViolation("not_read_only", {"reason": "exactly one statement is allowed"})
    tree = trees[0]
    if not isinstance(tree, _ROOTS):
        raise ReadOnlyViolation("not_read_only", {"statement": type(tree).__name__})
    bad = tree.find(*_FORBIDDEN_NODES)
    if bad is not None:
        raise ReadOnlyViolation("not_read_only", {"inside_select": type(bad).__name__})
    for name in _function_names(tree):
        if name.startswith(_DIALECT_PREFIXES[dialect]) \
                or name.endswith(_DIALECT_SUFFIXES[dialect]):
            raise ReadOnlyViolation("forbidden_function", {"function": name})


class SqlRunner(Protocol):
    """What the loader needs from a runner (Postgres `ReadOnlyRunner`, T-SQL `FabricReadOnlyRunner`).

    `type_categories` gives the type category letter (N, S, D, B, U, ...) of each
    (quoted table, expression); the runner implements it for its own dialect."""

    dialect: Literal["postgres", "tsql"]

    def run(self, sql: str, params: tuple | list | None = None, *,
            budget: int | None = None, timeout_seconds: int | None = None) -> list[tuple]: ...

    def type_categories(self, probes: list[tuple[str, str]], *, budget: int | None = None,
                        timeout_seconds: int | None = None) -> list[str]: ...

    def close(self) -> None: ...


class ReadOnlyRunner:
    """Runs one SELECT at a time; refuses everything else.

    `budget` = maximum number of statements; one more raises LoaderBudgetExceeded.
    `statements` = statements run so far. `log` = the SQL text of each. One connection is kept
    until `close()`. A call may pass a smaller `budget` or `timeout_seconds` (the runner itself
    is never changed by the caller).
    """

    dialect = "postgres"

    def __init__(self, dsn: str, budget: int, timeout_seconds: int | None = None):
        self._dsn = dsn
        self.budget = budget
        self.timeout_seconds = timeout_seconds or LIMITS.per_query_timeout_seconds
        self.statements = 0
        self.log: list[str] = []
        self.connections_opened = 0
        self.timeouts_used: set[int] = set()
        self._conn: psycopg.Connection | None = None
        self._conn_timeout: int | None = None

    def _connection(self, timeout: int) -> psycopg.Connection:
        if self._conn is not None and (self._conn.closed or self._conn_timeout != timeout):
            self.close()
        if self._conn is None:
            self._conn = psycopg.connect(
                self._dsn,
                options=f"-c default_transaction_read_only=on -c statement_timeout={timeout * 1000}",
            )
            self._conn_timeout = timeout
            self.connections_opened += 1
        return self._conn

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
        self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def type_categories(self, probes: list[tuple[str, str]], *, budget: int | None = None,
                        timeout_seconds: int | None = None) -> list[str]:
        """pg_type.typcategory of each (quoted table, expression); one statement."""
        inner = ", ".join(f"(SELECT {e} FROM {t} LIMIT 1) AS x{i}"
                          for i, (t, e) in enumerate(probes))
        outer = ", ".join(
            f"(SELECT typcategory::text FROM pg_type WHERE oid = pg_typeof(x{i})::oid)"
            for i in range(len(probes)))
        return list(self.run(f"SELECT {outer} FROM (SELECT {inner}) p",
                             budget=budget, timeout_seconds=timeout_seconds)[0])

    def run(self, sql: str, params: tuple | list | None = None, *,
            budget: int | None = None, timeout_seconds: int | None = None) -> list[tuple]:
        assert_single_select(sql)
        effective = self.budget if budget is None else min(self.budget, budget)
        if self.statements >= effective:
            raise LoaderBudgetExceeded({"budget": effective})
        timeout = self.timeout_seconds if timeout_seconds is None \
            else min(self.timeout_seconds, timeout_seconds)
        self.statements += 1
        self.log.append(sql)
        self.timeouts_used.add(timeout)
        conn = self._connection(timeout)
        try:
            return [tuple(r) for r in conn.execute(sql, params).fetchall()]
        except psycopg.errors.QueryCanceled:
            raise ReadOnlyViolation("statement_timeout", {"seconds": timeout}) from None
        except psycopg.errors.ReadOnlySqlTransaction:
            raise ReadOnlyViolation("read_only_violation",
                                    {"reason": "the server refused a write"}) from None
        finally:
            conn.rollback()
