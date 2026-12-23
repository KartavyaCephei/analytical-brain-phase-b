"""Cross-view and segment compare, aggregate-first (spec 7A; §16 amendment 7: Form C, SQL CTE wrapper path).

- `dispatch`: the 4-case dispatch (7A.3), the closed operator set and the unit rules (7A.2). Pure.
- `form_c`: the Form C stitch text over already compiled and SEC-3 checked side SQL. Pure.
- `run_crossview`: per-side authorization (SEC-14), compile each side through the engine, stitch, SEC-3 on the
  stitched text, run through the gateway, ops in SQL or on engine totals, truncation guard.
- `_rows_apart`: a grouped compare with a stock measure (v1.1 MEA-5). A snapshot query cannot be a CTE of the stitch, so
  every side runs alone and `python_merge` joins the complete results. `_finish` is the same for both ways.
  The same way for a count of people that can be too small to show (spec 5): `engine.run` replaces it on each side.
- `python_merge`: the 7A.5 step 4 join, only when no side is truncated.

Conventions (owner decisions, 19 Dec 2026):
- a = the first compared side that is not the baseline; b = the side at `baseline_side_index`.
- Percentages are fractions. ratio = a / b, unit "pct" when the units match, else "unit_a / unit_b".
- A same-view compare (segments, arbitrary periods) on the same dimensions is aligned without a
  shared_dimension_id: the same field is the same key on both sides.
- Derived op values are computed outside SQL with phase_b.engine.calc (12.3 sign rules), on engine values only:
  per stitched row (case 2) or on each view's engine-computed ungrouped total (cases 1 and 3). Rows are never
  summed in Python.
- Truncation: a side cut by its own limit is found BEFORE the stitch (the side is run once with limit + 1); a
  stitched result that reaches the gateway row limit cannot be proven complete. Every stitched side carries an
  explicit Cube limit (never Cube's default): the gateway row limit L, or n + 1 for a side with its own limit n.
  Invariant: a side cut at L rows makes the stitched result reach L rows. A side limit above Cube's maximum
  (LIMITS.semi_additive_inner_cap) is refused. All refuse with cross_fact_truncated_v1_1; nothing is stitched
  silently. Statements per stitched compare: 1, plus 1 probe per side with its own limit.
- A semi-additive side is never stitched (semi_additive_cross_view_v1_1); cases 1 and 3 use the engine total.
- Currency / unit guard (v1.1 CUR-5, CUR-8): the hidden guard columns of a side are read by the side's own SQL, so
  they have its filters, dates, row security and grouping. Form C carries them to the end of the stitched row, where
  they are checked and removed. No extra statement; a side without a guard column keeps its SQL. The totals are
  guarded by engine.run. Both paths then compare the units of the sides (unit_guard.joined_code).
- Two periods over time (`by_position`, v1.1 CMP-5): the dates of the sides differ, so Form C cannot join them. Each
  side is one complete engine query; code joins them on the other keys and the position of the bucket in its period.
- Several measures in one comparison (`Dispatch.pairs`, v1.1 CMP-3): each op is made for each measure, with the key
  "<op>:<measure>". Only for the sides of period_sides.split_compare; a rank, an order or a filter by a bare op reads the
  first measure (flow/b10_shape.py says so on the card).
- A failure while the stitch is built, or a rank / order_by that names no stitched column, is a status error
  with a stable code; run_crossview does not raise for it."""
from __future__ import annotations

import asyncio
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

import sqlglot
from sqlglot.dialects.postgres import Postgres
from sqlglot.dialects.tsql import TSQL
from sqlglot.tokens import TokenType

from phase_b.config import LIMITS
from phase_b.contracts.ir import Having, IRv1, Rank
from phase_b.contracts.plan import CrossFactCombine
from phase_b.contracts.user import UserContext
from phase_b.engine.bucket_position import align_range, bucket_calendar, bucket_offset, buckets_of
from phase_b.engine import calc, capabilities, deferred, rls, unit_guard
from phase_b.engine.base import CompiledQuery
from phase_b.engine.cube.bind import _TSQL_NAME, gateway_form
from phase_b.engine.cube import translate
from phase_b.engine.cube.engine import EngineRefusal
from phase_b.engine.hidden import Hidden, order_value, shown
from phase_b.engine.merge_keys import MergeRefusal, merge_rows
from phase_b.engine.ranking import _sorted_nulls_last, rank_rows
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from phase_b.gateway.gateway import GatewayContext
from phase_b.index import policy

Case = Literal[1, 2, 3]

_GRAIN_RANK = {"day": 0, "week": 1, "month": 2, "quarter": 3, "half": 4, "year": 5}
_FISCAL_SENSITIVE = frozenset({"quarter", "half", "year"})
_SAME_UNIT_OPS = ("diff", "abs_diff", "pct_diff", "sum")
_DERIVED_OPS = ("diff", "abs_diff", "pct_diff", "ratio")     # ir.Derived: rank.by / order_by / having
SIDE_NAMES = "abcdefghijklmnopqrstuvwxyz"
SIDE_BUCKET = "bucket"                  # `by_position`: the date column of each side is "a:bucket", "b:bucket"


class CrossViewRefusal(Exception):
    """A compare that must not run. `code` is a NotCoveredReason (spec 8.2) or `policy_denied`."""

    def __init__(self, code: str, detail: str | None = None, *, offered_alternative: str | None = None,
                 side: int | None = None):
        super().__init__(f"{code}: {detail or ''}".strip())
        self.code, self.detail, self.offered_alternative, self.side = code, detail, offered_alternative, side


@dataclass(frozen=True)
class Dispatch:
    case: Case                                  # 1 scalar, 2 aligned grouping, 3 unaligned (totals only)
    shared_keys: list[str] = field(default_factory=list)   # shared_dimension_id per stitch key (case 2)
    time_grain: str | None = None               # common grain after roll-up (case 2)
    grain_rollup: str | None = None             # HowMade text, e.g. "view_b rolled up from day to month"
    op_units: dict[str, str | None] = field(default_factory=dict)   # unit of each op result
    pairs: list[tuple[str, str]] = field(default_factory=list)      # the measures (side a, side b) that the ops combine


# ================================================================ dispatch (pure)
def _ab(combine: CrossFactCombine) -> tuple[int, int]:
    """(a, b): a = the first compared side that is not the baseline, b = the baseline side."""
    b = combine.baseline_side_index
    a = next(i for i in combine.side_indices if i != b)
    return a, b


def _time_dim(info: policy.ModelInfo, ir: IRv1) -> str:
    view = info.views[ir.view]
    tr = ir.time if ir.time is not None else view.ext.default_time_range
    return (tr.time_dim if tr is not None and tr.time_dim else None) or view.ext.default_time_dim


def _native_grain(info: policy.ModelInfo, time_dim: str) -> str:
    ext = info._m.field_ext.get(time_dim, {}).get("time")
    return ext.grain if ext is not None else "day"


def _timezone(info: policy.ModelInfo, view: str) -> str:
    return info.views[view].ext.timezone or info.tenant.calendar.timezone


def _key_slots(info: policy.ModelInfo, sides: list[IRv1]) -> list[list[str]] | None:
    """The stitch key id of each dimension of each side (shared_dimension_id; on a same-view compare the member
    itself), or None when the sides do not align."""
    same_view = len({s.view for s in sides}) == 1
    out: list[list[str]] = []
    for s in sides:
        slots: list[str] = []
        for mid in s.dimensions:
            ext = info.dim_ext.get(mid)
            sid = ext.shared_dimension_id if ext is not None else None
            if sid is None and same_view:
                sid = mid
            if sid is None or sid in slots:
                return None
            slots.append(sid)
        out.append(slots)
    if any(set(x) != set(out[0]) for x in out):
        return None
    return out


