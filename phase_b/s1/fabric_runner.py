"""Thin read-only Microsoft Fabric (T-SQL) runner for the loader checks. Same public interface
as `ReadOnlyRunner`; replaced by the gateway in Step 3a.

Layers (each one alone is not enough):
1. AST check (sqlglot, T-SQL): exactly one SELECT / WITH ... SELECT; no DML, DDL, EXEC, INTO;
   a denylist of server procedures and remote row sources (sp_*, xp_*, OPENROWSET, ...).
2. The session: ApplicationIntent=ReadOnly, Encrypt=yes, autocommit, a per-statement timeout.
3. In production the login is a read-only identity on the warehouse.

Secrets: settings come only from env vars `<PREFIX>_FABRIC_{HOST,DATABASE,USER,PASSWORD}`. The
password and the connection string never appear in a log, repr or exception message.
"""
from __future__ import annotations

import datetime
import decimal
import os
import re
from dataclasses import dataclass, field
from typing import Mapping

import pyodbc

from phase_b.config import LIMITS
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.runner import LoaderBudgetExceeded, assert_single_select

_FIELDS = ("HOST", "DATABASE", "USER", "PASSWORD")
_HOST_OK = re.compile(r"[A-Za-z0-9._-]{1,255}(,\d{1,5})?")
_DB_OK = re.compile(r"[A-Za-z0-9_ -]{1,128}")
_TIMEOUT_STATE = "HYT00"
_LOGIN_TIMEOUT_SECONDS = 15


# pyodbc cursor.description type codes (Python types) -> the same one-letter categories as
# pg_type.typcategory, so a join / shared-dimension type check reads the same on both dialects
_CATEGORY = (
    (bool, "B"), (int, "N"), (float, "N"), (decimal.Decimal, "N"), (str, "S"),
    (datetime.datetime, "D"), (datetime.date, "D"), (datetime.time, "D"),
    (bytes, "U"), (bytearray, "U"),
)


def category_of(type_code: object) -> str:
    """Category letter of a pyodbc type code; an unknown type gets its own name (never a match
    with a known category)."""
    for py_type, letter in _CATEGORY:
        if type_code is py_type:
            return letter
    return getattr(type_code, "__name__", str(type_code))


def type_probe_sql(probes: list[tuple[str, str]]) -> str:
    """One T-SQL SELECT with a zero-row column per (quoted table, expression). Only the result
    column types are read (cursor.description); no row is read."""
    parts = [f"(SELECT TOP 0 {e} AS v FROM {t}) p{i}" for i, (t, e) in enumerate(probes)]
    cols = ", ".join(f"p{i}.v AS x{i}" for i in range(len(probes)))
    return f"SELECT {cols} FROM " + " CROSS JOIN ".join(parts)


class FabricError(LoaderRefusal):
    """A Fabric failure. Codes: fabric_settings_missing, fabric_settings_invalid,
    fabric_connect_failed, fabric_query_failed. The detail never holds a secret."""


@dataclass(frozen=True)
class FabricSettings:
    host: str
    database: str
    user: str
    password: str = field(repr=False)

    def __str__(self) -> str:
        return f"FabricSettings(host={self.host}, database={self.database})"


def fabric_settings(prefix: str, env: Mapping[str, str] | None = None) -> FabricSettings:
    """Read `<prefix>_FABRIC_HOST/_DATABASE/_USER/_PASSWORD`. The caller passes the prefix."""
    env = os.environ if env is None else env
    names = {f: f"{prefix}_FABRIC_{f}" for f in _FIELDS}
    missing = [n for n in names.values() if not env.get(n)]
    if missing:
        raise FabricError("fabric_settings_missing", {"missing_variables": missing})
    s = FabricSettings(host=env[names["HOST"]], database=env[names["DATABASE"]],
                       user=env[names["USER"]], password=env[names["PASSWORD"]])
    bad = [names[f] for f, ok in (("HOST", _HOST_OK.fullmatch(s.host)),
                                  ("DATABASE", _DB_OK.fullmatch(s.database))) if not ok]
    if bad:   # names only, never the value
        raise FabricError("fabric_settings_invalid", {"invalid_variables": bad})
    return s


