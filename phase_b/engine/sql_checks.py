"""SEC-3 AST check (spec SEC-3, §16 amendment 7 condition 5): the policy predicate is in EVERY select scope
(main query, each CTE body, each subquery or derived table) that reads a governed table.

sqlglot only validates here (SEC-1): nothing is rewritten or executed. For each scope whose FROM / JOIN reads the
physical table of a dataset with grants or denies, the scope's WHERE must hold, among its top-level AND
conjuncts (never ON, never HAVING, never inside an OR with anything else):
  - GRANTS: one conjunct that is exactly the OR of the grant predicates;
  - each deny rule: one conjunct with exactly the deny's structure.
The expected predicates are read from rls.dataset_filters (the very filters sent to Cube), with Cube's rendering
of each operator (see rls.py). A predicate matches structurally: column qualified with that table's alias in that
scope, the right operator, and each value a bound parameter whose value equals the expected one (or an exact
literal). A placeholder is read by its exact index, as bind.gateway_form reads it: Postgres `$n` and T-SQL `@_n`
are params[n-1] (never the order of appearance); out of range, or another placeholder form, fails closed. A
`between` grant or deny whose values are reversed (low > high) fails closed (`between_reversed`). A scope that reads only other CTEs (for example the stitch CTEs `u` and `stitched`) needs nothing.
Anything unexpected fails closed.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope
from sqlglot.tokens import TokenType

from phase_b.engine.cube.bind import _TSQL_NAME
from phase_b.engine.rls import DatasetPolicy, dataset_filters, rls_member_name

_VIEW = "v"          # placeholder view name: only <dataset>, <column> of the rls member matter here


class SqlCheckRefusal(Exception):
    def __init__(self, code: str, **detail):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def _missing(**detail):
    return SqlCheckRefusal("policy_predicate_missing", **detail)


def _parse_failed(reason: str):
    return SqlCheckRefusal("sql_check_parse_failed", reason=reason)


# ---------------------------------------------------------------- canonical predicate shapes
# ("in", alias, column, values)      c = v | c IN (v, ..)          ("not_in", ...)   c <> v | c NOT IN (..)
# ("cmp", op, alias, column, value)  op in >= <= > <               ("null", alias, column)   c IS NULL
#                                                                   ("notnull", alias, column) c IS NOT NULL
# ("or", frozenset), ("and", frozenset): nested ORs / ANDs flattened (same meaning); one child = the child.
def _join(kind: str, parts: list) -> tuple:
    flat: list = []
    for p in parts:
        flat += list(p[1]) if p[0] == kind else [p]
    return flat[0] if len(set(flat)) == 1 else (kind, frozenset(flat))


_CUBE_CMP = {"gte": ">=", "lte": "<=", "gt": ">", "lt": "<"}


def _expected(f: dict, alias: str, prefix: str) -> tuple:
    """A Cube filter (from rls.dataset_filters) -> the shape Cube renders for it on `alias`."""
    if "or" in f or "and" in f:
        kind = "or" if "or" in f else "and"
        return _join(kind, [_expected(x, alias, prefix) for x in f[kind]])
    if not f["member"].startswith(prefix):
        raise _missing(reason="policy_filter_not_checkable", member=f["member"])
    column = f["member"][len(prefix):]                          # <view>.rls__<dataset>__<column>
    vals = frozenset(str(v) for v in f.get("values", []))
    op = f["operator"]
    if op == "equals":
        return ("in", alias, column, vals)
    if op == "notEquals":
        return _join("or", [("not_in", alias, column, vals), ("null", alias, column)])
    if op == "notSet":
        return ("null", alias, column)
    if op == "set":
        return ("notnull", alias, column)
    if op not in _CUBE_CMP or len(f.get("values", [])) != 1:
        raise _missing(reason="policy_filter_not_checkable", operator=op, member=f["member"])
    return ("cmp", _CUBE_CMP[op], alias, column, str(f["values"][0]))


_SQL_CMP = {exp.GTE: ">=", exp.LTE: "<=", exp.GT: ">", exp.LT: "<"}


def _unparen(e: exp.Expression) -> exp.Expression:
    while isinstance(e, exp.Paren):
        e = e.this
    return e


def _col(e) -> tuple[str, str] | None:
    e = _unparen(e)
    if isinstance(e, exp.Column) and e.table and not e.args.get("db") and not e.args.get("catalog"):
        return e.table, e.name
    return None


def _param_index(e: exp.Parameter, dialect: str) -> int | None:
    """The 1-based index a placeholder names, read the way bind.gateway_form reads it: Postgres `$n`
    (Parameter(Literal n)), T-SQL `@_n` (Parameter(Var "_n"), the same regex as bind). Anything else: None."""
    if dialect == "postgres" and isinstance(e.this, exp.Literal) and not e.this.is_string \
            and str(e.this.this).isdigit():
        return int(e.this.this)
    if dialect == "tsql" and isinstance(e.this, exp.Var) and (m := _TSQL_NAME.match(str(e.this.this))):
        return int(m.group(1))
    return None


def _value(e, params: list, dialect: str):
    """The value an operand stands for: a placeholder reads params[n-1] (exact index, never order of
    appearance; out of range fails closed); an exact literal reads itself; anything else is None."""
    e = _unparen(e)
    if isinstance(e, exp.Parameter):
        n = _param_index(e, dialect)
        if n is None:
            return None
        if not 1 <= n <= len(params):
            raise _missing(reason="parameter_out_of_range", parameter=n, params=len(params))
        return str(params[n - 1])
    if isinstance(e, exp.Literal):
        return str(e.this)
    return None


def _shape(e: exp.Expression, params: list, dialect: str) -> tuple:
    """A SQL predicate -> its canonical shape; ("other", sql) when it is not a plain policy predicate."""
    e = _unparen(e)
    other = ("other", e.sql())
    if isinstance(e, (exp.Or, exp.And)):
        kind = "or" if isinstance(e, exp.Or) else "and"
        return _join(kind, [_shape(x, params, dialect) for x in (e.this, e.expression)])
    neg = isinstance(e, exp.Not)
    inner = _unparen(e.this) if neg else e
    if isinstance(inner, exp.In) and not inner.args.get("query") and not inner.args.get("unnest"):
        col, vals = _col(inner.this), [_value(x, params, dialect) for x in inner.expressions]
        if col and vals and None not in vals:
            return ("not_in" if neg else "in", *col, frozenset(vals))
        return other
    if neg:
        return other
    if isinstance(e, exp.Is) and isinstance(e.expression, exp.Null) and _col(e.this):
        # sqlglot parses `c IS NOT NULL` as Is(negate=True): never read it as IS NULL
        return ("notnull" if e.args.get("negate") else "null", *_col(e.this))
    if isinstance(e, (exp.EQ, exp.NEQ, *_SQL_CMP)):
        col, val = _col(e.this), _value(e.expression, params, dialect)
        if col is None or val is None:
            return other
        if isinstance(e, (exp.EQ, exp.NEQ)):
            return ("in" if isinstance(e, exp.EQ) else "not_in", *col, frozenset([val]))
        return ("cmp", _SQL_CMP[type(e)], *col, val)
    return other


def _conjuncts(where: exp.Expression | None, params: list, dialect: str) -> set:
    """Top-level AND conjuncts of a WHERE (ANDs flattened through parentheses), as shapes."""
    if where is None:
        return set()
    out: set = set()
    todo = [where.this]
    while todo:
        e = _unparen(todo.pop())
        if isinstance(e, exp.And):
            todo += [e.this, e.expression]
        else:
            out.add(_shape(e, params, dialect))
    return out


# ---------------------------------------------------------------- reversed between
def _comparable(v: str):
    """("date", d) for an ISO date, ("num", x) for a finite number, else None. No manifest here, so only values
    whose order is clear are compared (a numeric-looking String column is compared numerically: over-refusal,
    the safe side; rls.view_policies already checked the order by the column's datatype)."""
    try:
        return ("date", date.fromisoformat(v))
    except ValueError:
        pass
    try:
        x = Decimal(v)
    except InvalidOperation:
        return None
    return ("num", x) if x.is_finite() else None


def _check_between_order(policies: dict[str, DatasetPolicy]) -> None:
    """A between grant or deny with low > high fails closed: a reversed deny (c < a OR c > b) keeps every row."""
    for ds, pol in policies.items():
        for kind, preds in (("grant", pol.grants), ("deny", pol.denies)):
            for p in preds:
                if p.op != "between":
                    continue
                if len(p.values) != 2:
                    raise SqlCheckRefusal("between_reversed", dataset=ds, column=p.column, kind=kind,
                                          reason="not_two_values")
                lo, hi = (_comparable(v) for v in p.values)
                if lo and hi and lo[0] == hi[0] and lo[1] > hi[1]:
                    raise SqlCheckRefusal("between_reversed", dataset=ds, column=p.column, kind=kind)


# ---------------------------------------------------------------- parsing and scopes
def _positional_to_numbered(sql: str, dialect: str) -> str:
    """Gateway form `%s` -> `$1, $2, ...` (Postgres) / `@_1, @_2, ...` (T-SQL) in text order (tokens, so string
    literals are never touched)."""
    tokens = sqlglot.Dialect.get_or_raise(dialect).tokenize(sql)
    spots = [t.start for t, n in zip(tokens, tokens[1:])
             if t.token_type == TokenType.MOD and n.token_type == TokenType.VAR and n.text == "s"
             and n.start == t.end + 1]
    if not spots:
        return sql
    if any(t.token_type == TokenType.PARAMETER for t in tokens):
        raise _parse_failed("mixed_parameter_styles")
    out, last = [], 0
    for k, start in enumerate(spots, 1):
        out += [sql[last:start], f"${k}" if dialect == "postgres" else f"@_{k}"]
        last = start + 2
    return "".join(out) + sql[last:]


def _norm(name: str) -> str:
    return name.replace('"', "").replace("[", "").replace("]", "").replace("`", "").casefold()


def _datasets_of(table: exp.Table, tables: dict[str, str]) -> list[str]:
    """Datasets whose physical table this node may be. Matching on the bare table name as well is stricter:
    an unqualified or differently qualified reference is still treated as governed."""
    name = _norm(table.name)
    return [ds for ds, phys in tables.items() if _norm(phys).split(".")[-1] == name]


def _scope_name(scope) -> str:
    parent = scope.expression.parent
    if isinstance(parent, exp.CTE):
        return f"cte:{parent.alias}"
    if isinstance(parent, exp.Subquery):
        return f"subquery:{parent.alias or '?'}"
    return "main" if parent is None else type(parent).__name__.lower()


def check_policy_sql(sql: str, params: list, dialect: str, policies: dict[str, DatasetPolicy],
                     tables: dict[str, str]) -> None:
    """Raise SqlCheckRefusal unless every scope that reads a governed table carries its policy predicate."""
    params = list(params or [])
    _check_between_order(policies)
    try:
        text = _positional_to_numbered(sql, dialect)
        trees = [t for t in sqlglot.parse(text, read=dialect) if t is not None]
        if len(trees) != 1:
            raise _parse_failed(f"statements:{len(trees)}")
        scopes = list(traverse_scope(trees[0]))
    except SqlCheckRefusal:
        raise
    except Exception as e:                                    # any parser or scope error: fail closed
        raise _parse_failed(type(e).__name__) from None

    checked: set[int] = set()
    for scope in scopes:
        for alias, src in scope.sources.items():
            if not isinstance(src, exp.Table):
                continue                                      # a CTE or derived table: checked in its own scope
            for ds in _datasets_of(src, tables):
                _check_scope(scope, alias, ds, policies, params, dialect)
            checked.add(id(src))
    for table in trees[0].find_all(exp.Table):
        if id(table) not in checked and _datasets_of(table, tables):
            # e.g. a CTE named like a governed table: refused rather than guessed
            raise _missing(reason="governed_table_outside_a_checked_scope", table=table.sql())


def _check_scope(scope, alias: str, ds: str, policies: dict[str, DatasetPolicy], params: list,
                 dialect: str) -> None:
    where_scope = _scope_name(scope)
    if ds not in policies:
        raise _missing(reason="dataset_without_policy", dataset=ds, scope=where_scope)
    pol = policies[ds]
    prefix = f"{_VIEW}.{rls_member_name(ds, '')}"
    required = [_expected(f, alias, prefix) for f in dataset_filters(_VIEW, pol)]
    if not required:
        return
    if not isinstance(scope.expression, exp.Select):
        raise _missing(reason="governed_table_in_non_select", dataset=ds, scope=where_scope)
    have = _conjuncts(scope.expression.args.get("where"), params, dialect)
    for shape in required:
        parts = shape[1] if shape[0] == "and" else {shape}    # an AND is satisfied by its conjuncts
        if not set(parts) <= have:
            raise _missing(dataset=ds, alias=alias, scope=where_scope)
