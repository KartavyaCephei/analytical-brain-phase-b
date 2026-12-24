"""B6: resolve dates, compare periods, defaults and filter values (plan Step 4b, sections 2-3).

Pure functions. Every date function takes an explicit `today` (the local date in the effective
time zone) or an aware `now` instant; nothing here reads the wall clock. Ranges are [start, end).
stdlib `datetime` and `zoneinfo` only. No SQL, no RLS (3b / 3c)."""
from __future__ import annotations

import calendar as _cal
import functools
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from phase_b.contracts.ir import Compare, Filter, IRv1, TimeRange
from phase_b.contracts.plan import DistinctValuesRequest
from phase_b.contracts.s1_ext import CalendarConfig
from phase_b.flow import dates
from phase_b.flow.b1_load import LoadedContext
from phase_b.engine.bucket_position import align_range
from phase_b.index import policy, s2
from phase_b.s1 import value_meaning

Range = tuple[date, date]
_MONTHS = {"month": 1, "quarter": 3, "half": 6, "year": 12}
_WEEKDAY = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_RETAIL = ("4-4-5", "4-5-4", "5-4-4")


class ResolveError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class DeferredFeature(ResolveError):
    """The question needs a feature that is not built (reason `deferred_feature:<name>`)."""


# ---------- flow-level results ----------
@dataclass(frozen=True)
class ResolvedRange:
    start: date | None          # None, None = all time
    end: date | None
    source: Literal["ir", "default_time_range", "all_time_default", "date_filter"]      # date_filter: FLT-6


@dataclass(frozen=True)
class ResolvedCompare:
    kind: str
    mode: str
    current: Range | None
    previous: Range | None


@dataclass(frozen=True)
class ValueItem:
    given: str
    status: Literal["ok", "no_match", "ambiguous", "refused"]
    value: str                  # canonical value when ok, else the given value (kept)
    candidates: list[str] = field(default_factory=list)     # real values only
    refusal_code: str | None = None                          # set when status is "refused"


@dataclass(frozen=True)
class ValueResolution:
    member: str
    op: str
    status: Literal["ok", "no_match", "ambiguous", "refused"]   # worst of the items
    values: list[str]
    candidates: list[str]                                    # real values only
    items: list[ValueItem]
    source: str = "filters"      # "filters" | "compare.filter_left" | "compare.filter_right"
    refusal_codes: list[str] = field(default_factory=list)


@dataclass
class ResolvedIR:
    ir: IRv1                    # defaults applied
    tz: str
    today: date
    time: ResolvedRange
    compare: ResolvedCompare | None
    applied: list[str]          # "default_time_range", "all_time_default", "default_filter:<member>"
    date_notes: list[str] = field(default_factory=list)     # which date each measure with its own date was read by


# ---------- time zone ----------
def effective_timezone(view_tz: str | None, user_tz: str | None, tenant_tz: str) -> str:
    """view > user (JWT tz) > tenant (owner Q3)."""
    return view_tz or user_tz or tenant_tz


def local_today(instant: datetime, tz: str) -> date:
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("local_today needs an aware instant")
    return instant.astimezone(ZoneInfo(tz)).date()


_CAL_KEYS = ("type", "fiscal_year_start_month", "fiscal_year_label", "week_start", "timezone")


def calendar_of(settings: dict) -> CalendarConfig:
    """Fail closed: a calendar key that the tenant did not write is not defaulted."""
    raw = settings.get("calendar") or {}
    if any(raw.get(k) is None for k in _CAL_KEYS):
        raise ResolveError("missing_tenant_setting")
    return CalendarConfig(**raw)


