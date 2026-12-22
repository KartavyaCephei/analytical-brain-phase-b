"""One comparison inside one query plan -> two sides for run_crossview, and the joined result -> the columns of the plan
(v1.1 CMP-2, CMP-3). The only place that says what the two sides are: a compared card (turn.py) and "why"
(rca/tools.py) use it. Pure: no SQL and no dates of its own; B6 gives the two periods."""
from __future__ import annotations

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CrossFactCombine
from phase_b.engine.crossview import SIDE_BUCKET, CrossViewResult
from phase_b.flow.b10_shape import TIME_KEY, baseline_col, derived_key
from phase_b.flow.b6_resolve import ResolvedCompare, exact_range

DEFAULT_OPS = ("diff", "pct_diff")          # CMP-3: no op asked


def split_compare(ir: IRv1, compare: ResolvedCompare) -> tuple[list[IRv1], CrossFactCombine]:
    """Side 0 = the asked side (current period, period A, filter_left), side 1 = the baseline. The row limit is for the
    joined rows (to_compare_rows): on a side it would cut categories that the other side has. The joined rows are
    filtered by value (having), ranked and ordered by side 0 only."""
    asked = ir.compare
    if asked.kind == "segments":
        periods, own_dims = (compare.current, compare.current), (None, None)
        filters = (asked.filter_left, asked.filter_right)
    else:
        periods, filters = (compare.current, compare.previous), ([], [])
        own_dims = tuple(p.time_dim if p is not None else None for p in (asked.period_a, asked.period_b)) \
            if asked.kind == "arbitrary_periods" else (None, None)
    plan_dim = ir.time.time_dim if ir.time is not None else None
    sides = [ir.model_copy(update={"compare": None, "limit": None, "filters": [*ir.filters, *own],
                                   "time": exact_range(period, dim or plan_dim)})
             for period, dim, own in zip(periods, own_dims, filters)]
    sides[1] = sides[1].model_copy(update={"having": [], "rank": None, "order_by": []})
    return sides, CrossFactCombine(side_indices=[0, 1], baseline_side_index=1, ops=list(asked.ops or DEFAULT_OPS),
                                   row_level_requested=True)


def to_compare_rows(res: CrossViewResult, ir: IRv1) -> tuple[list[str], list[tuple]]:
    """Columns: the dimensions, each `<measure>`, each `<measure>__baseline`, each `<op>:<measure>`. A category on one
    side only keeps None on the other side (CMP-4). A trend has the time bucket after the dimensions, and the bucket
    of the baseline period beside it (CMP-9); two segments have the same dates, so one column."""
    names = {**{f"a:{m}": m for m in ir.measures}, **{f"b:{m}": baseline_col(m) for m in ir.measures},
             **{op: derived_key(op, ir.measures[0]) for op in ir.compare.ops or DEFAULT_OPS}}
    if res.case == 2:
        names[f"a:{SIDE_BUCKET}"] = TIME_KEY
        if ir.compare.kind != "segments":
            names[f"b:{SIDE_BUCKET}"] = baseline_col(TIME_KEY)
        keep = [i for i, c in enumerate(res.columns) if c in ir.dimensions or c in names]
        return [names.get(res.columns[i], res.columns[i]) for i in keep], \
            [tuple(r[i] for i in keep) for r in res.rows[:ir.limit]]
    current, previous = res.side_totals[0], res.side_totals[1]
    return list(names.values()), [(*(current[m] for m in ir.measures), *(previous[m] for m in ir.measures),
                                   *res.derived_metrics.values())]
