"""Step 15 (SAV-11, SAV-12): the standard views of an area, made by code from its page settings (PAGE-2 to PAGE-6),
and the extra blocks of an answer. Nothing is stored. Each block is a card of query plans that flow/saved_views.py
runs; every number is from the run."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from phase_b.config import LIMITS
from phase_b.contracts.ir import Compare, Filter, IRv1, TimeRange
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.contracts.ui import BlockOther, BlockResult, Cell, FocusItem, ViewRun
from phase_b.engine.hidden import Hidden, Masked
from phase_b.flow import b6_resolve, card_view, naming
from phase_b.flow import saved_views as sv
from phase_b.flow.b10_shape import TIME_KEY, baseline_col, derived_key
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.facts import Fact
from phase_b.flow.step_visuals import _point
from phase_b.flow.text_repair import number_text
from phase_b.index import policy

KINDS = ("metric", "kpis", "trend", "split", "ranking", "split_over_time", "ranking_detail",
         "main", "focus")          # and "metric:<measure id>": one KPI card (step 17)
EXTRA_KINDS = ("kpis", "ranking", "split_over_time")          # SAV-12, in the order of the answer
_PAGE_DIMENSION = {"ranking": "ranking_dimension", "ranking_detail": "ranking_dimension", "split": "split_dimension",
                   "split_over_time": "split_dimension", "focus": "ranking_dimension"}


@dataclass
class Setting:
    """What a kind needs from the model: the measures and the page dimension."""
    measures: list[str]
    dimension: str | None = None


def setting(ctx: LoadedContext, area: str, kind: str) -> Setting | None:
    """None: the area has no such kind. KPIs that this user may not see are left out (all hidden: kept, and the
    run says no_access)."""
    info = policy.get_model(ctx.manifest)
    view = info.views.get(area)
    if view is None:
        return None
    seen = policy.member_views(info, ctx.user)
    kpis = [m for m in view.ext.default_kpis if area in seen.get(m, [])]
    base, _, measure = kind.partition(":")
    if base == "metric" and measure:                  # only a default KPI that this user may see (step 17)
        return Setting([measure]) if measure in kpis else None
    if kind not in KINDS:
        return None
    if kind == "kpis":
        return Setting(kpis or list(view.ext.default_kpis)) if view.ext.default_kpis else None
    page = view.ext.page
    if page is None or page.main_measure is None:
        return None
    dimension = getattr(page, _PAGE_DIMENSION[kind]) if kind in _PAGE_DIMENSION else None
    if kind in _PAGE_DIMENSION and dimension is None:
        return None
    if kind == "split_over_time" and not _additive(info, page.main_measure):   # HOM-3, CHT-4: only these stack
        return None
    if kind == "main":                                # HOM-3: the split is there only when it can be shown
        split = page.split_dimension
        if split is not None and _additive(info, page.main_measure) and area in seen.get(split, []):
            dimension = split
    others = [m for m in kpis if m != page.main_measure] if kind == "ranking_detail" else []
    return Setting([page.main_measure, *others], dimension)


def _additive(info: policy.ModelInfo, measure: str) -> bool:
    ext = info.metric_ext(measure)
    return ext is not None and ext.additivity == "additive"


def may_see(ctx: LoadedContext, area: str, need: Setting) -> bool:
    """Every member of the setting is visible to this user in the area."""
    seen = policy.member_views(policy.get_model(ctx.manifest), ctx.user)
    members = [*need.measures, *([] if need.dimension is None else [need.dimension])]
    return all(area in seen.get(m, []) for m in members)


def title_of(ctx: LoadedContext, kind: str, need: Setting, value: str | None = None) -> str:
    info = policy.get_model(ctx.manifest)
    measure = naming.display_name(info, need.measures[0])
    label = None if need.dimension is None else naming.display_name(info, need.dimension)
    return {"metric": measure, "main": measure, "focus": "In focus", "kpis": "All KPIs", "trend": f"{measure} over time", "split": f"{measure} by {label}",
            "ranking": f"Ranking by {label}", "split_over_time": f"{measure} by {label} over time",
            "ranking_detail": f"{label}: {value}"}[kind.partition(":")[0]]


def days_before(n: int) -> TimeRange:
    return TimeRange(kind="relative", unit="day", n=n, anchor="completed")


def _grain(time: TimeRange | None) -> str:
    if time is None or time.kind == "all_time":
        return "month"
    if time.kind == "absolute":
        n = (time.end - time.start).days
    else:
        n = time.n * {"day": 1, "week": 7, "month": 30, "quarter": 91, "year": 365}.get(time.unit, 30)
    return "day" if n <= 31 else "week" if n <= 120 else "month"


def plans(ctx: LoadedContext, area: str, kind: str, need: Setting, time: TimeRange | None,
          filters: list[Filter], value: str | None = None, *, now: datetime) -> list[IRv1]:
    kind = kind.partition(":")[0]                     # "metric:<id>" is planned as `metric`
    base = IRv1(view=area, measures=need.measures[:1], time=time, filters=list(filters))
    dims = [] if need.dimension is None else [need.dimension]
    before = {"compare": Compare(kind="previous_period")} if _has_previous(ctx, base, now) else {}
    if kind == "kpis":
        return [base.model_copy(update={"measures": need.measures, **before})]
    trend = base.model_copy(update={"time_grain": _grain(time)})
    if kind == "trend":
        return [trend]
    if kind == "metric":
        return [base.model_copy(update=before), trend]
    if kind == "main":
        split = [trend.model_copy(update={"dimensions": dims})] if dims else []
        return [base.model_copy(update=before), trend, *split]
    if kind == "focus":                               # every value, both periods: code picks the biggest changes
        return [base.model_copy(update={"dimensions": dims, **before})]
    if kind in ("split", "ranking"):                  # largest first: also the rows that stay when the list is cut
        return [base.model_copy(update={"dimensions": dims, "order_by": [(need.measures[0], "desc")]})]
    if kind == "split_over_time":
        return [trend.model_copy(update={"dimensions": dims})]
    chosen = [*(f for f in filters if f.member != need.dimension),
              Filter(member=need.dimension, op="eq", values=[value])]
    one = {"filters": chosen}
    return [base.model_copy(update={**one, "measures": need.measures, **before}), trend.model_copy(update=one), base]


def _has_previous(ctx: LoadedContext, ir: IRv1, now: datetime) -> bool:
    """A period before exists only for a range with a start."""
    try:
        return b6_resolve.resolve_ir(ir, ctx, now=now).time.start is not None
    except (b6_resolve.DeferredFeature, b6_resolve.ResolveError):
        return False


def card_of(irs: list[IRv1]) -> PlannedSubQuestion:
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="", route="data", query_plans=irs,
                              purposes=["headline_kpi"] * len(irs))


# ---------------------------------------------------------------- numbers and visuals
def _value(x) -> float | None:
    return float(x) if isinstance(x, (int, float, Decimal)) and not isinstance(x, bool) else None


@dataclass
class _Maker:
    ctx: LoadedContext
    shaped: dict                                      # run id -> ShapedRun: the runs of the visuals
    info: policy.ModelInfo = field(init=False)

    def __post_init__(self):
        self.info = policy.get_model(self.ctx.manifest)

    def text(self, value: float | None, measure: str, unit: str | None = None) -> str:
        """The product's one way to write a number (UI-2)."""
        locale = self.info.tenant.locale
        if value is None:
            return locale.null_display_label
        ext = self.info.metric_ext(measure)
        unit = unit or (ext.unit if ext is not None else None)
        return number_text(Fact("v", "value", Decimal(str(value)), unit, measure, (), None, None, "", None), locale)

    def tone(self, measure: str, delta: float | None) -> str:
        """UI-5."""
        ext = self.info.metric_ext(measure)
        wanted = None if ext is None else ext.desired_direction
        if wanted is None and ext is not None and ext.higher_is_better is not None:
            wanted = "increase" if ext.higher_is_better else "decrease"
        if not delta or wanted not in ("increase", "decrease"):
            return "neutral"
        return "better" if (delta > 0) == (wanted == "increase") else "worse"

    def cell(self, value: float | None, measure: str, unit: str | None = None) -> Cell:
        return Cell(text=self.text(value, measure, unit), value=value)

    def change(self, current: float | None, previous: float | None, measure: str) -> Cell | None:
        if current is None or not previous:
            return None
        ratio = (current - previous) / abs(previous)
        return Cell(text=self.text(ratio, measure, "pct"), value=ratio, tone=self.tone(measure, current - previous))

    def visual(self, kind: str, run, columns: list[str], rows: list[dict], title: str, measure: str,
               dimension: str | None = None, subtitle: str = "") -> VisualSpec:
        labels = {c: naming.display_name(self.info, c) for c in columns if c != TIME_KEY}
        ran = self.shaped.get(run.run_id)             # the time column has the name that a turn gives it
        labels.update({c.key: c.name for c in getattr(ran, "columns", ()) if c.key == TIME_KEY})
        data = VisualData(columns=columns, rows=[[_point(r.get(c)) for c in columns] for r in rows],
                          column_labels=labels, truncated=bool(run.rows_meta and run.rows_meta.truncated))
        spec = VisualSpec(kind=kind, run_ids=[run.run_id], title=title, subtitle=subtitle, measure=measure,
                          dimension=dimension, series=[measure], priority=1, data=data,
                          dimension_label=None if dimension is None else labels.get(dimension))
        return card_view.visual(self.info, spec, self.shaped)          # the texts of a turn (UI-1)