def _grain(info: policy.ModelInfo, sides: list[IRv1], requested_grain: str | None) -> tuple[str, str | None]:
    """(common grain, HowMade roll-up text) for sides that all group by time. Raises CrossViewRefusal."""
    zones = {_timezone(info, s.view) for s in sides}
    if len(zones) > 1:
        raise CrossViewRefusal("incompatible_grain", f"time zones differ: {sorted(zones)}")
    native = [_native_grain(info, _time_dim(info, s)) for s in sides]
    asked = [s.time_grain for s in sides]
    common = max([*native, *asked], key=_GRAIN_RANK.__getitem__)
    grains = {*native, *asked}
    if common in _FISCAL_SENSITIVE:
        for side in sides:
            if side.time is not None:
                try:
                    align_range(side.time, side.model_copy(update={"time_grain": common}), info.tenant.calendar)
                except ValueError as e:
                    raise CrossViewRefusal("incompatible_grain", str(e)) from None
    if "week" in grains and any(_GRAIN_RANK[g] > _GRAIN_RANK["week"] for g in grains):
        raise CrossViewRefusal("incompatible_grain", "weeks do not roll up into months, quarters or years")
    calendars = {bucket_calendar(s, info.tenant.calendar).fiscal_year_start_month for s in sides}
    if len(calendars) > 1 and common in _FISCAL_SENSITIVE:
        raise CrossViewRefusal("incompatible_grain", f"calendars differ at {common} grain: start months {sorted(calendars)}")
    if requested_grain is not None and _GRAIN_RANK[requested_grain] < _GRAIN_RANK[common]:
        coarse = sorted({s.view for s, g in zip(sides, native) if _GRAIN_RANK[g] > _GRAIN_RANK[requested_grain]})
        raise CrossViewRefusal("cannot_prorate_grain", f"{', '.join(coarse)} has no {requested_grain} grain; "
                                                       "values are never prorated down")
    rolled: list[str] = []
    native_differ = len(set(native)) > 1
    for s, g in zip(sides, native):
        if s.time_grain != common:
            text = f"{s.view} rolled up from {s.time_grain} to {common}"
        elif native_differ and _GRAIN_RANK[g] < _GRAIN_RANK[common]:
            text = f"{s.view} rolled up from {g} to {common}"
        else:
            continue
        if text not in rolled:
            rolled.append(text)
    return common, ("; ".join(rolled) or None)


def _all_ops(sides: list[IRv1], combine: CrossFactCombine) -> list[str]:
    """combine.ops plus each derived op that a compared side ranks, orders or filters by (computed on the
    stitched rows, so validated with the same unit and one-measure rules)."""
    ops = list(combine.ops)
    for i in combine.side_indices:
        s = sides[i]
        extra = ([s.rank.by] if s.rank is not None else []) + [mid for mid, _ in s.order_by] \
            + [h.measure for h in s.having]
        ops += [op for op in extra if op in _DERIVED_OPS and op not in ops]
    return ops


def _pairs(sides: list[IRv1], combine: CrossFactCombine, *, paired: bool) -> list[tuple[str, str]]:
    """The measures that each op combines: one of each side, or (`paired`) each measure with itself."""
    if not _all_ops(sides, combine):
        return []
    a, b = (sides[i].measures for i in _ab(combine))
    if len(a) != len(b) or len(a) != 1 and not (paired and a == b):
        raise CrossViewRefusal("custom_cross_fact_formula_v1_1", "an op needs exactly one measure on side a and b")
    return list(zip(a, b))


def _op_key(op: str, measure: str, pairs: list) -> str:
    """The name of an op result. With several measures it names the measure too, as b10_shape.derived_key."""
    return op if len(pairs) == 1 else f"{op}:{measure}"


def _op_units(info: policy.ModelInfo, ops: list[str], a: str, b: str) -> dict[str, str | None]:
    """The unit of each op on the measures `a` and `b`; raises for an op that they do not allow."""
    ma, mb = info._m.metric_ext[a], info._m.metric_ext[b]
    out: dict[str, str | None] = {}
    for op in ops:
        if op in _SAME_UNIT_OPS and ma.unit != mb.unit:
            raise CrossViewRefusal("unit_mismatch", f"{op}: {ma.unit} vs {mb.unit}")
        if op in _SAME_UNIT_OPS and (bool(ma.currency_column) != bool(mb.currency_column)
                                     or bool(ma.unit_column) != bool(mb.unit_column)):
            raise CrossViewRefusal("unit_mismatch", f"{op}: only one side has a currency or unit column")
        code = capabilities.op_refusal(info, op, [a, b])
        if code is not None:                                # R1: sum needs two additive measures
            raise CrossViewRefusal(code, op)
        if op == "ratio":
            # as calc.apply_op: same real unit -> "pct"; both set -> "unit_a / unit_b"; else no unit
            if ma.unit is None and mb.unit is None:
                out[op] = None
            else:
                out[op] = "pct" if ma.unit == mb.unit else (f"{ma.unit} / {mb.unit}" if ma.unit and mb.unit else None)
        elif op == "pct_diff":
            out[op] = ma.change_unit if ma.change_unit == mb.change_unit else "pct"
        else:
            out[op] = ma.unit
    return out


def dispatch(sides: list[IRv1], combine: CrossFactCombine, manifest: dict, *,
             requested_grain: str | None = None, dialect: str = "postgres", paired: bool = False) -> Dispatch:
    """Raise CrossViewRefusal (no_shared_dimension, incompatible_grain, cannot_prorate_grain, unit_mismatch,
    non_additive_op, custom_cross_fact_formula_v1_1) or return the case. `requested_grain` = the grain the user
    explicitly asked for (a finer one than a side has → cannot_prorate_grain). `paired`: the sides come from
    period_sides.split_compare, so a measure on side a belongs to the same measure on side b."""
    info = policy.get_model(manifest)
    for s in sides:                                         # not built: refused, never ignored
        code = deferred.deferred_code(s, manifest, dialect)
        if code is not None:
            raise CrossViewRefusal(code, f"view {s.view}")
    if any(i < 0 or i >= len(sides) for i in combine.side_indices):
        raise ValueError("side_indices out of range")
    sel = [sides[i] for i in combine.side_indices]
    pairs = _pairs(sides, combine, paired=paired)
    units = {_op_key(op, a, pairs): unit for a, b in pairs
             for op, unit in _op_units(info, _all_ops(sides, combine), a, b).items()}
    grouped = [bool(s.dimensions) or s.time_grain is not None for s in sel]
    if not any(grouped):
        return Dispatch(1, op_units=units, pairs=pairs)
    slots = _key_slots(info, sel) if all(grouped) else None
    timed = {s.time_grain is not None for s in sel}
    if slots is None or len(timed) > 1:
        if combine.row_level_requested:
            raise CrossViewRefusal("no_shared_dimension", "the grouping dimensions of the views do not align",
                                   offered_alternative="Case 3: a breakdown for each view and the ops on each "
                                                       "view's own total")
        return Dispatch(3, op_units=units, pairs=pairs)
    common, rollup = (None, None)
    if timed == {True}:
        common, rollup = _grain(info, sel, requested_grain)
    return Dispatch(2, shared_keys=list(slots[0]), time_grain=common, grain_rollup=rollup, op_units=units,
                    pairs=pairs)


