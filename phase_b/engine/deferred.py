"""Features that are not built yet and must be refused loudly, never ignored (owner decisions, 19 Dec 2026).

- `having`: the engine does not apply IRv1.having yet -> deferred_feature:having.
- fiscal quarter / year buckets: Cube groups quarters and years by the calendar year, so on a tenant whose fiscal year
  does not start in January the buckets would be wrong -> deferred_feature:fiscal_buckets. A fiscal time RANGE
  (filter) is resolved by translate.resolve_range and is not affected.
- a time filter with more than one value (other than `between`): Cube turns a time filter into ONE date range of its
  first value, so the other values would be lost -> deferred_feature:time_filter_multi_value. A single-value
  gt / gte / lt / lte / eq / in is exact (`> day 23:59:59.999`, `>= day 00:00`, ...) and is kept.
Used by the single-view engine (CubeEngine.compile) and by the cross-view dispatch, before any Cube request.

`single_view_code` adds what only the single-view engine cannot do (the cross-view path builds these itself from the
sides, so the dispatch must not refuse them):
- a compare inside one view (one plan): the translator has no compare -> deferred_feature:single_view_compare;
- a rank the engine cannot order by (built: Top N by ONE selected measure, no partition, no time grain; B10 cuts N
  with the rank mode) and an order_by on a derived column -> deferred_feature:rank_* / order_by_derived."""
from __future__ import annotations

from phase_b.contracts.ir import IRv1
from phase_b.index import policy

HAVING = "deferred_feature:having"
FISCAL_BUCKETS = "deferred_feature:fiscal_buckets"
TIME_FILTER_MULTI_VALUE = "deferred_feature:time_filter_multi_value"
SINGLE_VIEW_COMPARE = "deferred_feature:single_view_compare"
RANK_PARTITION = "deferred_feature:rank_partition"
RANK_BY_DERIVED = "deferred_feature:rank_by_derived"
RANK_BY_NOT_SELECTED = "deferred_feature:rank_by_not_selected"
RANK_WITH_TIME_GRAIN = "deferred_feature:rank_with_time_grain"
ORDER_BY_DERIVED = "deferred_feature:order_by_derived"


def deferred_code(ir: IRv1, manifest: dict) -> str | None:
    """The refusal code for a feature of `ir` that is not built, or None."""
    if ir.having:
        return HAVING
    info = policy.get_model(manifest)
    if ir.time_grain in ("quarter", "year") and info.tenant.calendar.fiscal_year_start_month != 1:
        return FISCAL_BUCKETS
    defaults = [df.filter for df in info.views[ir.view].ext.default_filters] if ir.view in info.views else []
    for f in [*ir.filters, *defaults]:                       # the view's default filters go through the same filter
        if info.kinds.get(f.member) == "time_dimension" and f.op != "between" and \
                len([v for v in f.values if v is not None]) > 1:
            return TIME_FILTER_MULTI_VALUE
    return None


def single_view_code(ir: IRv1, manifest: dict) -> str | None:
    """The refusal code for a part of `ir` that the SINGLE-VIEW engine would drop, or None (see the module text)."""
    if ir.compare is not None:
        return SINGLE_VIEW_COMPARE
    rank = ir.rank
    if rank is not None:
        if rank.partition_by:
            return RANK_PARTITION
        if "." not in rank.by:                       # a Derived op name (diff, pct_diff, ...): no single-view column
            return RANK_BY_DERIVED
        if rank.by not in ir.measures:
            return RANK_BY_NOT_SELECTED
        if ir.time_grain is not None:
            return RANK_WITH_TIME_GRAIN
    if any("." not in member for member, _ in ir.order_by):
        return ORDER_BY_DERIVED
    return None