def _run_of(ran: sv.Ran, *, grain: bool = False, split: bool = False, compare: bool | None = None):
    """The shaped run with this form (dates.split may change the number of plans, so not by position)."""
    for sr in ran.shaped.values():
        ir = sr.run.ir
        if bool(ir.time_grain) == grain and bool(ir.dimensions) == split \
                and (compare is None or (ir.compare is not None) == compare):
            return sr
    return None


def _unit(sr, measure: str) -> str | None:
    """CUR-6: the unit of the rows of this run (their own currency), before that of the model."""
    if sr is None:
        return None
    own = next((c.unit for c in sr.columns if c.key == measure), None)
    return own or (sr.unit if sr.run.ir.measures[0] == measure else None)


def _scalar(ran: sv.Ran, measure: str, compare: bool | None = None):
    """The run with one number of `measure`."""
    for sr in ran.shaped.values():
        ir = sr.run.ir
        if measure in ir.measures and not ir.time_grain and not ir.dimensions \
                and (compare is None or (ir.compare is not None) == compare):
            return sr
    return None


def _one(sr, measure: str) -> tuple[float | None, float | None]:
    """(current, before) of a scalar run."""
    row = sr.rows[0] if sr is not None and sr.rows else {}
    return _value(row.get(measure)), _value(row.get(baseline_col(measure)))