# ================================================================ Form C (pure)
@dataclass(frozen=True)
class SideSql:
    """One compiled, SEC-3 checked side, in Cube's own parameter form ($n Postgres | @_n T-SQL)."""
    sql: str
    params: list
    key_columns: list[str]                      # output column names of the stitch keys, in key order
    measure_columns: list[str]                  # output column names of this side's measures
    measure_types: list[str]                    # SQL type of each measure for CAST(NULL AS <type>)
    guard_columns: list[str] = field(default_factory=list)      # hidden currency / unit columns (unit_guard)
    guard_types: list[str] = field(default_factory=list)


def _placeholders(sql: str, dialect: str) -> list[tuple[int, int, int]]:
    """(start, end exclusive, 1-based index) of each Cube placeholder, read from tokens as bind.gateway_form does
    (never inside a string literal)."""
    tok = (Postgres if dialect == "postgres" else TSQL).Tokenizer().tokenize(sql)
    out: list[tuple[int, int, int]] = []
    for a, b in zip(tok, tok[1:]):
        if a.token_type != TokenType.PARAMETER or b.start != a.end + 1:
            continue
        if dialect == "postgres" and a.text == "$" and b.token_type == TokenType.NUMBER and b.text.isdigit():
            out.append((a.start, b.end + 1, int(b.text)))
        elif dialect == "tsql" and a.text == "@" and (m := _TSQL_NAME.match(b.text)):
            out.append((a.start, b.end + 1, int(m.group(1))))
    return out


def _renumber(sql: str, n_params: int, shift: int, dialect: str) -> str:
    mark = "$" if dialect == "postgres" else "@_"
    out, last = [], 0
    for start, end, n in _placeholders(sql, dialect):
        if not 1 <= n <= n_params:
            raise ValueError(f"placeholder {n} has no parameter in its side")
        out += [sql[last:start], f"{mark}{n + shift}"]
        last = end
    return "".join(out) + sql[last:]


def _quote(name: str, dialect: str) -> str:
    return "[" + name.replace("]", "]]") + "]" if dialect == "tsql" else '"' + name.replace('"', '""') + '"'


def _blank(sql: str, dialect: str) -> str:
    return re.sub(r"\$\d+", "NULL", sql) if dialect == "postgres" else re.sub(r"@_\d+", "NULL", sql)


def _side_body(sql: str, dialect: str) -> str:
    """The side text as a CTE body. T-SQL: a nested WITH is not allowed in a CTE, and an ORDER BY in a CTE needs
    TOP / OFFSET / FETCH; such a side is refused (fail closed), never rewritten."""
    body = sql.strip().rstrip(";").rstrip()
    if dialect == "tsql":
        tree = sqlglot.parse_one(_blank(body, dialect), read="tsql")
        if tree.args.get("with_") is not None:
            raise ValueError("a T-SQL side with its own WITH cannot be a CTE")
        if tree.args.get("order") and not any(tree.args.get(k) for k in ("limit", "offset", "fetch")):
            raise ValueError("a T-SQL side with ORDER BY and no TOP / OFFSET cannot be a CTE")
    return body


def form_c(sides: list[SideSql], dialect: Literal["postgres", "tsql"], *,
           missing_key_policy: Literal["keep_null", "zero_fill"] = "keep_null",
           side_names: list[str] | None = None) -> tuple[str, list]:
    """WITH a AS (...), b AS (...), u AS (UNION ALL), stitched AS (GROUP BY keys, MAX()) SELECT ... FROM stitched.
    Returns the text and the parameter list in Cube's form, the later sides' placeholders renumbered.

    Output columns: k0, k1, ... (keys), m_<side>_<j> (each side's measures in side order), in_<side> (1 / 0), then
    g_<side>_<j> (the hidden guard columns of each side, when it has any; NULL when the side is missing).
    keep_null: a missing side's measure is NULL; zero_fill: 0 when in_<side> = 0 (a present key with a NULL
    measure stays NULL)."""
    if dialect not in ("postgres", "tsql"):
        raise ValueError("unsupported dialect")
    if missing_key_policy not in ("keep_null", "zero_fill"):
        raise ValueError("unknown missing_key_policy")
    if len(sides) < 2:
        raise ValueError("Form C needs at least two sides")
    names = list(side_names or SIDE_NAMES[:len(sides)])
    if len(names) != len(sides) or len(set(names)) != len(names) or \
            any(not re.fullmatch(r"[a-z]", n) for n in names):
        raise ValueError("side_names: one distinct lower-case letter per side")
    nk = len(sides[0].key_columns)
    for s in sides:
        if len(s.key_columns) != nk or len(s.measure_columns) != len(s.measure_types) or not s.measure_columns \
                or len(s.guard_columns) != len(s.guard_types):
            raise ValueError("every side needs the same key count and one type per measure")
    keys = [f"k{j}" for j in range(nk)]
    meas = [[f"m_{n}_{j}" for j in range(len(s.measure_columns))] for n, s in zip(names, sides)]
    flags = [f"in_{n}" for n in names]
    guards = [[f"g_{n}_{j}" for j in range(len(s.guard_columns))] for n, s in zip(names, sides)]

    ctes, params, shift = [], [], 0
    for n, s in zip(names, sides):
        ctes.append(f"{n} AS ({_renumber(_side_body(s.sql, dialect), len(s.params), shift, dialect)})")
        params += list(s.params)
        shift += len(s.params)

    branches = []
    for i, (n, s) in enumerate(zip(names, sides)):
        cols = [f"{n}.{_quote(c, dialect)} AS {k}" for c, k in zip(s.key_columns, keys)]
        for j, (other, typs) in enumerate(zip(meas, (x.measure_types for x in sides))):
            for col, typ, src in zip(other, typs, s.measure_columns if j == i else typs):
                cols.append(f"{n}.{_quote(src, dialect)} AS {col}" if j == i else f"CAST(NULL AS {typ}) AS {col}")
        cols += [f"{1 if j == i else 0} AS {f}" for j, f in enumerate(flags)]
        for j, (gs, x) in enumerate(zip(guards, sides)):
            cols += [f"{n}.{_quote(src, dialect)} AS {g}" if j == i else f"CAST(NULL AS {typ}) AS {g}"
                     for g, src, typ in zip(gs, x.guard_columns, x.guard_types)]
        branches.append(f"SELECT {', '.join(cols)} FROM {n}")
    ctes.append(f"u AS ({' UNION ALL '.join(branches)})")

    agg = [f"MAX({c}) AS {c}" for c in (*[m for ms in meas for m in ms], *flags, *[g for gs in guards for g in gs])]
    group = f" GROUP BY {', '.join(keys)}" if keys else ""
    ctes.append(f"stitched AS (SELECT {', '.join([*keys, *agg])} FROM u{group})")

    outer = list(keys)
    for ms, f in zip(meas, flags):
        outer += [f"CASE WHEN {f} = 0 THEN 0 ELSE {m} END AS {m}" if missing_key_policy == "zero_fill" else m
                  for m in ms]
    outer += [*flags, *[g for gs in guards for g in gs]]
    return f"WITH {', '.join(ctes)} SELECT {', '.join(outer)} FROM stitched", params


