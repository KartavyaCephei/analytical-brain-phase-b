"""Semi-additive measures (Step 3c, owner decision 19 Dec 2026; v1.1 MEA-1, MEA-2): `last`, `latest_snapshot`, `first`
and `avg`.

Cube only COMPILES. A semi-additive measure is translated as the plain SUM or COUNT it is made of; summing it over
snapshot dates is WRONG. So the engine never sends that query. It asks Cube for it at the native (day) grain, with the
entity grain key added for `last` and `first` (`prepare`), and wraps Cube's SQL, unchanged, in two CTEs of a
hand-built outer query (`build`, SEC-1: the text is built here, never produced by rewriting an AST). The outer query picks the rows:

- `last`: per entity (the dataset's grain keys minus the time dimension), the row on its own last snapshot day inside
  the bucket (the whole range without a time grain), then SUM over the entities;
- `first`: the same with the entity's own first snapshot day;
- `avg`: the average of the daily totals of the output row over the days of the bucket that have a value. A missing day
  is not 0 and not counted; the number of days is disclosed;
- `latest_snapshot`: ONE shared day = the latest snapshot day that exists inside the bucket (the whole range without
  a grain), after RLS and filters; SUM of the values on that day only. An entity with no row on that day adds
  nothing. The day is disclosed (`SemiMeta` -> EngineResult.notes).

SEC-3: Cube's SQL (with its policy predicate in every scope that reads a governed table) is embedded verbatim as the
body of the first CTE. The outer scopes read only CTEs. `check_policy_sql` runs on the final text (engine.py).

Row limit: Cube adds its own LIMIT (default 10000) to every statement. The inner query asks for LIMITS.semi_additive_inner_cap rows and
the outer query reports the inner row count in a hidden last column; when it reaches the cap the engine refuses
(`semi_additive_inner_truncated`) instead of returning a number computed from cut rows. IR order_by and limit are
applied in the outer query (they are not sent to Cube), and so is a group filter (`having`): it reads the value of the
picked rows. Hidden tail columns never reach the caller.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import sqlglot

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.engine.base import SemiMeta
from phase_b.engine.bucket_position import bucket_calendar
from phase_b.index import policy
from phase_b.s1.measure_shapes import SEMI_ADDITIVE_RULES

_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_PER_ENTITY = ("last", "first")
_PK_DAY, _PK_N = "pk__day", "pk__n"
_INNER, _PICK, _LIMITED = "cq__inner", "cq__pick", "cq__limited"
_GUARD_AGG = {"lo": "MIN", "hi": "MAX", "blank": "SUM",       # unit_guard.PARTS over the picked rows
              "mask": "MIN"}                                  # personal_rows: the masked text of one person


class SemiRefusal(Exception):
    def __init__(self, code: str, detail: str | None = None):
        super().__init__(f"{code}: {detail or ''}".strip())
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Plan:
    rule: str
    measure_ids: tuple[str, ...]          # IR ids, e.g. "snap_b.measure_h"
    measure_members: tuple[str, ...]      # Cube members, e.g. "view_d.snap_b__measure_h"
    time_member: str                      # Cube member of the time dimension
    grain: str | None                     # the grain the caller asked for (None = whole range)
    entity_members: tuple[str, ...]       # `last`, `first`: members that identify an entity (may be added to the query)
    extra_members: tuple[str, ...]        # the subset that was added by prepare (not asked by the caller)
    ir_dimensions: tuple[str, ...]
    order_by: tuple[tuple[str, str], ...]
    limit: int | None
    week_start: str
    guard_members: tuple[str, ...] = ()   # hidden currency / unit measures of the query (unit_guard)
    having: tuple[tuple[str, str, str], ...] = ()     # (IR id, operator, number): one more parameter each, in order
    year_start: int = 1                   # first month of the year of the quarter / year buckets


def semi_measures(manifest: dict, ir_measures: list[str]) -> list[str]:
    info = policy.get_model(manifest)
    return [m for m in ir_measures if info._m.metric_ext[m].additivity == "semi_additive"]


def _member(view: str, mid: str) -> str:
    ds, nm = mid.split(".", 1)
    return f"{view}.{ds}__{nm}"


def prepare(ir: IRv1, manifest: dict, query: dict, dialect: str) -> tuple[dict, Plan] | None:
    """None when the IR reads no semi-additive measure. Otherwise (the Cube query to send, the plan for `build`)."""
    from phase_b.engine.cube import translate as tr      # local import: translate has no dependency on this module

    info = policy.get_model(manifest)
    sem = semi_measures(manifest, ir.measures)
    if not sem:
        return None
    if len(sem) != len(ir.measures):
        raise SemiRefusal("semi_additive_mixed_with_other_measures", ", ".join(ir.measures))
    ds_set = {m.split(".", 1)[0] for m in sem}
    rules = {info._m.metric_ext[m].semi_additive_rule for m in sem}
    if len(ds_set) != 1 or len(rules) != 1 or not rules <= set(SEMI_ADDITIVE_RULES):
        raise SemiRefusal("semi_additive_mixed_rules_or_datasets", ", ".join(sem))
    ds, rule, view = next(iter(ds_set)), next(iter(rules)), ir.view
    _, built = tr._to_cube(manifest, dialect)
    avail = {mid for mid in info.view_members(view) if mid in built.kind}

    # the time dimension: the one the plain translation used (IR time_dim or the view's default)
    td_ir = ir.time or info.views[view].ext.default_time_range
    time_dim = (td_ir.time_dim if td_ir is not None and td_ir.time_dim else None) or info.views[view].ext.default_time_dim
    if not time_dim or time_dim not in avail:
        raise SemiRefusal("semi_additive_needs_a_time_dimension", ds)
    if time_dim.split(".", 1)[0] != ds:
        raise SemiRefusal("semi_additive_time_dimension_of_another_dataset", time_dim)
    time_member = _member(view, time_dim)

    q = dict(query)
    entries = [dict(t) for t in q.get("timeDimensions", [])]
    if entries:
        if entries[0]["dimension"] != time_member:
            raise SemiRefusal("semi_additive_time_dimension_mismatch", entries[0]["dimension"])
        entries[0]["granularity"] = "day"                    # the native snapshot grain
    else:
        entries = [{"dimension": time_member, "granularity": "day"}]
    q["timeDimensions"] = entries

    entity_members: list[str] = []
    extra: list[str] = []
    if rule in _PER_ENTITY:
        time_cols = {tr._is_plain_column(f["expression"]["sql"], info._m.dialect)
                     for f in info._m.ds[ds].get("fields", [])
                     if info.kinds.get(f"{ds}.{f['name']}") == "time_dimension"}
        for key in info._m.ds_ext[ds].grain_keys:
            if key in time_cols:
                continue
            mid = next((f"{ds}.{f['name']}" for f in info._m.ds[ds].get("fields", [])
                        if info.kinds.get(f"{ds}.{f['name']}") == "dimension"
                        and tr._is_plain_column(f["expression"]["sql"], info._m.dialect) == key
                        and f"{ds}.{f['name']}" in avail), None)
            if mid is None:
                raise SemiRefusal("semi_additive_entity_key_not_in_view", f"{ds}.{key}")
            m = _member(view, mid)
            entity_members.append(m)
            if m not in q["dimensions"]:
                q["dimensions"] = [*q["dimensions"], m]
                extra.append(m)
    members = tuple(_member(view, m) for m in sem)
    q["order"] = []                                          # no ORDER BY in the inner query (T-SQL CTE rule)
    q["limit"] = LIMITS.semi_additive_inner_cap
    plan = Plan(rule, tuple(sem), members, time_member, ir.time_grain,
                tuple(entity_members), tuple(extra), tuple(ir.dimensions),
                tuple((m, d) for m, d in ir.order_by if "." in m), ir.limit, info.tenant.calendar.week_start,
                guard_members=tuple(m for m in q["measures"] if m not in members),
                having=tuple((h.measure, op, number) for h in ir.having
                             for op, number in tr.group_conditions(h, whole=False)),
                year_start=bucket_calendar(ir, info.tenant.calendar).fiscal_year_start_month)
    return q, plan


# ---------------------------------------------------------------- the outer query text
def _q(name: str, dialect: str) -> str:
    return "[" + name.replace("]", "]]") + "]" if dialect == "tsql" else '"' + name.replace('"', '""') + '"'


def _bucket(col: str, grain: str | None, dialect: str, week_start: str, year_start: int = 1) -> str:
    """The bucket start of the day column `col` (already quoted), same bucket as Cube's granularity. A fiscal quarter or
    year is the calendar one of the day moved back by `shift` months, moved forward again."""
    shift = (year_start - 1) % {"quarter": 3, "year": 12}.get(grain, 1)
    if shift:
        if dialect == "tsql":
            return f"DATEADD(month, {shift}, {_bucket(f'DATEADD(month, -{shift}, {col})', grain, dialect, week_start)})"
        return f"({_bucket(f'({col} - INTERVAL {chr(39)}{shift} month{chr(39)})', grain, dialect, week_start)} " \
               f"+ INTERVAL '{shift} month')"
    if grain in (None, "day"):
        return col
    w = _DAYS.index(week_start)
    if dialect == "tsql":
        if grain == "month":
            return f"CAST(DATEFROMPARTS(YEAR({col}), MONTH({col}), 1) AS datetime2)"
        if grain == "quarter":
            return f"CAST(DATEFROMPARTS(YEAR({col}), ((MONTH({col}) - 1) / 3) * 3 + 1, 1) AS datetime2)"
        if grain == "year":
            return f"CAST(DATEFROMPARTS(YEAR({col}), 1, 1) AS datetime2)"
        back = f"((DATEDIFF(day, '19000101', CAST({col} AS date)) - {w}) % 7 + 7) % 7"       # 1900-01-01 is a Monday
        return f"CAST(DATEADD(day, -({back}), CAST({col} AS date)) AS datetime2)"
    if grain == "week" and w:
        return f"(date_trunc('week', {col} - INTERVAL '{w} day') + INTERVAL '{w} day')"
    return f"date_trunc('{grain}', {col})"


def _parse_body(compiled, dialect: str):
    """Parse Cube's final SELECT once (bind placeholders blanked). A parse error is a refusal, never an escape."""
    text = re.sub(r"\$\d+", "NULL", compiled.sql) if dialect == "postgres" else re.sub(r"@_\d+", "NULL", compiled.sql)
    try:
        return sqlglot.parse_one(text, read=dialect)
    except sqlglot.errors.SqlglotError as e:
        raise SemiRefusal("semi_additive_cube_body_unparsable", type(e).__name__) from e