def _kpi_fields(make: _Maker, ran: sv.Ran, need: Setting, title: str) -> dict:
    """kpi, previous, change and trend: of `metric` and of `ranking_detail`."""
    m = need.measures[0]
    now, trend = _scalar(ran, m, compare=True) or _scalar(ran, m), _run_of(ran, grain=True)
    if now is None:
        return {}
    current, before = _one(now, m)
    out: dict = {"kpi": make.visual("kpi_card", now.run, [m], [{m: current}], title, m),
                 "change": make.change(current, before, m),
                 "previous": None if before is None else make.cell(before, m, _unit(now, m))}
    if trend is not None and trend.rows:
        rows = sorted(trend.rows, key=lambda r: str(r.get(TIME_KEY)))
        out["trend"] = make.visual("line", trend.run, [TIME_KEY, m], rows, title, m)
    return out


def _kpi_table(make: _Maker, ran: sv.Ran, need: Setting, title: str) -> dict:
    rows, run = [], None
    for sr in ran.shaped.values():
        for m in sr.run.ir.measures:
            run = sr.run
            current, before = _one(sr, m)
            diff = sr.run.derived_metrics.get(derived_key("diff", m))
            diff = _value(diff) if diff is not None else None if before is None or current is None else current - before
            change = make.change(current, before, m)
            unit = _unit(sr, m)
            rows.append([(naming.display_name(make.info, m), None), (make.text(before, m, unit), before),
                         (make.text(current, m, unit), current), (make.text(diff, m, unit), diff),
                         (change.text if change else make.text(None, m), change.value if change else None)])
    if run is None:
        return {}
    columns = ["measure", "previous", "current", "difference", "change"]
    data = VisualData(columns=columns, rows=[[r[0][0], *(value for _, value in r[1:])] for r in rows],
                      text=[[text for text, _ in r] for r in rows],
                      column_labels=dict(zip(columns, ["Measure", "Previous", "Current", "Difference", "Change"])))
    spec = TableSpec(run_id=run.run_id, title=title, columns=columns, truncated=False, grand_total=None, data=data)
    return {"table": card_view.table(make.info, spec, make.shaped), "row_count": len(rows)}