# ================================================================ run
@dataclass
class CrossViewResult:
    status: Literal["ok", "empty", "policy_denied", "not_covered", "error"]
    error_code: str | None = None
    case: Case | None = None
    side_status: dict[int, str] = field(default_factory=dict)
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    row_labels: dict[int, dict[str, str]] = field(default_factory=dict)   # case 2: row index -> op -> 12.3 label
    side_totals: dict[int, dict[str, float | None]] = field(default_factory=dict)   # case 1 / case 3
    derived_metrics: dict[str, float | None] = field(default_factory=dict)
    derived_labels: dict[str, str] = field(default_factory=dict)
    truncated_sides: list[int] = field(default_factory=list)
    null_handling: list[str] = field(default_factory=list)          # HowMade.null_handling
    notes: list[str] = field(default_factory=list)                  # EngineResult.notes of every side
    grain_rollup: str | None = None
    missing_key_policy: str | None = None
    offered_alternative: str | None = None
    sql: str | None = None
    params: list | None = None
    statements: int = 0
    units: dict[str, tuple[str, ...]] = field(default_factory=dict)  # guarded measure -> units of the whole result
    notice: str | None = None                                       # EngineResult.notice of the side that was refused


_SNAPSHOT = ": latest snapshot "         # the engine's note of the day used: "<measure>: latest snapshot <day>"


class _ResultError(Exception):
    """A stitched result that cannot be ranked or ordered as asked: mapped to status error with `code`."""

    def __init__(self, code: str, detail: str | None = None):
        super().__init__(f"{code}: {detail or ''}".strip())
        self.code = code


# a failure while the stitch text is built (side SQL read, Form C, renumbering, gateway form): status error
_STITCH_ERRORS = (ValueError, sqlglot.errors.ParseError)


def _num(v) -> float | None:
    return v if v is None or isinstance(v, Hidden) else float(v)        # calc.apply_op hides what uses a hidden number


def _op_kwargs(info: policy.ModelInfo, ma: str, mb: str) -> dict:
    """calc.apply_op arguments from the two measures: abs_denominator only when both measures allow it (the
    safe side), change_unit only when both agree."""
    ea, eb = info._m.metric_ext[ma], info._m.metric_ext[mb]
    mode = "abs_denominator" if ea.negative_baseline_mode == eb.negative_baseline_mode == "abs_denominator" \
        else "suppress"
    return {"unit_a": ea.unit, "unit_b": eb.unit, "negative_baseline_mode": mode,
            "change_unit": ea.change_unit if ea.change_unit == eb.change_unit else "pct"}


def _strip(ir: IRv1, **update) -> IRv1:
    """The side as a plain engine query: compare / rank / share / having, and an order_by on a derived op, belong to
    the compare, not to the side (the stitched rows are filtered, ranked and ordered from the original sides). The side
    keeps its member order_by (the single-view engine refuses a derived one: deferred.single_view_code)."""
    member_order = [(m, d) for m, d in ir.order_by if "." in m]
    return ir.model_copy(update={"compare": None, "rank": None, "share": None, "having": [],
                                 "order_by": member_order, **update})


def _measure_type(info: policy.ModelInfo, mid: str, dialect: str) -> str:
    if dialect == "postgres":
        return "numeric"
    # T-SQL: verified in the client Fabric leg (amendment 7); an integer measure stays integer
    return "BIGINT" if info.field(mid).get("datatype") == "Integer" else "DECIMAL(38,6)"


async def run_crossview(engine, sides: list[IRv1], combine: CrossFactCombine, user: UserContext,
                        ctx: GatewayContext, *, today=None, requested_grain: str | None = None,
                        card: bool = False, by_position: bool = False) -> CrossViewResult:
    """`card`: this result is everything the user sees; no separate breakdown of a side follows (REQ-1).
    `by_position`: the sides come from period_sides.split_compare: exact dates, no limit, a missing side stays blank,
    the same measures on both. Time buckets are matched by their place in the period of their side, not by date (CMP-5)."""
    idx = list(combine.side_indices)
    # ---- 1. authorization of EVERY side before anything is compiled or computed (SEC-14)
    try:
        manifest = engine._manifest(ctx, user)
    except EngineRefusal as e:
        return CrossViewResult(e.status if e.status in ("policy_denied", "error") else "error", e.code)
    policies: dict[int, dict] = {}
    denied: dict[int, str] = {}
    for i in idx:
        try:
            policies[i] = rls.view_policies(manifest, user, sides[i].view, ctx.tenant_id)
        except rls.RlsRefusal as e:
            denied[i] = e.code
    if denied:
        return CrossViewResult("policy_denied", "policy_denied",
                               side_status={i: ("policy_denied" if i in denied else "not_run") for i in idx})
    # ---- 2. dispatch
    try:
        d = dispatch(sides, combine, manifest, requested_grain=requested_grain, dialect=engine.dialect,
                     paired=by_position)
    except CrossViewRefusal as e:
        return CrossViewResult("not_covered", e.code, offered_alternative=e.offered_alternative)
    # REQ-1: a part this path would drop is refused; a part of the question is named before the type of a measure
    codes = [c for i in idx if (c := deferred.cross_view_code(sides[i], combine, manifest, engine.dialect, d.case,
                                                              card=card)) is not None]
    if codes:
        code = next((c for c in codes if c != capabilities.CROSS_STOCK_ROWS), codes[0])
        return CrossViewResult("not_covered", code, case=d.case, side_status={j: "not_run" for j in idx})
    info = policy.get_model(manifest)
    if any(info.personal.protected(m) for i in idx for m in sides[i].dimensions):        # PRV-10; B7 says it first
        return CrossViewResult("not_covered", capabilities.MASKED_COMPARISON, case=d.case)
    if d.case in (1, 3):
        return await _run_totals(engine, sides, combine, user, ctx, today, d, info)
    if by_position and d.time_grain is not None:
        return await _run_by_position(engine, sides, combine, user, ctx, today, d, info)
    return await _run_stitched(engine, sides, combine, user, ctx, today, d, info, policies)


def _derived(info, combine, pairs, totals: dict[int, dict]) -> tuple[dict, dict]:
    metrics: dict[str, float | None] = {}
    labels: dict[str, str] = {}
    a, b = _ab(combine)
    for ma, mb in pairs:
        kw = _op_kwargs(info, ma, mb)
        for op in combine.ops:
            r, key = calc.apply_op(op, _num(totals[a][ma]), _num(totals[b][mb]), **kw), _op_key(op, ma, pairs)
            metrics[key] = r.value
            if r.label:
                labels[key] = r.label
    return metrics, labels


def _add_notes(res: CrossViewResult, notes) -> None:
    res.notes += [n for n in notes if n not in res.notes]


def _add_snapshot_note(res: CrossViewResult, side_notes: list[list[str]]) -> None:
    """MEA-6: one more note when the sides read different snapshot days; flow/notes.py shows it. Per side: the day, or
    the first and the last one (a time trend has one for each bucket)."""
    days = [sorted({n.split(_SNAPSHOT)[1] for n in notes if _SNAPSHOT in n}) for notes in side_notes]
    texts = [" to ".join(dict.fromkeys((d[0], d[-1]))) for d in days if d]
    if len({tuple(d) for d in days if d}) > 1:
        res.notes.append(f"different snapshot days: {' and '.join(texts)}")