def _select_aliases(tree, compiled) -> list[tuple[str, str]]:
    """(output alias, Cube member) of every column of Cube's final SELECT, in order. Read only, nothing rewritten."""
    return [(s.alias_or_name, compiled.alias_to_member.get(s.alias_or_name, s.alias_or_name)) for s in tree.selects]


def _ir_id(member: str) -> str:
    ds, _, field = member.split(".", 2)[1].partition("__")
    return f"{ds}.{field}"


_COMPARE = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "eq": "=", "neq": "<>"}


def _value(plan: Plan, alias: str, dialect: str) -> str:
    """The measure over the picked rows. 1.0: T-SQL cuts the average of whole numbers to a whole number."""
    return f"AVG(1.0 * {_q(alias, dialect)})" if plan.rule == "avg" else f"SUM({_q(alias, dialect)})"


def _having_sql(plan: Plan, out_alias: dict[str, str], n_params: int, dialect: str) -> str:
    """The group filters on the picked rows. A blank value stays only under "not equal". A result whose inner rows
    reached the cap keeps its rows, so that `execute` still sees the hidden row count and refuses it."""
    conds = []
    for k, (mid, op, _) in enumerate(plan.having, n_params + 1):
        value = _value(plan, out_alias[mid], dialect)
        bound = f"CAST(@_{k} AS DECIMAL(38, 10))" if dialect == "tsql" else f"CAST(${k} AS numeric)"
        cond = f"{value} {_COMPARE[op]} {bound}"
        conds.append(f"({cond} OR {value} IS NULL)" if op == "neq" else cond)
    return f" HAVING ({' AND '.join(conds)}) OR MAX({_q(_PK_N, dialect)}) >= {LIMITS.semi_additive_inner_cap}"