def _breakdown(make: _Maker, ran: sv.Ran, need: Setting, title: str, kind: str, request: ViewRun) -> dict:
    m, dim = need.measures[0], need.dimension
    grain = kind in ("trend", "split_over_time")
    sr = _run_of(ran, grain=grain, split=dim is not None)
    if sr is None or not sr.rows:
        return {}
    columns = [*([TIME_KEY] if grain else []), *([] if dim is None else [dim]), m]
    if grain:
        rows = sorted(sr.rows, key=lambda r: str(r.get(TIME_KEY)))
    else:                                   # largest first; a row without a value last
        rows = sorted(sr.rows, key=lambda r: (_value(r.get(m)) is None, -(_value(r.get(m)) or 0)))
    chart = {"trend": "line", "split_over_time": "stacked_bar"}.get(kind, "bar_h")
    spec = make.visual(chart, sr.run, columns, rows, title, m, dim)
    if request.sort is not None:
        spec = spec.model_copy(update={"data": sv.ordered(spec.data, request.sort.column, request.sort.direction)})
    out = {"chart": spec, "row_count": len(spec.data.rows), "truncated": spec.data.truncated}
    if kind == "ranking":
        out["table"] = card_view.table(make.info, TableSpec(
            run_id=sr.run.run_id, title=title, columns=columns, truncated=spec.data.truncated, grand_total=None,
            data=spec.data), make.shaped)
    return out


def _detail(make: _Maker, ran: sv.Ran, need: Setting, title: str) -> dict:
    m = need.measures[0]
    out = _kpi_fields(make, ran, need, title)
    if not out:
        return out
    current = _value(out["kpi"].data.rows[0][0])
    total = _one(_scalar(ran, m, compare=False), m)[0]
    ext = make.info.metric_ext(m)
    if ext is not None and ext.additivity == "additive" and total and current is not None:    # HOM-6
        out["share"] = Cell(text=make.text(current / total, m, "pct"), value=current / total)
    out["others"] = []
    for other in need.measures[1:]:                                   # HOM-6: the other default KPIs of the value
        sr = _scalar(ran, other)
        now, before = _one(sr, other)
        out["others"].append(BlockOther(label=naming.display_name(make.info, other),
                                        value=make.cell(now, other, _unit(sr, other)),
                                        change=make.change(now, before, other)))
    out["row_count"] = len(out["others"])
    return out


def _main(make: _Maker, ran: sv.Ran, need: Setting, title: str, request: ViewRun) -> dict:
    """HOM-3: the main number with its chart, split over time when it can be, else the one line."""
    out = _kpi_fields(make, ran, need, title)
    if not out:
        return out
    if need.dimension is None:
        if "trend" in out:
            out["chart"] = out["trend"]
        return out
    split = _breakdown(make, ran, need, title_of(make.ctx, "split_over_time", need), "split_over_time", request)
    if split:
        data = split["chart"].data.model_copy(update={"series_total_text": _part_totals(make, ran, need, split)})
        split["chart"] = split["chart"].model_copy(update={"data": data})
    return {**out, **split}


def _part_totals(make: _Maker, ran: sv.Ran, need: Setting, split: dict) -> dict[str, str] | None:
    """Split value -> the text of its sum over the period. None for a cut chart or a hidden value."""
    m, dim = need.measures[0], need.dimension
    sr = _run_of(ran, grain=True, split=True)
    if split["truncated"] or any(isinstance(r.get(m), Hidden) for r in sr.rows):
        return None
    totals: dict[str, Decimal] = {}
    for row in sr.rows:
        if _value(row.get(m)) is not None:
            part = make.info.tenant.locale.null_display_label if row.get(dim) is None else str(row[dim])
            totals[part] = totals.get(part, Decimal(0)) + Decimal(str(row[m]))
    return {part: make.text(float(total), m, _unit(sr, m)) for part, total in totals.items()}


