"""B7: questions about personal data that are refused (spec 5.2 and 5.3, PRV-6 to PRV-10, PRV-17). It reads the plan
and the model only, never a value, so the answer is the same whether the person exists or not. Which column is
protected: s1/personal.py."""
from __future__ import annotations

from collections.abc import Sequence

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.engine import capabilities


def _filters(ir: IRv1) -> list[str]:
    compared = [*ir.compare.filter_left, *ir.compare.filter_right] if ir.compare is not None else []
    return [f.member for f in [*ir.filters, *compared]]


def check(info, sq: PlannedSubQuestion, plans: Sequence[IRv1]) -> str | None:
    """The refusal code of a card, or None. `plans`: its query plans and the plans of its clarify options."""
    p = info.personal
    if not p.active:
        return None
    dv = sq.distinct_values
    looked_up = [m for ir in plans for m in [*_filters(ir), *(m for m, _ in ir.order_by)]]
    if dv is not None:
        looked_up += [dv.dimension, *(f.member for f in dv.filters)]
    if any(p.protected(m) for m in looked_up):
        return capabilities.NO_PERSONAL_FILTER
    groups = [m for ir in plans for m in [*(ir.rank.partition_by if ir.rank is not None else ()),
                                          *([ir.share.by] if ir.share is not None else ())] if p.protected(m)]
    splits = [m for ir in plans for m in ir.dimensions if p.protected(m)]
    if any(p.kind(m) != "mask" for m in [*splits, *groups]):
        return capabilities.COUNT_ONLY
    if any(p.person_key(m) is None for m in [*splits, *groups]):
        return capabilities.MASK_NEEDS_KEY
    two_sides = (sq.combine is not None or sq.combine_request is not None or sq.route == "why"
                 or any(ir.compare is not None for ir in plans if any(p.protected(m) for m in ir.dimensions)))
    # people with the same masked text would be one group
    in_groups = any(p.protected(m) for ir in plans if ir.rank is not None for m in ir.rank.partition_by)
    if in_groups or splits and two_sides:
        return capabilities.MASKED_COMPARISON
    for ir in plans:
        counts_people = any(p.counts(m) is not None for m in ir.measures)
        if any(p.separates_small_groups(h) if info.is_metric(h.measure) else counts_people for h in ir.having):
            return capabilities.SMALL_GROUP_FILTER
    return None