def _needs_one_unit(sides, combine: CrossFactCombine) -> bool:
    """CUR-5: the sides are combined by an op, or a side is ranked or ordered by value."""
    return bool(combine.ops) or any(unit_guard.needs_one_unit(sides[i]) for i in combine.side_indices)


def _units_refused(res: CrossViewResult, sides, combine, found: list, d: Dispatch) -> bool:
    """Compare the units of the sides. True: refused, nothing of the result is left; else the units go on `res`. With
    several pairs each measure is compared only with itself, so two measures may have two currencies."""
    several = len(d.pairs) > 1
    code = unit_guard.joined_code(found, one_for_all=_needs_one_unit(sides, combine), each=several)
    if code is None:
        res.units = unit_guard.joined_units(found, each=several)
        return False
    res.status, res.error_code, res.side_totals = "not_covered", code, {}
    return True


async def _run_totals(engine, sides, combine, user, ctx, today, d: Dispatch, info) -> CrossViewResult:
    """Cases 1 and 3: one ungrouped scalar engine query per view (7A.3); the ops on those engine totals only."""
    res = CrossViewResult("ok", case=d.case, missing_key_policy=combine.missing_key_policy)
    found, side_notes = [], []
    for i in combine.side_indices:
        ir = _strip(sides[i], dimensions=[], time_grain=None, order_by=[], limit=None)
        er = await engine.run(ir, user, ctx, today=today)
        res.side_status[i] = er.status
        if er.status not in ("ok", "empty"):
            res.status = _side_failure(er.status)
            res.error_code = er.error_code or er.status
            res.side_totals, res.derived_metrics, res.notice = {}, {}, er.notice
            return res
        res.statements += 1
        _add_notes(res, er.notes)
        side_notes.append(er.notes)
        found.append(er.guard_units)
        row = er.rows[0] if er.rows else None
        res.side_totals[i] = {m: (row[er.columns.index(m)] if row is not None else None) for m in ir.measures}
    if _units_refused(res, sides, combine, found, d):       # before any derived value
        return res
    _add_snapshot_note(res, side_notes)
    res.derived_metrics, res.derived_labels = _derived(info, combine, d.pairs, res.side_totals)
    if all(v is None for t in res.side_totals.values() for v in t.values()):
        res.status = "empty"
    return res


def _side_sql(cq: CompiledQuery, ir: IRv1, slot_members: list[str], time_member: str | None,
              types: list[str], dialect: str, guard_ids: list[str]) -> SideSql:
    """SideSql from the engine's compiled query: the output alias of each key (in stitch key order) and measure."""
    aliases = [s.alias_or_name for s in sqlglot.parse_one(_blank(cq.cube_sql, dialect), read=dialect).selects]
    cols = list(cq.columns)
    if len(aliases) != len(cols):
        raise ValueError("compiled columns and select list differ")
    known = {*ir.dimensions, *ir.measures, *guard_ids}

    def alias(mid: str) -> str:
        if cols.count(mid) != 1:
            raise ValueError(f"column not found once: {mid}")
        return aliases[cols.index(mid)]

    keys = [alias(m) for m in slot_members]
    if time_member is not None:
        extra = [c for c in cols if c not in known]
        if len(extra) != 1:
            raise ValueError("time column not found once")
        keys.append(alias(extra[0]))
    return SideSql(cq.cube_sql, list(cq.cube_params), keys, [alias(m) for m in ir.measures], types,
                   [alias(g) for g in guard_ids], [_guard_type(g, dialect) for g in guard_ids])


def _guard_type(guard_id: str, dialect: str) -> str:
    """The SQL type of a hidden guard column (translate._guard_measures: two texts and a row count)."""
    if guard_id.endswith("__blank"):
        return "BIGINT"
    return "NVARCHAR(4000)" if dialect == "tsql" else "TEXT"


@dataclass(frozen=True)
class _Op:
    """One op column of the joined rows: its name, the columns of its two values and its calc.apply_op arguments."""
    key: str
    op: str
    a: int
    b: int
    kwargs: dict

    def of(self, row: tuple, number: Callable) -> calc.Derived:
        return calc.apply_op(self.op, number(row[self.a]), number(row[self.b]), **self.kwargs)


@dataclass(frozen=True)
class _Layout:
    """The columns of the joined rows: keys, the measures of each side, the flags in_<side>, the ops."""
    slots: list[list[str]]
    names: str
    key_cols: list[str]
    columns: list[str]
    ops: list[_Op]
    flag_at: int
    rank: Rank | None
    rank_at: int | None
    order_cols: list[tuple[int, bool]]


def _layout(info, sides, combine, d: Dispatch) -> _Layout:
    """Raises _ResultError for a rank or an order that the joined rows cannot follow."""
    idx = list(combine.side_indices)
    slots = _key_slots(info, [sides[i] for i in idx])
    order = d.shared_keys
    nk, names = len(order) + (1 if d.time_grain else 0), SIDE_NAMES[:len(idx)]
    key_cols = [sides[idx[0]].dimensions[slots[0].index(k)] for k in order]
    if d.time_grain:
        grain = translate.bucket_granularity(sides[idx[0]].model_copy(update={"time_grain": d.time_grain}), info.tenant)
        key_cols.append(f"{_time_dim(info, sides[idx[0]])}.{grain}")
    meas_cols = [f"{n}:{m}" for n, i in zip(names, idx) for m in sides[i].measures]
    flag_cols = [f"in_{n}" for n in names]
    at_a, at_b = (nk + meas_cols.index(f"{names[idx.index(i)]}:{sides[i].measures[0]}") for i in _ab(combine))
    ops = [_Op(_op_key(op, a, d.pairs), op, at_a + n, at_b + n, _op_kwargs(info, a, b))
           for n, (a, b) in enumerate(d.pairs) for op in _all_ops(sides, combine)]
    first_op = {o.op: o.key for o in reversed(ops)}         # a bare op in a rank or an order: of the first measure
    columns = [*key_cols, *meas_cols, *flag_cols, *(o.key for o in ops)]
    key_at = []                                     # per side: its member id -> stitched key position
    for pos, i in enumerate(idx):
        m = {sides[i].dimensions[slots[pos].index(k)]: j for j, k in enumerate(order)}
        if d.time_grain:
            m[_time_dim(info, sides[i])] = nk - 1
        key_at.append(m)
    # the rank of every compared side: all set ranks must be equal (never one picked), as for order_by
    ranked = [(n, sides[i].rank) for n, i in zip(names, idx) if sides[i].rank is not None]
    if any(r != ranked[0][1] for _, r in ranked):
        raise _ResultError("rank_conflict")
    rank_side, rank = ranked[0] if ranked else (None, None)
    rank_at = _rank_column(rank, columns, meas_cols, key_cols, rank_side, first_op) if rank is not None else None
    order_cols = _order_columns(sides, idx, names, columns, key_at, first_op)
    return _Layout(slots, names, key_cols, columns, ops, nk + len(meas_cols), rank, rank_at, order_cols)


