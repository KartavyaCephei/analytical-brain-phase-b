"""STEP 5: the three read-only B11 tools (spec 6, 14.5; design step5_design.md).

Every handler is sync (an adapter may call it in a worker thread), runs the async engine on `rc.loop` with
run_coroutine_threadsafe, checks every member against the user's policy BEFORE any statement, and returns a plain
dict observation. Errors and empty results are observations, never exceptions. Values come only from the engine."""
from __future__ import annotations

import asyncio
import concurrent.futures
from dataclasses import dataclass, field
from datetime import date

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CrossFactCombine
from phase_b.contracts.run import QueryRun
from phase_b.engine import calc, crossview, unit_guard
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.hidden import NOT_SHOWN, Hidden, number, shown
from phase_b.engine.period_sides import split_compare
from phase_b.flow import b6_resolve
from phase_b.flow.disclosures import NOTE
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.notes import rule_note
from phase_b.gateway.gateway import GatewayContext
from phase_b.index import policy
from phase_b.llm.tools import ToolSpec

TOOL_NAMES = ("compare_periods", "slice_by_dimension", "decompose_metric")
MAX_TOP_N = 10
CAP = "statement_cap_exceeded"


@dataclass
class RcaContext:
    engine: CubeEngine
    ctx: LoadedContext
    gctx: GatewayContext
    loop: asyncio.AbstractEventLoop
    baseline: IRv1
    today: date
    runs: list[QueryRun] = field(default_factory=list)
    stop: str | None = None


# ---------------------------------------------------------------- helpers
def _invalid() -> dict:
    return {"error": "invalid_args"}


