"""Features that are not built yet and must be refused loudly, never ignored (owner decisions, 19 Dec 2026).

- `having`: the engine does not apply IRv1.having yet -> deferred_feature:having.
- fiscal quarter / year buckets: Cube groups quarters and years by the calendar year, so on a tenant whose fiscal year
  does not start in January the buckets would be wrong -> deferred_feature:fiscal_buckets. A fiscal time RANGE
  (filter) is resolved by translate.resolve_range and is not affected.
Used by the single-view engine (CubeEngine.compile) and by the cross-view dispatch, before any Cube request.

`single_view_code` adds what only the single-view engine cannot do (the cross-view path builds these itself from the
sides, so the dispatch must not refuse them):
- a compare inside one view (one plan): the translator has no compare -> deferred_feature:single_view_compare."""
from __future__ import annotations

from phase_b.contracts.ir import IRv1
from phase_b.index import policy

HAVING = "deferred_feature:having"
FISCAL_BUCKETS = "deferred_feature:fiscal_buckets"
SINGLE_VIEW_COMPARE = "deferred_feature:single_view_compare"


def deferred_code(ir: IRv1, manifest: dict) -> str | None:
    """The refusal code for a feature of `ir` that is not built, or None."""
    if ir.having:
        return HAVING
    if ir.time_grain in ("quarter", "year") and \
            policy.get_model(manifest).tenant.calendar.fiscal_year_start_month != 1:
        return FISCAL_BUCKETS
    return None


def single_view_code(ir: IRv1, manifest: dict) -> str | None:
    """The refusal code for a part of `ir` that the SINGLE-VIEW engine would drop, or None (see the module text)."""
    if ir.compare is not None:
        return SINGLE_VIEW_COMPARE
    return None