BOTH_PERIODS = " Only values with data in both periods are compared."


def _focus(make: _Maker, ran: sv.Ran, need: Setting, days: int) -> dict:
    """HOM-5: the biggest fall and the biggest rise over ALL values of the ranking dimension. No item from a cut list,
    with a hidden value in the list, or when the empty or a masked value changed most."""
    m, dim = need.measures[0], need.dimension
    sr = _run_of(ran, split=True, compare=True)
    if sr is None or not sr.rows:
        return {}
    if sr.run.rows_meta.truncated or any(isinstance(r.get(c), Hidden) for r in sr.rows
                                         for c in (m, baseline_col(m))):
        return {"items": []}
    changes, unknown = [], False
    for row in sr.rows:
        current, before = _value(row.get(m)), _value(row.get(baseline_col(m)))
        if current is None or before is None:         # new or gone: the change is unknown, never 0 (UI-4)
            unknown = unknown or current is not None or before is not None
            continue
        changes.append((Decimal(str(row[m])) - Decimal(str(row[baseline_col(m)])), row.get(dim), current, before))
    name, label = naming.display_name(make.info, m), naming.display_name(make.info, dim)
    items = []
    for kind, sign, verb in (("fall", -1, "fell"), ("rise", 1, "rose")):
        moved = [c for c in changes if c[0] * sign > 0]
        if not moved:
            continue
        most = max(c[0] * sign for c in moved)
        first = [c for c in moved if c[0] * sign == most]
        if any(c[1] is None or isinstance(c[1], Masked) for c in first):   # nobody can ask about it, and the next
            continue                                  # one is not the biggest
        diff, value, current, before = min(first, key=lambda c: str(c[1]))
        unit = _unit(sr, m)
        text = f"{name} for {label} {value} {verb} from {make.text(before, m, unit)} to " \
               f"{make.text(current, m, unit)}.{BOTH_PERIODS if unknown else ''}"
        question = f"How did {name} for {label} {value} change in the last {days} days compared with the " \
                   f"{days} days before?"
        items.append(FocusItem(kind=kind, title=f"Biggest {kind}: {value}", text=text,
                               tone=make.tone(m, float(diff)), question=question))
    return {"items": items}


# ---------------------------------------------------------------- runs
async def run_standard(deps, ctx: LoadedContext, view_id: str, area: str, kind: str, request: ViewRun, *,
                       time: TimeRange | None, filters: list[Filter], not_used: list[str],
                       applied: bool = False) -> BlockResult:
    need = setting(ctx, area, kind)
    if need is None:
        raise sv.Refused(*sv.NOT_FOUND)
    value = None
    in_plan: tuple = ()
    choices = list(request.filters)
    if kind == "ranking_detail":                      # the chosen value is a filter on the ranking dimension
        in_plan = tuple(c for c in choices if c.dimension == need.dimension)
        if len(in_plan) != 1:
            raise sv.Refused(*sv.INVALID)
        value = in_plan[0].value
        choices = [c for c in choices if c.dimension != need.dimension]
    card = card_of(plans(ctx, area, kind, need, time, filters, value, now=deps.now()))
    run = request.model_copy(update={"period_days": None, "filters": choices,
                                     "sort": None if kind in ("kpis", "focus") else request.sort})
    ran = await sv.run_card(deps, ctx, card, run, now=deps.now(), in_plan=in_plan)
    if isinstance(ran, str):
        return sv.no_block(view_id, ran)
    status = sv.status_of(ran.card)
    title = title_of(ctx, kind, need, value)
    fixed = sv.fixed_period(card.query_plans) and not applied
    if status in ("no_access", "unavailable", "error"):
        return sv.no_block(view_id, status, title, fixed_period=fixed)
    make = _Maker(ctx, ran.shaped)
    base = kind.partition(":")[0]
    if base == "metric":
        fields = _kpi_fields(make, ran, need, title)
    elif kind == "main":
        fields = _main(make, ran, need, title, request)
    elif kind == "focus":
        days = request.period_days or LIMITS.standard_view_period_days
        fields = _focus(make, ran, need, days)
    elif kind == "kpis":
        fields = _kpi_table(make, ran, need, title)
    elif kind == "ranking_detail":
        fields = _detail(make, ran, need, title)
    else:
        fields = _breakdown(make, ran, need, title, kind, request)
    if not fields:
        failed = ran.card.status == "partial"
        status = "error" if failed else "empty"
        return sv.no_block(view_id, status, title, fixed_period=fixed)
    return BlockResult(view_id=view_id, title=title, subtitle="", status=status,
                       fixed_period=fixed, filters_not_used=[*not_used, *ran.not_used], **ran.head, **fields)