async def _rows_apart(engine, sides, combine, user, ctx, today, d: Dispatch, info,
                      res: CrossViewResult) -> list[tuple] | None:
    """MEA-5: every side runs alone, as a normal question with its own row security and guard, and the complete results
    are joined by key. Rows as the stitch gives them: keys, measures of each side, in_<side> flags. None: refused or
    failed, `res` says why."""
    idx = list(combine.side_indices)
    slots = _key_slots(info, [sides[i] for i in idx])
    side_rows, found, side_notes = [], [], []
    for pos, i in enumerate(idx):
        ir = _strip(sides[i], time_grain=d.time_grain)
        er = await engine.run(ir, user, ctx, today=today)
        if er.truncated or er.error_code == "semi_additive_inner_truncated":
            res.status, res.error_code, res.truncated_sides = "not_covered", "cross_fact_truncated_v1_1", [i]
            return None
        if er.status not in ("ok", "empty"):
            _fail(res, i, er.status, er.error_code, er.notice)
            return None
        res.statements += 1
        _add_notes(res, er.notes)
        side_notes.append(er.notes)
        found.append(er.guard_units)
        wanted = [ir.dimensions[slots[pos].index(k)] for k in d.shared_keys]
        if d.time_grain:                            # the one column that is neither a dimension nor a measure
            wanted += [c for c in er.columns if c not in {*ir.dimensions, *ir.measures}]
        if er.rows and (len(wanted) != len(d.shared_keys) + bool(d.time_grain)
                        or any(er.columns.count(c) != 1 for c in [*wanted, *ir.measures])):
            _fail(res, i, "error", "crossview_side_sql_failed")
            return None
        at = [er.columns.index(c) for c in [*wanted, *ir.measures]] if er.rows else []
        side_rows.append([tuple(r[j] for j in at) for r in er.rows])
    if _units_refused(res, sides, combine, found, d):       # before any derived value
        return None
    _add_snapshot_note(res, side_notes)
    n_keys, widths = len(d.shared_keys) + bool(d.time_grain), [len(sides[i].measures) for i in idx]
    try:
        rows = python_merge(side_rows, [False] * len(idx), n_keys, widths)
    except CrossViewRefusal as e:
        res.status, res.error_code = "not_covered", e.code
        return None
    if combine.missing_key_policy == "zero_fill":           # as form_c, but a missing stock value is never 0
        at = n_keys
        for pos, (i, width) in enumerate(zip(idx, widths)):
            if info.metric_ext(sides[i].measures[0]).additivity != "semi_additive":
                rows = [r if r[pos - len(idx)] else r[:at] + (0,) * width + r[at + width:] for r in rows]
            at += width
    return rows


async def _run_stitched(engine, sides, combine, user, ctx, today, d: Dispatch, info, policies) -> CrossViewResult:
    """Case 2: truncation probe, compile each side, Form C, SEC-3 on the stitched text, one gateway statement. With a
    stock measure or a count of people: no probe and no stitch, the rows come from `_rows_apart`."""
    idx = list(combine.side_indices)
    dialect = engine.dialect
    res = CrossViewResult("ok", case=2, missing_key_policy=combine.missing_key_policy, grain_rollup=d.grain_rollup)
    side_irs = {i: _strip(sides[i], time_grain=d.time_grain) for i in idx}
    # a stock measure or a calculated rule has an outer query of its own, which cannot be a CTE of the stitch; a count of
    # people is protected by the engine on each side, and a stitched statement would hold the raw counts
    apart = any(sides[i].rules or capabilities.measure_type(info, m, dialect) == "stock"
                or info.personal.counts(m) is not None
                for i in idx for m in sides[i].measures)

    # ---- truncation guard: a side cut by its own limit is never stitched (7A.5 step 4, 14.3 #9)
    for i in idx:
        ir = side_irs[i]
        if ir.limit is None or apart:
            continue
        probe = await engine.run(ir.model_copy(update={"limit": ir.limit + 1}), user, ctx, today=today)
        if probe.status not in ("ok", "empty"):
            return _fail(res, i, probe.status, probe.error_code, probe.notice)
        res.statements += 1
        if probe.truncated or len(probe.rows) > ir.limit:      # the engine caps a probe at the row limit
            res.truncated_sides.append(i)
    if res.truncated_sides:
        res.status, res.error_code = "not_covered", "cross_fact_truncated_v1_1"
        return res

    # ---- every side gets an explicit Cube limit (never Cube's default, which could cut a side silently):
    # - a side without its own limit: the gateway row limit L. A side cut at L rows makes the stitched result reach
    #   L rows, which is refused below;
    # - a side with its own limit n (probed above): n + 1, and a side with more than n rows in the stitched result
    #   is refused below (the data changed after the probe).
    # Cube's own maximum row limit (CUBEJS_DB_QUERY_LIMIT; Cube's default 50000, not set by process.py) must not
    # cut a side first: LIMITS.semi_additive_inner_cap mirrors it, and a side limit above it is refused, fail closed.
    row_limit = LIMITS.gateway_row_limit
    cap = {i: (side_irs[i].limit if side_irs[i].limit is not None else row_limit) for i in idx}
    for i in idx:
        lim = row_limit if side_irs[i].limit is None else side_irs[i].limit + 1
        side_irs[i] = side_irs[i].model_copy(update={"limit": lim})
    over = [i for i in idx if side_irs[i].limit > LIMITS.semi_additive_inner_cap and not apart]
    if over:
        res.status, res.error_code, res.truncated_sides = "not_covered", "cross_fact_truncated_v1_1", over
        return res

    # ---- the stitched key columns, the ops and the rank / order targets: checked before anything runs
    try:
        lay = _layout(info, sides, combine, d)
        if d.time_grain and lay.rank is None and not lay.order_cols:     # a trend without an order of its own: by date
            lay = replace(lay, order_cols=[(len(lay.key_cols) - 1, False)])
    except _ResultError as e:
        res.status, res.error_code = "error", e.code
        return res
    slots, order, flag_at = lay.slots, d.shared_keys, lay.flag_at

    if apart:
        rows = await _rows_apart(engine, sides, combine, user, ctx, today, d, info, res)
        return res if rows is None else _finish(res, rows, lay, sides, combine)

    # ---- compile every side (RLS inside, SEC-3 per side in the engine)
    side_sql: list[SideSql] = []
    guards = [unit_guard.columns_of(info, sides[i].measures) for i in idx]
    guard_ids = [list(dict.fromkeys(c for g in gs for c in g.ids())) for gs in guards]
    for pos, i in enumerate(idx):
        ir = side_irs[i]
        plan = unit_guard.GuardPlan(guards[pos], unit_guard.needs_one_unit(sides[i]))
        hidden = {"guard": plan} if guards[pos] else {}
        try:
            cq = await asyncio.to_thread(engine.compile, ir, user, ctx, today=today, **hidden)
        except EngineRefusal as e:
            return _fail(res, i, e.status, e.code)
        if cq.personal is not None:                 # backstop: only `engine.run` protects the rows
            return _fail(res, i, "not_covered", capabilities.MASKED_COMPARISON)
        if cq.semi is not None:                     # backstop: Form C cannot hold a snapshot query
            res.status, res.error_code = "not_covered", capabilities.CROSS_STOCK_ROWS
            return res
        members = [ir.dimensions[slots[pos].index(k)] for k in order]
        types = [_measure_type(info, m, dialect) for m in ir.measures]
        try:
            side_sql.append(_side_sql(cq, ir, members, _time_dim(info, ir) if d.time_grain else None, types,
                                      dialect, guard_ids[pos]))
        except _STITCH_ERRORS:
            return _fail(res, i, "error", "crossview_side_sql_failed")

    try:
        sql, params = form_c(side_sql, dialect, missing_key_policy=combine.missing_key_policy)
    except _STITCH_ERRORS:
        return _fail(res, idx[0], "error", "crossview_stitch_failed")
    # ---- SEC-3 on the stitched text: every side CTE carries its own view's predicate
    merged: dict = {}
    for i in idx:
        for ds, pol in policies[i].items():
            if merged.setdefault(ds, pol) != pol:
                return _fail(res, i, "error", "sec3_policy_conflict")
    tables = {ds: ".".join(info._m.ds_ext[ds].ident.parts) for ds in merged}
    try:
        check_policy_sql(sql, params, dialect, merged, tables)
    except SqlCheckRefusal:
        res.status, res.error_code = "error", "sec3_check_failed"
        return res
    try:
        gsql, gparams = gateway_form(sql, params, dialect)
    except _STITCH_ERRORS:
        return _fail(res, idx[0], "error", "crossview_gateway_form_failed")
    views = list(dict.fromkeys(sides[i].view for i in idx))
    er = await engine.execute(CompiledQuery(gsql, gparams, dialect, views, (), sql, params), ctx)
    res.sql, res.params = er.sql, er.params
    if er.status not in ("ok", "empty"):
        res.status, res.error_code = "error", er.error_code
        return res
    res.statements += 1
    _add_notes(res, er.notes)
    if len(er.rows) >= row_limit:
        # the stitched result may be cut by the gateway row limit, or a side reached its explicit limit L: a
        # side's rows cannot be proven complete
        res.status, res.error_code, res.truncated_sides = "not_covered", "cross_fact_truncated_v1_1", idx
        return res

    rows = [tuple(r) for r in er.rows]
    # a side with its own limit that reached it now (data changed after the probe): refused, never stitched
    cut = [i for pos, i in enumerate(idx) if sum(1 for r in rows if r[flag_at + pos]) > cap[i]]
    if cut:
        res.status, res.error_code, res.truncated_sides = "not_covered", "cross_fact_truncated_v1_1", cut
        return res
    # ---- the guard: every side on its own, then the sides with each other; the hidden columns end here
    found, p = [], flag_at + len(idx)
    for pos, i in enumerate(idx):
        end = p + len(guard_ids[pos])
        plan = unit_guard.GuardPlan(guards[pos], unit_guard.needs_one_unit(sides[i]))
        code, *_, units = unit_guard.check_result(plan, guard_ids[pos], [r[p:end] for r in rows])
        if code is not None:
            return _fail(res, i, "not_covered", code)
        found.append(units)
        p = end
    if _units_refused(res, sides, combine, found, d):
        return res
    return _finish(res, [r[:flag_at + len(idx)] for r in rows], lay, sides, combine)


