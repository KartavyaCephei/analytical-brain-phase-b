"""Gateway guard (SEC-1). sqlglot only VALIDATES. The executed text is the input text plus a
row limit inserted as text; it is never regenerated from the AST (that renames functions).

Order: check() -> add_row_limit(). add_row_limit() re-checks its own output."""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.runner import (
    _FORBIDDEN_PREFIXES, _FORBIDDEN_SUFFIXES, _PLACEHOLDER, _TSQL_FORBIDDEN_PREFIXES,
    _TSQL_PLACEHOLDER, _function_names, assert_single_select,
)

_DIALECTS = ("postgres", "tsql")
# one list for both dialects: the union of both runner prefix lists, plus these
_PREFIXES = tuple(sorted(set(_FORBIDDEN_PREFIXES) | set(_TSQL_FORBIDDEN_PREFIXES)))
_PG_ALLOWED = frozenset({"pg_typeof"})   # every other pg_ function is refused (fail closed)
_EXACT = frozenset({"nextval", "setval", "pg_notify", "txid_current", "pg_logical_emit_message"})
_SET_OPS = (exp.SetOperation,)
_LIMITS = ("limit", "offset", "fetch")


class GatewayRefusal(LoaderRefusal):
    """The gateway refuses a statement. `code` is stable; `detail` is a dict."""


def _parse(sql: str, dialect: str) -> exp.Expression:
    placeholder = _TSQL_PLACEHOLDER if dialect == "tsql" else _PLACEHOLDER
    return sqlglot.parse_one(placeholder.sub("NULL", sql), read=dialect)


def check(sql: str, dialect: str) -> None:
    """Raise GatewayRefusal unless `sql` is one comment-free read-only SELECT."""
    if dialect not in _DIALECTS:
        raise ValueError("unsupported dialect")
    if not sql or not sql.strip():
        raise GatewayRefusal("empty_sql")
    # a text-appended limit could land inside a comment
    if "--" in sql or "/*" in sql:
        raise GatewayRefusal("comment_not_allowed")
    try:
        assert_single_select(sql, dialect)
    except ReadOnlyViolation as e:
        raise GatewayRefusal(e.code, e.detail) from None
    tree = _parse(sql, dialect)
    if tree.find(exp.NextValueFor) is not None:
        raise GatewayRefusal("forbidden_function", {"function": "next value for"})
    for name in _function_names(tree):
        if name in _EXACT or (name.startswith("pg_") and name not in _PG_ALLOWED) \
                or name.startswith(_PREFIXES) or name.endswith(_FORBIDDEN_SUFFIXES):
            raise GatewayRefusal("forbidden_function", {"function": name})


def _last_top_level_select(sql: str) -> int | None:
    """Index of the last SELECT keyword outside parentheses, strings and quoted names
    (from the POC gateway; adapted from NVIDIA auto-ontology, Apache-2.0)."""
    depth, i, n, found = 0, 0, len(sql), None
    while i < n:
        ch = sql[i]
        if ch == "'":
            i += 1
            while i < n and not (sql[i] == "'" and not (i + 1 < n and sql[i + 1] == "'")):
                i += 2 if sql[i] == "'" else 1
        elif ch == "[":
            while i < n and sql[i] != "]":
                i += 1
        elif ch == '"':
            i += 1
            while i < n and sql[i] != '"':
                i += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and sql[i:i + 6].lower() == "select":
            before = sql[i - 1] if i > 0 else ""
            after = sql[i + 6] if i + 6 < n else ""
            if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
                found = i
                i += 6
                continue
        i += 1
    return found


def _require_named_columns(tree: exp.Expression) -> None:
    first = tree
    while isinstance(first, (*_SET_OPS, exp.Subquery)):
        first = first.this
    if not isinstance(first, exp.Select) or not all(
            isinstance(e, (exp.Alias, exp.Column, exp.Star)) for e in first.expressions):
        raise GatewayRefusal("limit_not_applicable", {"reason": "unnamed column"})


def add_row_limit(sql: str, dialect: str, n: int) -> str:
    """Return `sql` with a row limit of `n` on the outermost query (text insertion only)."""
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ValueError("the row limit must be an int >= 1")
    check(sql, dialect)
    tree = _parse(sql, dialect)
    body = sql.strip().rstrip(";").rstrip()
    if isinstance(tree, _SET_OPS) and tree.args.get("order"):
        raise GatewayRefusal("set_operation_order_by")
    has_cte = tree.args.get("with_") is not None
    capped = any(tree.args.get(k) for k in _LIMITS)
    plain = isinstance(tree, exp.Select) and not capped
    if dialect == "postgres":
        if isinstance(tree, (exp.Select, *_SET_OPS)) and not capped:
            limited = f"{body} LIMIT {n}"
        else:
            limited = f"SELECT * FROM ({body}) AS _limited LIMIT {n}"
    elif plain:
        at = _last_top_level_select(body)
        if at is None:
            raise GatewayRefusal("limit_not_applicable")
        insert = at + len("SELECT")
        m = re.match(r"\s*(?:DISTINCT|ALL)\b", body[insert:], re.IGNORECASE)
        insert += m.end() if m else 0
        limited = f"{body[:insert]} TOP ({n}){body[insert:]}"
    elif has_cte:
        raise GatewayRefusal("limit_not_applicable")   # T-SQL cannot wrap a WITH in a subquery
    else:
        _require_named_columns(tree)    # T-SQL: a derived table needs a name for each column
        limited = f"SELECT TOP ({n}) * FROM ({body}) AS _limited"
    check(limited, dialect)
    out = _parse(limited, dialect)
    if not isinstance(out, exp.Select) and not (dialect == "postgres" and isinstance(out, _SET_OPS)):
        raise GatewayRefusal("limit_not_applicable")
    if not out.args.get("limit"):
        raise GatewayRefusal("limit_not_applicable")
    return limited
