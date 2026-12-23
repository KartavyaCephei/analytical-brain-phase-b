"""The date of a number (onboarding item 17, spec block C 1.4). A measure is read by its declared date, else by the
default date of the area. A plan with two such dates becomes one plan for each (`split`, before B6); B6 puts the date
in each plan and writes the sentences for "how made" (`of_plan`)."""
from __future__ import annotations

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.engine import capabilities
from phase_b.flow import b7_gates
from phase_b.flow.disclosures import TEXTS
from phase_b.flow.naming import display_name
from phase_b.index import policy

SPLIT_TEXT = ("{a} and {b} use different dates and cannot be calculated together in this way. "
              "Please ask for them separately.")
OWN_DATE_TEXT = "{measure} has its own date, {date}. A calculation by that date is not supported yet."


def _declared(info: policy.ModelInfo, used: list[str]) -> dict[str, str]:
    """The planner's plan is not checked yet: an unknown id has no date (B7 refuses it)."""
    return {m: d for m in used if (d := getattr(info.metric_ext(m), "date", None)) is not None}


def _asked(info: policy.ModelInfo, ir: IRv1, declared: dict[str, str]) -> str | None:
    """The date that the user asked for: neither the default date of the area nor the declared date of a used
    measure (SRP-42)."""
    ext = info.views[ir.view].ext
    not_asked = {ext.default_time_dim, *declared.values()}
    if ext.default_time_range is not None:
        not_asked.add(ext.default_time_range.time_dim)
    periods = [ir.time, *((ir.compare.period_a, ir.compare.period_b) if ir.compare else ())]
    return next((p.time_dim for p in periods if p is not None and p.time_dim and p.time_dim not in not_asked), None)


def with_date(ir: IRv1, date: str | None) -> IRv1:
    """The plan with every period of it dated by `date` (None: the default date of the area)."""
    update: dict = {}
    if ir.time is not None:
        update["time"] = ir.time.model_copy(update={"time_dim": date})
    if ir.compare is not None:
        periods = {k: p.model_copy(update={"time_dim": date}) for k in ("period_a", "period_b")
                   if (p := getattr(ir.compare, k)) is not None}
        update["compare"] = ir.compare.model_copy(update=periods)
    return ir.model_copy(update=update)


def of_plan(info: policy.ModelInfo, ir: IRv1) -> tuple[str | None, list[str]]:
    """(the date of this plan, the sentences for "how made") for a plan that `split` let through. (None, []) when no
    used measure declares a date, or no date matters (SRP-41): the plan is then left as it is."""
    used = b7_gates._used_measures(info, [ir]) if ir.view in info.views else []
    declared = _declared(info, used)
    if not declared or not b7_gates._dates_used(info, ir):
        return None, []
    date = _asked(info, ir, declared) or declared.get(used[0], info.views[ir.view].ext.default_time_dim)
    notes = [TEXTS["date_of_measure" if own == date else "date_asked"].format(
        measure=display_name(info, measure), declared=display_name(info, own), date=display_name(info, own),
        asked=display_name(info, date)) for measure, own in declared.items()]
    return date, notes


def split(info: policy.ModelInfo, user, sq: PlannedSubQuestion) -> PlannedSubQuestion | b7_gates.Refused:
    """The card with one plan for each date, or a refusal. Called before B6; the caller shows a refusal only after the
    policy check of B7 on the given plan."""
    from phase_b.flow import plan_build             # plan_build -> B7, which is above B6 in the import order

    general = b7_gates.Refused(b7_gates.GENERAL, capabilities.SENTENCES[b7_gates.GENERAL])
    visible = policy.member_views(info, user)
    plans: list[IRv1] = []
    too_many: b7_gates.Refused | None = None
    for ir in sq.query_plans:
        used = b7_gates._used_measures(info, [ir]) if ir.view in info.views else []
        declared = _declared(info, used)
        if not declared:
            plans.append(ir)
            continue
        default = info.views[ir.view].ext.default_time_dim
        hidden_date = any(ir.view not in visible.get(d, []) for d in declared.values())

        def refused(text: str, *measures: str) -> b7_gates.Refused:
            # GEN-6: no name of a date or a measure that the user may not see
            if hidden_date or any(ir.view not in visible.get(m, []) for m in measures):
                return general
            return b7_gates.Refused(capabilities.DATE_NOT_SUPPORTED, text)

        def own_date(measure: str) -> b7_gates.Refused:
            return refused(OWN_DATE_TEXT.format(measure=display_name(info, measure),
                                                date=display_name(info, declared[measure])), measure)

        if sq.route == "why":           # SRP-46: the RCA steps read the default date of the area only
            other = next((m for m, d in declared.items() if d != default), None)
            if other is not None:
                return own_date(other)
        if not b7_gates._dates_used(info, ir):
            plans.append(ir)
            continue
        if hidden_date:
            return general
        own_period = (ir.time is not None and ir.time.kind != "all_time") or \
            (ir.compare is not None and ir.compare.period_a is not None)
        if not own_period:              # SRP-48: a filter on another date would be the period of the question
            filtered = {f.member for f in b7_gates._all_filters(ir) if info.kinds.get(f.member) == "time_dimension"}
            other = next((m for m, d in declared.items() if filtered - {d}), None)
            if other is not None:
                return own_date(other)
        dates = {m: declared.get(m, default) for m in used}             # selected measures first
        if _asked(info, ir, declared) or len(set(dates.values())) == 1:
            plans.append(ir)
            continue
        first = used[0]
        second = next(m for m in used if dates[m] != dates[first])
        text = SPLIT_TEXT.format(a=display_name(info, first), b=display_name(info, second))
        selected = list(dict.fromkeys(dates[m] for m in ir.measures))
        if (ir.rank or ir.share or ir.having or (ir.order_by and ir.limit is not None)
                or set(dates.values()) - set(selected) or sq.combine is not None or sq.combine_request is not None):
            return refused(text, first, second)
        too_many = refused(text, first, second)
        for date in selected:
            measures = [m for m in ir.measures if dates[m] == date]
            part = ir.model_copy(update={
                "measures": measures,
                "order_by": [(k, way) for k, way in ir.order_by if not info.is_metric(k) or k in measures]})
            plans.append(with_date(part, None if date == default else date))
    if too_many is None:
        return sq
    if len(plans) > LIMITS.max_planned_queries_per_card:
        return too_many
    return sq.model_copy(update={"query_plans": plans, "purposes": plan_build.purposes_for(plans, None),
                                 "plan_names": []})