def _esc(value: str) -> str:
    return "{" + value.replace("}", "}}") + "}"


def build_connection_string(s: FabricSettings) -> str:
    """The ODBC connection string. Never log it or put it in a message."""
    return ";".join([
        "DRIVER={ODBC Driver 18 for SQL Server}",
        "SERVER=" + _esc(s.host),
        "DATABASE=" + _esc(s.database),
        "UID=" + _esc(s.user),
        "PWD=" + _esc(s.password),
        "Authentication=ActiveDirectoryPassword",
        "Encrypt=yes", "TrustServerCertificate=no", "ApplicationIntent=ReadOnly",
        "APP=CepheiPhaseBLoader",
    ])


class FabricReadOnlyRunner:
    """Runs one SELECT at a time; refuses everything else. Same interface as ReadOnlyRunner.

    `budget` = maximum number of statements; one more raises LoaderBudgetExceeded.
    `statements` = statements run so far. `log` = the SQL text of each. One connection is kept
    until `close()`. A call may pass a smaller `budget` or `timeout_seconds`.
    """

    dialect = "tsql"

    def __init__(self, settings: FabricSettings, budget: int, timeout_seconds: int | None = None):
        self._settings = settings
        self.budget = budget
        self.timeout_seconds = timeout_seconds or LIMITS.per_query_timeout_seconds
        self.statements = 0
        self.log: list[str] = []
        self.connections_opened = 0
        self.timeouts_used: set[int] = set()
        self._conn = None

    def _scrub(self, text: object) -> str:
        out = str(text)
        s = self._settings
        for secret in (build_connection_string(s), s.password, s.user, s.host):
            if secret:
                out = out.replace(secret, "<redacted>")
        out = re.sub(r"(?i)\b(pwd|password|uid)\s*=\s*(\{[^}]*\}|[^;\s]*)", r"\1=<redacted>", out)
        return " ".join(out.split())[:300]

    def _connection(self):
        if self._conn is None:
            try:
                self._conn = pyodbc.connect(build_connection_string(self._settings),
                                            timeout=_LOGIN_TIMEOUT_SECONDS, autocommit=True)
            except pyodbc.Error as e:
                state = e.args[0] if e.args and isinstance(e.args[0], str) else None
                raise FabricError("fabric_connect_failed",
                                  {"error_class": type(e).__name__, "sqlstate": state}) from None
            self.connections_opened += 1
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except pyodbc.Error:
                pass
        self._conn = None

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
        assert_single_select(sql, dialect="tsql")
        effective = self.budget if budget is None else min(self.budget, budget)
        if self.statements >= effective:
            raise LoaderBudgetExceeded({"budget": effective})
        timeout = self.timeout_seconds if timeout_seconds is None \
            else min(self.timeout_seconds, timeout_seconds)
        conn = self._connection()       # a failed sign-in sends nothing: not counted
        self.statements += 1
        self.log.append(sql)
        self.timeouts_used.add(timeout)
        conn.timeout = timeout          # the per-statement timeout, in seconds
        cursor = conn.cursor()
        try:
            cursor.execute(sql, *(params or ()))
            description = cursor.description
            if description is None:
                return [], None
            return [tuple(r) for r in cursor.fetchall()], description
        except pyodbc.Error as e:
            state = e.args[0] if e.args and isinstance(e.args[0], str) else None
            if state == _TIMEOUT_STATE:
                raise ReadOnlyViolation("statement_timeout", {"seconds": timeout}) from None
            raise FabricError("fabric_query_failed", {
                "error_class": type(e).__name__, "sqlstate": state,
                "message": self._scrub(e.args[1] if len(e.args) > 1 else ""),
            }) from None
        finally:
            cursor.close()