def _finish(res: CrossViewResult, rows: list[tuple], lay: _Layout, sides, combine) -> CrossViewResult:
    """The ops, the group filters, the rank and the order on the complete joined rows (keys, measures, flags)."""
    idx = list(combine.side_indices)
    nk, names, key_cols, columns, ops = len(lay.key_cols), lay.names, lay.key_cols, lay.columns, lay.ops
    flag_at, rank = lay.flag_at, lay.rank
    if any(any(k is None for k in r[:nk]) and sum(r[flag_at:flag_at + len(idx)]) > 1 for r in rows):
        res.null_handling.append("Rows with an empty (NULL) key on several sides are matched as one key.")
    derived = [[o.of(r, _num) for o in ops] for r in rows]
    rows = [r + tuple(shown(x.value, x.label) for x in dv) for r, dv in zip(rows, derived)]
    labels = [{o.key: x.label for o, x in zip(ops, dv) if x.label} for dv in derived]
    # the group filters of every side, then rank, then order_by, on the complete stitched result; the labels follow
    # their rows
    for n, i in zip(names, idx):
        for h in sides[i].having:
            op = next((o for o in ops if o.op == h.measure), None)          # of the first measure
            if op is not None:                                  # exact numbers: 0.3 - 0.1 is not less than 0.2
                values = [op.of(r, _exact).value for r in rows]
            else:
                values = [_exact(order_value(r[columns.index(f"{n}:{h.measure}")])) for r in rows]
            keep = [j for j, v in enumerate(values) if _passes(h, v)]
            rows, labels = [rows[j] for j in keep], [labels[j] for j in keep]
    perm = list(range(len(rows)))
    rank_n: dict[int, int] = {}
    if rank is not None:
        perm, rank_n = rank_rows(rows, lay.rank_at, rank, [key_cols.index(m) for m in rank.partition_by])
        columns = [*columns, "rank"]
    perm = _order(rows, perm, lay.order_cols)
    res.columns = columns
    res.rows = [rows[j] + ((rank_n[j],) if rank is not None else ()) for j in perm]
    res.row_labels = {pos: labels[j] for pos, j in enumerate(perm) if labels[j]}
    res.status = "ok" if res.rows else "empty"
    res.side_status = {i: "ok" for i in idx}
    return res


# ================================================================ two periods over time (v1.1 CMP-5)
def _bucket_day(value) -> date | None:
    return value.date() if isinstance(value, datetime) else value


def _empty_buckets(rows: list[tuple], nd: int, flag_at: int, exts: list[list], grids: list[list[date]],
                   today: date | None) -> list[tuple]:
    """A bucket without rows is 0 for a sum (CMP-5), as in a trend of one period (calc.gap_fill). It stays blank for
    every other kind of measure, for a NULL in the data, after today (no data yet), outside the period of the side, and
    when the side has no row at all for this line (CMP-4: a category on one side only)."""
    present = [{r[:nd] for r in rows if r[flag_at + pos]} for pos in range(len(exts))]
    out = []
    for r in rows:
        new, at = list(r), nd + 1
        for pos, (side, grid) in enumerate(zip(exts, grids)):
            n = r[nd]
            if not r[flag_at + pos] and r[:nd] in present[pos] and n is not None and 0 <= n < len(grid) \
                    and (today is None or grid[n] <= today):
                new[at:at + len(side)] = [0 if e is not None and e.additivity == "additive" else None for e in side]
            at += len(side)
        out.append(tuple(new))
    return out