def build(compiled, dialect: str, plan: Plan) -> tuple[str, tuple[str, ...], SemiMeta]:
    """(final SQL text in Cube's bind form, IR id of each output column, SemiMeta for `execute`). The numbers of
    plan.having are the parameters after Cube's own."""
    tree = _parse_body(compiled, dialect)
    if dialect == "tsql" and (tree.args.get("with_") is not None or tree.args.get("with") is not None):
        raise SemiRefusal("semi_additive_cube_body_has_with", "a T-SQL body with its own WITH cannot be nested")
    items = _select_aliases(tree, compiled)
    day = next((a for a, m in items if m.startswith(plan.time_member + ".")), None)
    if day is None:
        raise SemiRefusal("semi_additive_time_column_missing")
    cols, groups, out_alias = [], [], {}                      # out_alias: IR id -> output alias
    day_q = _q(day, dialect)
    bucket = _bucket(day_q, plan.grain, dialect, plan.week_start, plan.year_start)
    ent_q = [_q(a, dialect) for a, m in items if m in plan.entity_members]
    part = ", ".join([*([bucket] if plan.grain else []), *(ent_q if plan.rule in _PER_ENTITY else [])])
    select, ids = [], []
    for alias, member in items:
        a = _q(alias, dialect)
        if member.startswith(plan.time_member + "."):
            if not plan.grain:
                continue
            oa = alias[:-4] + "_" + plan.grain if alias.endswith("_day") else alias
            select.append(f"{bucket} AS {_q(oa, dialect)}")
            groups.append(bucket)
            out_alias[_ir_id(member)] = oa
            ids.append(_ir_id(member))
        elif member in plan.measure_members:
            select.append(f"{_value(plan, alias, dialect)} AS {a}")
            out_alias[_ir_id(member)] = alias
            ids.append(_ir_id(member))
        elif member in plan.guard_members:                    # the guard reads exactly the rows the measure reads
            select.append(f"{_GUARD_AGG[member.rsplit('__', 1)[1]]}({a}) AS {a}")
            ids.append(_ir_id(member))
        elif member in plan.extra_members:
            continue                                          # only needed for the pick
        else:
            select.append(a)
            groups.append(a)
            out_alias[_ir_id(member)] = alias
            ids.append(_ir_id(member))
    tail = [f"MAX({_q(_PK_N, dialect)}) AS {_q(_PK_N, dialect)}"]
    if plan.rule == "latest_snapshot":
        tail.append(f"MAX({_q(_PK_DAY, dialect)}) AS {_q(_PK_DAY, dialect)}")
    days_for = plan.measure_ids if plan.rule == "avg" else ()
    tail += [f"COUNT({_q(out_alias[m], dialect)}) AS {_q(f'pk__days{i}', dialect)}" for i, m in enumerate(days_for)]
    order = []
    down = "DESC" if dialect == "tsql" else "DESC NULLS LAST"       # Postgres puts blanks first: they would fill a Top N
    for mid, direction in plan.order_by:
        if mid in out_alias:
            order.append(f"{_q(out_alias[mid], dialect)} {down if direction == 'desc' else 'ASC'}")
    if not order and plan.limit is not None and plan.ir_dimensions and not plan.grain:
        order.append(f"{_q(out_alias[_ir_id(plan.measure_members[0])], dialect)} {down}")   # Cube's default order
    if not order and plan.grain:
        order.append(f"{_q(out_alias[_ir_id(next(m for a, m in items if m.startswith(plan.time_member + '.')))], dialect)} ASC")
    order_sql = f" ORDER BY {', '.join(order)}" if order else ""
    group_sql = f" GROUP BY {', '.join(groups)}" if groups else ""
    if plan.having:
        group_sql += _having_sql(plan, out_alias, len(compiled.params), dialect)
    pick = "MIN" if plan.rule == "first" else "MAX"
    picked = f"{day_q} IS NOT NULL" if plan.rule == "avg" else f"{day_q} = {_q(_PK_DAY, dialect)}"
    head = (f"WITH {_INNER} AS ({compiled.sql}), "
            f"{_PICK} AS (SELECT {_INNER}.*, {pick}({day_q}) OVER ({'PARTITION BY ' + part if part else ''}) AS {_q(_PK_DAY, dialect)}, "
            f"COUNT(*) OVER () AS {_q(_PK_N, dialect)} FROM {_INNER})")

    def body(top: str) -> str:
        return (f"SELECT {top}{', '.join([*select, *tail])} FROM {_PICK} WHERE {picked}"
                f"{group_sql}{order_sql}")

    if plan.limit is not None and dialect == "tsql":
        # TOP with ORDER BY inside a CTE is legal; the outer SELECT stays plain so the gateway can add its own TOP
        sql = (f"{head}, {_LIMITED} AS ({body(f'TOP ({int(plan.limit)}) ')}) "
               f"SELECT * FROM {_LIMITED}{order_sql}")
    else:
        sql = f"{head} {body('')}" + (f" LIMIT {int(plan.limit)}" if plan.limit is not None else "")
    meta = SemiMeta(cap=LIMITS.semi_additive_inner_cap, notes_for=plan.measure_ids if plan.rule == "latest_snapshot" else (),
                    tail=len(tail), days_for=days_for)
    return sql, tuple(ids), meta