def _text(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _args_ok(args, required: dict) -> bool:
    """Exactly the required keys (no extra), each of the given type; a bool is never an int."""
    if not isinstance(args, dict) or set(args) != set(required):
        return False
    for k, t in required.items():
        v = args[k]
        if t is str and not _text(v):
            return False
        if t is int and (not isinstance(v, int) or isinstance(v, bool)):
            return False
    return True


def _call(rc: RcaContext, coro):
    fut = asyncio.run_coroutine_threadsafe(coro, rc.loop)
    try:
        return fut.result(LIMITS.max_wall_clock_seconds)
    except concurrent.futures.TimeoutError:
        fut.cancel()
        return None


def _allowed(rc: RcaContext, member: str) -> bool:
    mv = policy.member_views(rc.ctx.manifest, rc.ctx.user)
    return rc.baseline.view in mv.get(member, [])


def _dimension_allowed(rc: RcaContext, dim: str) -> bool:
    info = policy.get_model(rc.ctx.manifest)
    if info.kinds.get(dim) != "dimension" or not _allowed(rc, dim):
        return False
    return info.personal.kind(dim) == "allow"


def _sides(rc: RcaContext, measures: list[str], dims: list[str]) -> list[IRv1] | None:
    """`measures` by `dims` in the two periods of the baseline compare; None without two periods."""
    b = rc.baseline
    if b.compare is None:
        return None
    try:
        cal = b6_resolve.calendar_of(rc.ctx.settings)
        rcmp = b6_resolve.resolve_compare(b.compare, b.time, cal, rc.today)
    except b6_resolve.ResolveError:
        return None
    if rcmp.current is None or rcmp.previous is None:
        return None
    ir = IRv1(view=b.view, measures=measures, dimensions=dims, time=b.time, filters=b.filters, compare=b.compare,
              rules=b.rules)
    return split_compare(ir, rcmp)[0]


def periods_of(rc: RcaContext) -> list[TimeRange]:
    """The two periods with exact dates, the asked one first; empty without two periods."""
    return [side.time for side in _sides(rc, rc.baseline.measures, []) or ()]


def _record(rc: RcaContext, ir: IRv1, status: str, *, sql=None, statements=0, code=None, notes=()) -> int:
    """params are never kept: a deny-rule value is a bind parameter and must not reach the answer card.
    Returns the index of the run, so that the tool can add the observation numbers (_numbers)."""
    rc.runs.append(QueryRun(run_id=f"rca_{len(rc.runs) + 1}", sub_question_id="rca", purpose="rca_step", ir=ir,
                            sql=sql, params=None, statements=statements, rows_meta=None, shape=None,
                            status=status, error_code=code, derived_labels=rule_note(notes)))
    return len(rc.runs) - 1


def _numbers(rc: RcaContext, i: int, values: dict) -> None:
    """The numbers of the observation on run i (derived_metrics), so that the number check can see them. A hidden
    number has no value there, only its text."""
    run = rc.runs[i]
    rc.runs[i] = run.model_copy(update={
        "derived_metrics": {**run.derived_metrics, **{str(k): _num(number(v)) for k, v in values.items()}},
        "derived_labels": {**run.derived_labels, **_hidden_labels(rc, values)}})


def _hidden_labels(rc: RcaContext, values: dict) -> dict[str, str]:
    """The text of each hidden number, and the note that says why (PRV-18)."""
    found = {str(k): v for k, v in values.items() if isinstance(v, Hidden)}
    n = policy.get_model(rc.ctx.manifest).personal.smallest_group
    return found | {f"{NOTE}small_groups": str(n)} if found else {}


def _error(rc: RcaContext, code: str | None) -> dict:
    code = code or "error"
    if code == CAP or code in unit_guard.CODES:         # no more steps; the guard also refuses the card (turn.py)
        rc.stop = code
    return {"error": code}


def _num(v) -> float | Hidden | None:
    return v if v is None or isinstance(v, Hidden) else float(v)


def _diff(a, b, **kw):
    d = calc.apply_op("diff", a, b, **kw)
    return shown(d.value, d.label)


async def _totals(rc: RcaContext, sides: list[IRv1]):
    """Ungrouped engine totals of both periods (crossview case 1)."""
    combine = CrossFactCombine(side_indices=[0, 1], baseline_side_index=1)
    return await crossview.run_crossview(rc.engine, sides, combine, rc.ctx.user, rc.gctx, today=rc.today)


def _totals_of(res, measures: list[str]) -> dict[str, tuple[float | None, float | None]]:
    return {m: (_num(res.side_totals[0].get(m)), _num(res.side_totals[1].get(m))) for m in measures}


# ---------------------------------------------------------------- tools
def compare_periods(rc: RcaContext, args: dict) -> dict:
    if not _args_ok(args, {"measure": str}):
        return _invalid()
    m = args["measure"]
    if not _allowed(rc, m):
        return {"error": "member_not_allowed"}
    sides = _sides(rc, [m], [])
    if sides is None:
        return {"error": "no_baseline_periods"}
    res = _call(rc, _totals(rc, sides))
    if res is None:
        return {"error": "timeout"}
    ri = _record(rc, sides[0], res.status, statements=res.statements, code=res.error_code, notes=res.notes)
    if res.status not in ("ok", "empty"):
        return _error(rc, res.error_code)
    a, b = _totals_of(res, [m])[m]
    if a is None and b is None:
        return {"result": "empty"}
    info = policy.get_model(rc.ctx.manifest)
    ext = info.metric_ext(m)
    kw = {"unit_a": ext.unit, "unit_b": ext.unit, "change_unit": ext.change_unit,
          "negative_baseline_mode": ext.negative_baseline_mode}
    pct = calc.apply_op("pct_diff", a, b, **kw)
    diff, change = _diff(a, b, **kw), shown(pct.value, pct.label)
    _numbers(rc, ri, {"a": a, "b": b, "diff": diff, "pct_diff": change})
    ta, tb = (s.time for s in sides)
    return {"measure": m, "period_a": [ta.start.isoformat(), ta.end.isoformat()],
            "period_b": [tb.start.isoformat(), tb.end.isoformat()], "a": a, "b": b,
            "diff": diff, "pct_diff": change, "pct_label": pct.label}


def slice_by_dimension(rc: RcaContext, args: dict) -> dict:
    if not _args_ok(args, {"measure": str, "dimension": str, "top_n": int}) or not 1 <= args["top_n"] <= MAX_TOP_N:
        return _invalid()
    m, dim, n = args["measure"], args["dimension"], args["top_n"]
    if not _allowed(rc, m) or not _dimension_allowed(rc, dim):
        return {"error": "member_not_allowed"}
    sides, totals = _sides(rc, [m], [dim]), _sides(rc, [m], [])
    if sides is None:
        return {"error": "no_baseline_periods"}
    combine = CrossFactCombine(side_indices=[0, 1], ops=["diff"], missing_key_policy="zero_fill",
                               baseline_side_index=1)
    res = _call(rc, crossview.run_crossview(rc.engine, sides, combine, rc.ctx.user, rc.gctx, today=rc.today))
    if res is None:
        return {"error": "timeout"}
    si = _record(rc, sides[0], res.status, sql=res.sql, statements=res.statements, code=res.error_code, notes=res.notes)
    if res.status not in ("ok", "empty"):
        return _error(rc, res.error_code)
    if not res.rows:
        return {"result": "empty"}
    # a stitched row: key, a, b, in_a, in_b, diff; ranked by ABS(delta) over the complete stitched result
    rows = [{"value": r[0], "a": _num(r[1]), "b": _num(r[2]), "delta": _num(r[-1])} for r in res.rows]
    rows.sort(key=lambda r: -abs(number(r["delta"]) or 0.0))
    tot = _call(rc, _totals(rc, totals))
    if tot is None:
        return {"error": "timeout"}
    _record(rc, totals[0], tot.status, statements=tot.statements, code=tot.error_code, notes=tot.notes)
    if tot.status not in ("ok", "empty"):
        return _error(rc, tot.error_code)
    # the total and the other rows would give one hidden count by a subtraction
    total_a, total_b = (NOT_SHOWN if any(isinstance(r[k], Hidden) for r in rows) else v
                        for k, v in zip("ab", _totals_of(tot, [m])[m]))
    _numbers(rc, si, {**{f"delta:{r['value']}": r["delta"] for r in rows[:n]},
                      **{f"a:{r['value']}": r["a"] for r in rows[:n]},
                      **{f"b:{r['value']}": r["b"] for r in rows[:n]}, "total_a": total_a, "total_b": total_b})
    return {"measure": m, "dimension": dim, "rows": rows[:n], "total_a": total_a, "total_b": total_b,
            "truncated": len(rows) > n}


def decompose_metric(rc: RcaContext, args: dict) -> dict:
    if not _args_ok(args, {"measure": str}):
        return _invalid()
    m = args["measure"]
    if not _allowed(rc, m):
        return {"error": "member_not_allowed"}
    ext = policy.get_model(rc.ctx.manifest).metric_ext(m)
    if ext is None or not ext.drivers:
        return {"result": "no driver tree defined", "fallback": "slice_by_dimension"}
    drivers = [d for d in ext.drivers if _allowed(rc, d)]          # a driver the user may not see is omitted
    if not drivers:
        return {"components": [], "paired": []}
    sides = _sides(rc, drivers, [])
    if sides is None:
        return {"error": "no_baseline_periods"}
    res = _call(rc, _totals(rc, sides))
    if res is None:
        return {"error": "timeout"}
    ri = _record(rc, sides[0], res.status, statements=res.statements, code=res.error_code, notes=res.notes)
    if res.status not in ("ok", "empty"):
        return _error(rc, res.error_code)
    if res.status == "empty":
        return {"result": "empty"}
    vals = _totals_of(res, drivers)
    comps = [{"member": d, "a": a, "b": b, "delta": _diff(a, b)}
             for d, (a, b) in vals.items()]
    _numbers(rc, ri, {f"{k}:{c['member']}": c[k] for c in comps for k in ("a", "b", "delta")})
    paired = []
    if ext.ratio:                                   # ratio = bare measure names (numerator, denominator)
        found = [next((d for d in drivers if d.split(".", 1)[-1] == n), None) for n in ext.ratio]
        paired = [found] if all(found) else []
    return {"components": comps, "paired": paired}


# ---------------------------------------------------------------- the tool set
def _schema(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def make_tools(rc: RcaContext) -> list[ToolSpec]:
    s = {"type": "string"}
    return [
        ToolSpec("compare_periods", "Compare one measure between the two periods of the question: values, "
                 "difference and percent change.", _schema(measure=s), lambda a: compare_periods(rc, a)),
        ToolSpec("slice_by_dimension", "Break the change of one measure down by one dimension: the values with "
                 "the largest absolute change (top_n, at most 10), with the totals of both periods.",
                 _schema(measure=s, dimension=s, top_n={"type": "integer", "minimum": 1, "maximum": MAX_TOP_N}),
                 lambda a: slice_by_dimension(rc, a)),
        ToolSpec("decompose_metric", "Split a measure into its drivers (its driver tree) for the two periods.",
                 _schema(measure=s), lambda a: decompose_metric(rc, a)),
    ]