async def run_std(deps, ctx: LoadedContext, view_id: str, area: str, kind: str, request: ViewRun) -> BlockResult:
    """A standard view of an area: the last complete days (30 unless asked)."""
    info = policy.get_model(ctx.manifest)
    if area not in policy.allowed_views(info, ctx.user) or setting(ctx, area, kind) is None:    # UI-9: the same reply
        raise sv.Refused(*sv.NOT_FOUND)
    time = days_before(request.period_days or LIMITS.standard_view_period_days)
    return await run_standard(deps, ctx, view_id, area, kind, request, time=time, filters=[], not_used=[])


# ---------------------------------------------------------------- the extra blocks of an answer (SAV-12)
def _repeats(ctx: LoadedContext, ir: IRv1, kind: str, need: Setting) -> bool:
    """The answer already shows this kind."""
    if kind == "kpis":
        return not ir.dimensions and not ir.time_grain and ir.compare is not None \
            and ir.compare.kind == "previous_period" and set(need.measures) <= set(ir.measures)
    return ir.dimensions == [need.dimension] and bool(ir.time_grain) == (kind == "split_over_time") \
        and need.measures[0] in ir.measures


def _card_dates(ir: IRv1) -> TimeRange | None:
    if ir.time is None and ir.compare is not None:
        return ir.compare.period_a
    return ir.time


def extras(deps, ctx: LoadedContext, turn_id: str, card_id: str) -> list[tuple[str, str, str, str]]:
    """[(kind, view_id, title, load)] of one card of an own, shown turn. No query."""
    record = sv.read_turn_of(deps, ctx, turn_id)
    if card_id not in record.plans:
        raise sv.Refused(*sv.NOT_FOUND)
    sq = sv.rerun_of(record, card_id)
    if sq is None or sq.route != "data" or len(sq.query_plans) != 1 or sq.combine is not None:
        return []
    ir = sq.query_plans[0]
    if sv.names_status(ctx, [ir]) != "ok":
        return []
    out = []
    for kind in EXTRA_KINDS:
        need = setting(ctx, ir.view, kind)
        if need is None or _repeats(ctx, ir, kind, need):
            continue
        card = plans(ctx, ir.view, kind, need, _card_dates(ir), ir.filters, now=deps.now())
        if sv.names_status(ctx, card) != "ok":        # nothing this user may not see
            continue
        out.append((kind, f"x:{turn_id}:{card_id}:{kind}", title_of(ctx, kind, need),
                    "on_open" if kind == "split_over_time" else "now"))
    return out


async def run_extra(deps, ctx: LoadedContext, view_id: str, turn_id: str, card_id: str, kind: str,
                    request: ViewRun) -> BlockResult:
    """The card's filters and dates (decision 7). The turn and the rights are read again on every run."""
    if kind not in [k for k, *_ in extras(deps, ctx, turn_id, card_id)]:
        raise sv.Refused(*sv.NOT_FOUND)
    ir = sv.rerun_of(sv.read_turn_of(deps, ctx, turn_id), card_id).query_plans[0]
    time, applied, not_used = _card_dates(ir), False, []
    if request.period_days is not None:
        if ir.compare is not None and ir.compare.kind == "arbitrary_periods":
            not_used = [sv.PERIOD]
        else:
            time, applied = days_before(request.period_days), True
    return await run_standard(deps, ctx, view_id, ir.view, kind, request, time=time, filters=ir.filters,
                              not_used=not_used, applied=applied)