def _guarded(fn):
    """Public entry points: date arithmetic that leaves the calendar is `invalid_time_range`.
    ResolveError (and its subclasses) pass through unchanged."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, OverflowError):
            raise ResolveError("invalid_time_range") from None
    return wrapper


# ---------- calendar arithmetic ----------
def _add_months(d: date, k: int) -> date:
    m = d.year * 12 + d.month - 1 + k
    y, mo = divmod(m, 12)
    return date(y, mo + 1, min(d.day, _cal.monthrange(y, mo + 1)[1]))


def _shift(d: date, unit: str, k: int) -> date:
    if unit == "day":
        return d + timedelta(days=k)
    if unit == "week":
        return d + timedelta(days=7 * k)
    return _add_months(d, _MONTHS[unit] * k)


def _start_month(tr_calendar: str, cal: CalendarConfig) -> int:
    # fiscal on a gregorian tenant is gregorian (owner Q13); gregorian TimeRange is always month 1
    if tr_calendar == "fiscal" and cal.type == "fiscal_month":
        return cal.fiscal_year_start_month
    return 1


def _floor(d: date, unit: str, cal: CalendarConfig, sm: int) -> date:
    if unit == "day":
        return d
    if unit == "week":
        return d - timedelta(days=(d.weekday() - _WEEKDAY[cal.week_start]) % 7)
    back = ((d.month - sm) % 12) % _MONTHS[unit]
    return _add_months(d.replace(day=1), -back)


def fiscal_range(label_year: int, cal: CalendarConfig, unit: str = "year", index: int = 1) -> Range:
    """FY<label_year>; unit "half" (index 1, 2) = fiscal Q1+Q2 / Q3+Q4; "quarter" (1..4)."""
    sm = cal.fiscal_year_start_month if cal.type == "fiscal_month" else 1
    start_year = label_year - 1 if (cal.fiscal_year_label == "end_year" and sm > 1) else label_year
    size = {"year": 12, "half": 6, "quarter": 3}[unit]
    if not 1 <= index <= 12 // size:
        raise ValueError(f"{unit} index out of range: {index}")
    return _fiscal_bounds(start_year, sm, size, index)


@_guarded
def _fiscal_bounds(start_year: int, sm: int, size: int, index: int) -> Range:
    start = _add_months(date(start_year, sm, 1), size * (index - 1))
    return start, _add_months(start, size)


def _refuse_retail(cal: CalendarConfig) -> None:
    if cal.type in _RETAIL:
        raise DeferredFeature("deferred_feature:retail_calendar")


@dataclass(frozen=True)
class _Span:
    start: date
    end: date
    full_end: date              # end of the full period when the range is cut at today (to_date)
    unit: str | None
    m: int | None               # how many `unit`s the range spans


def _span(tr: TimeRange, cal: CalendarConfig, today: date) -> _Span | None:
    if tr.kind == "all_time":
        return None
    if tr.kind == "absolute":
        return _Span(tr.start, tr.end, tr.end, None, None)
    _refuse_retail(cal)
    unit, n, sm = tr.unit, tr.n, _start_month(tr.calendar, cal)
    if n < 1 or tr.offset < 0:
        raise ResolveError("invalid_time_range")
    try:
        return _relative_span(tr, cal, today, unit, n, sm)
    except (ValueError, OverflowError):                  # date arithmetic left the calendar
        raise ResolveError("invalid_time_range") from None


def _relative_span(tr: TimeRange, cal: CalendarConfig, today: date, unit: str, n: int,
                   sm: int) -> _Span:
    if tr.anchor == "completed":
        base = _floor(today, unit, cal, sm)
        end = _shift(base, unit, -tr.offset)
        return _Span(_shift(base, unit, -(tr.offset + n)), end, end, unit, n)
    if tr.anchor == "to_date":
        t = _shift(today, unit, -tr.offset) if unit in ("day", "week") else \
            _add_months(today, -_MONTHS[unit] * tr.offset)
        p0 = _floor(t, unit, cal, sm)
        return _Span(_shift(p0, unit, -(n - 1)), t + timedelta(days=1), _shift(p0, unit, 1),
                     unit, n)
    base = today + timedelta(days=1)                                # rolling: one shift per end
    end = _shift(base, unit, -tr.offset)
    return _Span(_shift(base, unit, -(tr.offset + n)), end, end, unit, n)


@_guarded
def resolve_time(tr: TimeRange, cal: CalendarConfig, today: date) -> Range | None:
    sp = _span(tr, cal, today)
    return None if sp is None else (sp.start, sp.end)


def exact_range(period: Range | None, time_dim: str | None) -> TimeRange:
    """Resolved dates as a time range of a query plan; None = all time."""
    if period is None:
        return TimeRange(kind="all_time", time_dim=time_dim)
    return TimeRange(kind="absolute", start=period[0], end=period[1], time_dim=time_dim)


# ---------- compare ----------
def _year_back(d: date, unit: str | None) -> date:
    return d - timedelta(days=364) if unit == "week" else _add_months(d, -12)


def _whole_months(start: date, end: date) -> int:
    """How many calendar months the dates cover exactly; 0 = they start or end inside a month."""
    return (end.year - start.year) * 12 + end.month - start.month if start.day == end.day == 1 else 0


@_guarded
def resolve_compare(compare: Compare, tr: TimeRange | None, cal: CalendarConfig,
                    today: date) -> ResolvedCompare:
    """The dates of both periods. A finished period is compared with the full period before it, also when the two have
    different lengths (owner, 22 Dec 2026); an open one with the same number of days, unless the full one is asked."""
    kind, mode = compare.kind, compare.compare_mode
    if kind == "arbitrary_periods":
        if compare.period_a is None or compare.period_b is None:
            raise ResolveError("compare_needs_periods")
        return ResolvedCompare(kind, mode, resolve_time(compare.period_a, cal, today),
                               resolve_time(compare.period_b, cal, today))
    sp = _span(tr, cal, today) if tr is not None else None
    if kind == "segments":
        return ResolvedCompare(kind, mode, None if sp is None else (sp.start, sp.end), None)
    if sp is None:
        raise ResolveError("compare_needs_time_range")
    finished = sp.end <= today and sp.end == sp.full_end
    if finished:
        mode = "full_prior_period"
    if kind == "previous_period":
        if sp.unit is None and finished and _whole_months(sp.start, sp.end):
            ps = _add_months(sp.start, -_whole_months(sp.start, sp.end))
        elif sp.unit is None:
            ps = sp.start - (sp.end - sp.start)
        else:
            ps = _shift(sp.start, sp.unit, -sp.m)
        pfull = sp.start
    else:                                                           # same_period_last_year
        ps, pfull = _year_back(sp.start, sp.unit), _year_back(sp.full_end, sp.unit)
    pe = pfull if mode == "full_prior_period" else min(ps + (sp.end - sp.start), pfull)
    return ResolvedCompare(kind, mode, (sp.start, sp.end), (ps, pe))


# ---------- defaults ----------
def _view_ext(ctx: LoadedContext, view: str):
    return policy.get_model(ctx.manifest).views[view].ext


def dates_of_filters(ir: IRv1, ext, date: str | None = None) -> TimeRange | None:
    """FLT-6: without a time range, the user's date filter on the main time field of the view (`ext`) is the time
    range: all time, limited by the filter. None: no such filter, the default time range of the view applies ("has a
    date" names no date)."""
    default = ext.default_time_range
    main = date or (default.time_dim if default is not None else None) or ext.default_time_dim      # SRP-40
    if ir.time is None and any(f.member == main and f.op != "is_not_null" for f in ir.filters):
        return TimeRange(kind="all_time", time_dim=main)
    return None


def apply_defaults(ir: IRv1, ctx: LoadedContext) -> tuple[IRv1, list[str]]:
    """Fill time from the view default and keep the non-overridable default filters (owner Q11).
    Both are recorded."""
    ext = _view_ext(ctx, ir.view)
    applied: list[str] = []
    update: dict = {}
    if ir.time is None:
        own = dates.of_plan(policy.get_model(ctx.manifest), ir)[0]
        if (found := dates_of_filters(ir, ext, own)) is not None:
            update["time"] = found
        elif ext.default_time_range is not None:
            update["time"] = ext.default_time_range
            applied.append("default_time_range")
        else:
            update["time"] = TimeRange(kind="all_time")
            applied.append("all_time_default")
    filters = list(ir.filters)
    for df in ext.default_filters:
        if not df.overridable and df.filter not in filters:
            filters.append(df.filter)
            applied.append(f"default_filter:{df.filter.member}")
    if len(filters) != len(ir.filters):
        update["filters"] = filters
    return (ir.model_copy(update=update) if update else ir), applied


def _one_calendar(ir: IRv1, cal: CalendarConfig, *, asked: bool) -> IRv1:
    """Every relative period of a quarter or year trend counts in the calendar of its buckets (FLT-9)."""
    try:
        update = {"time": align_range(ir.time, ir, cal, asked=asked)}
        if ir.compare is not None:
            periods = {k: align_range(p, ir, cal) for k in ("period_a", "period_b")
                       if (p := getattr(ir.compare, k)) is not None}
            update["compare"] = ir.compare.model_copy(update=periods)
    except ValueError:
        raise ResolveError("incompatible_grain") from None
    return ir.model_copy(update=update)


def _codes_as_text(ir: IRv1, info: policy.ModelInfo) -> IRv1:
    """A column with value meanings is a text: a number in its filter is looked up as text, so its right is checked."""
    def text(flist: list[Filter]) -> list[Filter]:
        return [f.model_copy(update={"values": [str(v) for v in f.values]}) if value_meaning.of(info, f.member) else f
                for f in flist]

    if not any(value_meaning.of(info, f.member) for _, flist in _filter_lists(ir) for f in flist):
        return ir
    update: dict = {"filters": text(ir.filters)}
    if ir.compare is not None:
        update["compare"] = ir.compare.model_copy(update={"filter_left": text(ir.compare.filter_left),
                                                          "filter_right": text(ir.compare.filter_right)})
    return ir.model_copy(update=update)


def resolve_ir(ir: IRv1, ctx: LoadedContext, *, now: datetime) -> ResolvedIR:
    ir = _codes_as_text(ir, policy.get_model(ctx.manifest))
    cal = calendar_of(ctx.settings)
    ext = _view_ext(ctx, ir.view)
    tz = effective_timezone(ext.timezone, ctx.user.timezone, cal.timezone)
    today = local_today(now, tz)
    explicit = ir.time is not None
    eff, applied = apply_defaults(ir, ctx)
    date, date_notes = dates.of_plan(policy.get_model(ctx.manifest), ir)
    if date is not None:
        eff = dates.with_date(eff, date)
    eff = _one_calendar(eff, cal, asked=explicit)
    cmp_ = resolve_compare(eff.compare, eff.time, cal, today) if eff.compare else None
    if cmp_ is not None and cmp_.mode != eff.compare.compare_mode:  # "how made" shows what was done
        eff = eff.model_copy(update={"compare": eff.compare.model_copy(update={"compare_mode": cmp_.mode})})
    if cmp_ is not None and cmp_.kind == "arbitrary_periods":       # period A is the period of the plan, no default
        own = eff.compare.period_a.time_dim or eff.time.time_dim
        eff, explicit = eff.model_copy(update={"time": exact_range(cmp_.current, own)}), True
        applied = [a for a in applied if a not in ("default_time_range", "all_time_default")]
    sp = _span(eff.time, cal, today)
    if explicit:
        source = "ir"
    else:
        source = next((a for a in applied if a in ("default_time_range", "all_time_default")), "date_filter")
    rr = ResolvedRange(None if sp is None else sp.start, None if sp is None else sp.end, source)
    return ResolvedIR(eff, tz, today, rr, cmp_, applied, date_notes)


# ---------- filter values ----------
_RANK = {"ok": 0, "no_match": 1, "ambiguous": 2, "refused": 3}


def _resolve_one(member: str, given: str, ctx: LoadedContext, conn, live) -> ValueItem:
    try:
        found = s2.lookup_values(member, given, ctx.manifest, ctx.user, live, conn=conn,
                                 tenant_id=ctx.tenant_id, version=ctx.model_version)
    except s2.LookupRefused as e:
        return ValueItem(given, "refused", given, [], e.code)
    word = s2.word_of(policy.get_model(ctx.manifest), ctx.user, member, given, conn=conn, tenant_id=ctx.tenant_id,
                      version=ctx.model_version)
    q = s2.normalize(given if word is None else word)
    exact = [v for v in found if s2.normalize(v) == q]
    if len(exact) == 1:
        return ValueItem(given, "ok", exact[0])
    if len(exact) > 1 or len(found) >= 2:
        return ValueItem(given, "ambiguous", given, exact or list(found))
    return ValueItem(given, "no_match", given)


def _filter_lists(ir: IRv1) -> list[tuple[str, list[Filter]]]:
    lists = [("filters", ir.filters)]
    if ir.compare is not None:
        lists += [("compare.filter_left", ir.compare.filter_left),
                  ("compare.filter_right", ir.compare.filter_right)]
    return lists


def without_hidden_codes(req: DistinctValuesRequest, ctx: LoadedContext, *, conn) -> DistinctValuesRequest:
    """The filters of a value list do not go through `resolve_values`. A stored code that the user may not see is left
    out of its list: like a value that does not exist, it matches no row (VAL-23)."""
    info = policy.get_model(ctx.manifest)

    def hidden(f: Filter, v) -> bool:
        return s2.word_of(info, ctx.user, f.member, str(v), conn=conn, tenant_id=ctx.tenant_id,
                          version=ctx.model_version) is None

    filters = [f.model_copy(update={"values": [v for v in f.values if not hidden(f, v)]})
               if f.op in ("eq", "neq", "in", "not_in") and value_meaning.of(info, f.member) else f for f in req.filters]
    return req.model_copy(update={"filters": filters}) if filters else req


def resolve_values(ir: IRv1, ctx: LoadedContext, *, conn, live) -> list[ValueResolution]:
    """eq / neq / in / not_in on text dimensions, in ir.filters and in compare.filter_left /
    filter_right (each result names its list in `source`). The null display label is not looked
    up and not rewritten (the 3b translator does that, owner Q7)."""
    info = policy.get_model(ctx.manifest)
    null_label = ((ctx.settings.get("locale") or {}).get("null_display_label"))
    out: list[ValueResolution] = []
    for source, flist in _filter_lists(ir):
        for f in flist:
            if f.op not in ("eq", "neq", "in", "not_in") or info.kinds.get(f.member) != "dimension":
                continue
            texts = [v for v in f.values if isinstance(v, str)]
            if not texts:
                continue
            items = [ValueItem(v, "ok", v) if v == null_label
                     else _resolve_one(f.member, v, ctx, conn, live) for v in texts]
            worst = max(items, key=lambda i: _RANK[i.status]).status
            out.append(ValueResolution(
                f.member, f.op, worst, [i.value for i in items],
                [c for i in items for c in i.candidates], items, source,
                [i.refusal_code for i in items if i.refusal_code]))
    return out