async def _run_by_position(engine, sides, combine, user, ctx, today, d: Dispatch, info) -> CrossViewResult:
    """Case 2 for sides with their own dates. Each side runs alone and must be complete; the rows are joined on the
    dimensions and the position of the bucket. The time key column becomes one date column for each side (None: the
    period of that side has no such bucket)."""
    idx = list(combine.side_indices)
    res = CrossViewResult("ok", case=2, missing_key_policy=combine.missing_key_policy, grain_rollup=d.grain_rollup)
    times = [sides[i].time for i in idx]
    periods = [(t.start, t.end) if t is not None and t.kind == "absolute" else None for t in times]
    if None in periods and any(t != times[0] for t in times):       # no first day to count from
        res.status, res.error_code = "not_covered", "incompatible_grain"
        return res
    try:
        lay = _layout(info, sides, combine, d)
    except _ResultError as e:
        res.status, res.error_code = "error", e.code
        return res

    side_rows, found, side_notes = [], [], []       # each row: dimensions in key order, bucket, measures
    for pos, i in enumerate(idx):
        ir = _strip(sides[i], time_grain=d.time_grain, order_by=[], limit=None)
        er = await engine.run(ir, user, ctx, today=today)
        if er.error_code == "semi_additive_inner_truncated":
            res.truncated_sides.append(i)
            continue
        if er.status not in ("ok", "empty"):
            return _fail(res, i, er.status, er.error_code, er.notice)
        res.statements += 1
        res.side_status[i] = er.status
        _add_notes(res, er.notes)
        side_notes.append(er.notes)
        found.append(er.guard_units)
        if er.truncated:
            res.truncated_sides.append(i)
        extra = [c for c in er.columns if c not in {*ir.dimensions, *ir.measures}]
        if er.rows and len(extra) != 1:
            return _fail(res, i, "error", "crossview_side_sql_failed")
        members = [ir.dimensions[lay.slots[pos].index(k)] for k in d.shared_keys]
        at = [er.columns.index(c) for c in (*members, *extra, *ir.measures)] if er.rows else []
        side_rows.append([tuple(r[j] for j in at) for r in er.rows])
    if res.truncated_sides:
        res.status, res.error_code = "not_covered", "cross_fact_truncated_v1_1"
        return res
    if _units_refused(res, sides, combine, found, d):
        return res
    _add_snapshot_note(res, side_notes)

    nd, cal = len(d.shared_keys), bucket_calendar(sides[idx[0]], info.tenant.calendar)
    days = [_bucket_day(r[nd]) for rows in side_rows for r in rows if r[nd] is not None]
    if None in periods:                             # all time on every side: count from the first bucket of all
        periods = [(min(days), max(days) + timedelta(days=1))] * len(idx) if days else []
    grids = [buckets_of(*p, d.time_grain, cal) for p in periods] or [[]] * len(idx)
    try:
        placed = [[(*r[:nd], None if r[nd] is None else bucket_offset(r[nd], p[0], d.time_grain, cal), *r[nd + 1:])
                   for r in rows] for rows, p in zip(side_rows, periods)] if periods else side_rows
        # the names alone first: "abc" in one month and "ABC" in another month are still not told apart by guess
        merge_rows([list(dict.fromkeys(r[:nd] for r in rows)) for rows in placed], nd, [True] * len(idx))
        rows = merge_rows(placed, nd + 1, [True] * len(idx), [len(sides[i].measures) for i in idx])
    except ValueError:                              # a key that is not the start of a bucket of the period
        return _fail(res, idx[0], "error", "crossview_stitch_failed")
    except MergeRefusal as e:
        res.status, res.error_code = "not_covered", e.code
        return res
    # one line shows every bucket of the periods; not when a filter or a rule may have removed the bucket
    filtered = any(sides[i].having or sides[i].rules or any(info.kinds.get(f.member) == "time_dimension" for f in sides[i].filters)
                   for i in idx)
    if rows and not nd and not filtered:
        have = {r[0] for r in rows}
        width = lay.flag_at - 1
        rows += [(n, *[None] * width, *[0] * len(idx)) for n in range(max(map(len, grids))) if n not in have]
    if not filtered:
        rows = _empty_buckets(rows, nd, lay.flag_at, [[info.metric_ext(m) for m in sides[i].measures] for i in idx], grids,
                              today)
    series = {key: n for n, key in enumerate(dict.fromkeys(r[:nd] for r in rows))}
    rows.sort(key=lambda r: (series[r[:nd]], r[nd] is None, r[nd] or 0))        # time order, line by line

    res = _finish(res, rows, lay, sides, combine)
    dates = [dict(enumerate(grid)) for grid in grids]
    res.columns = [*res.columns[:nd], *(f"{n}:{SIDE_BUCKET}" for n in lay.names), *res.columns[nd + 1:]]
    res.rows = [(*r[:nd], *(g.get(r[nd]) for g in dates), *r[nd + 1:]) for r in res.rows]
    return res


def _side_failure(status: str) -> str:
    """The status of the whole result when one side failed: a refusal stays a refusal, the rest is an error."""
    return status if status in ("policy_denied", "not_covered") else "error"


def _fail(res: CrossViewResult, side: int, status: str, code: str | None, notice: str | None = None) -> CrossViewResult:
    res.side_status[side] = status
    res.status = _side_failure(status)
    res.error_code, res.notice = code or status, notice
    res.rows, res.row_labels, res.derived_metrics = [], {}, {}
    return res


def _exact(v) -> Decimal | None:
    return v if v is None or isinstance(v, Hidden) else Decimal(str(v))


_COMPARE = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt, "lte": operator.le, "eq": operator.eq,
            "neq": operator.ne}


def _passes(h: Having, value: Decimal | None) -> bool:
    """One group filter on one value. A blank value passes only "not equal" (product NULL rule)."""
    if value is None:
        return h.op == "neq"
    limits = [_exact(x) for x in h.values]
    return limits[0] <= value <= limits[1] if h.op == "between" else _COMPARE[h.op](value, limits[0])


def _rank_column(rank, columns: list[str], meas_cols: list[str], key_cols: list[str], side: str | None,
                 first_op: dict[str, str]) -> int:
    """The stitched column that `rank.by` names (a measure of the ranking side `side` first); every partition_by
    member must be a stitched key. `first_op`: op -> its first column."""
    unknown = [m for m in rank.partition_by if m not in key_cols]
    if unknown:
        raise _ResultError("rank_partition_unknown", f"not a stitched key: {unknown}")
    by = first_op.get(rank.by, rank.by)
    if by in columns:
        return columns.index(by)
    if f"{side}:{rank.by}" in meas_cols:
        return columns.index(f"{side}:{rank.by}")
    hits = [c for c in meas_cols if c.split(":", 1)[1] == rank.by]
    if not hits:
        raise _ResultError("rank_by_unknown", f"not a stitched column: {rank.by}")
    return columns.index(hits[0])


def _order_columns(sides, idx, names, columns, key_at, first_op: dict[str, str]) -> list[tuple[int, bool]]:
    """(column, descending) of the IR order_by, applied on the complete stitched result: a stitched key (a
    dimension or the time dimension of the side), a derived op, or a measure of the side that orders. Sides that
    order differently are refused, never one picked; a name that is not a stitched column is refused."""
    found: list[tuple[int, bool]] | None = None
    for pos, (n, i) in enumerate(zip(names, idx)):
        if not sides[i].order_by:
            continue
        cols = []
        for mid, direction in sides[i].order_by:
            if mid in key_at[pos]:
                at = key_at[pos][mid]
            elif mid in first_op:                               # a derived op column (diff, pct_diff, ...)
                at = columns.index(first_op[mid])
            elif f"{n}:{mid}" in columns:
                at = columns.index(f"{n}:{mid}")
            else:
                raise _ResultError("order_by_unknown", f"not a stitched column: {mid}")
            cols.append((at, direction == "desc"))
        if found is not None and cols != found:
            raise _ResultError("order_by_conflict", "the compared sides order the result differently")
        found = cols
    return found or []


def _order(rows, perm: list[int], order_cols: list[tuple[int, bool]]) -> list[int]:
    """Stable sorts from the last order key to the first; NULLs last in both directions."""
    for at, desc in reversed(order_cols):
        perm = _sorted_nulls_last(rows, perm, at, desc)
    return perm


# ================================================================ Python merge (7A.5 step 4)
def python_merge(side_rows: list[list[tuple]], side_truncated: list[bool], key_count: int,
                 widths: list[int] | None = None) -> list[tuple]:
    """7A.5 step 4: allowed only when no side is truncated; else CrossViewRefusal(cross_fact_truncated_v1_1). Keys
    are matched by merge_keys.merge_rows (CMP-8), which refuses keys that differ only by case or end spaces."""
    try:
        return merge_rows(side_rows, key_count, [not t for t in side_truncated], widths)
    except MergeRefusal as e:
        raise CrossViewRefusal(e.code, e.detail) from e
