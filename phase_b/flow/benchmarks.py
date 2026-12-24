"""Benchmarks of a measure (spec block D, step 9, BEN-1 to BEN-39): direction, the choice of a benchmark, and the
comparison with a target, an earlier period, a threshold, or the usual monthly change.

Rule of the block: a number is compared exactly as the spec says, or it is not compared. The number itself is always
given; a benchmark that does not fit gives BEN-T2 or BEN-T3 and no benchmark value. Code makes every judging word and
gives it to the writer as a fact (BEN-3); without a direction there is no judging word (BEN-2). A text never says
that a right of the user was the reason (BEN-33). Synthetic names only."""
from __future__ import annotations

import calendar as _cal
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from phase_b.contracts.ir import BenchmarkUse, Filter, IRv1, TimeRange
from phase_b.contracts.response import BenchmarkNote
from phase_b.contracts.run import TableSpec, VisualData
from phase_b.contracts.s1_ext import Benchmark
from phase_b.contracts.user import UserContext
from phase_b.engine import merge_keys
from phase_b.engine.hidden import Hidden
from phase_b.index import policy
from phase_b.s1 import value_meaning

# ---- texts (BEN-T1 to BEN-T8)
T1 = 'Compared with "{name}" (approved by: {source}).'
T2 = "No target or other benchmark is available for this number."
T3 = "There is no matching benchmark for this question, so the number is not judged."
T3_TARGET = "There is no matching target for this question, so the number is not compared."
T5 = "{n} groups have a target but no data in this period."
T6 = "The change is within the usual monthly change of {x} % (configured by: {source})."
T7 = "The change is larger than the usual monthly change of {x} % (configured by: {source})."
T8 = "{month} is marked as a {kind} month."
CRITICAL, WARNING, WITHIN = "past the critical limit", "past the warning limit", "within the limits"
NO_TARGET = "no target"
JUDGING = ("better", "worse", "good", "bad")             # BEN-3: only as a fact made here

_KIND_ASKED = {"target": "target", "threshold": "threshold", "earlier_period": "historical_baseline"}
_NOT_BUILT = ("seasonal_baseline", "peer")               # BEN-7: refused by B7, never compared here
_MONTHS_OF = {"month": 1, "quarter": 3, "year": 12}
_OSSIE = {"higher_is_better": "increase", "lower_is_better": "decrease"}


def _time_key() -> str:
    """B10's row key of a time bucket (local import: b10_shape -> b6_resolve -> dates -> b7_gates -> this module)."""
    from phase_b.flow.b10_shape import TIME_KEY
    return TIME_KEY


def _word(text) -> str:
    return " ".join(str(text).split()).casefold()


# ================================================================ direction (BEN-1)
def direction(info, measure: str) -> str | None:
    """"increase" (higher is better), "decrease" (lower is better), or None (neutral or not given). One order:
    desired_direction, else higher_is_better, else the Ossie direction (CHK-12 makes sure they agree)."""
    ext = info.metric_ext(measure)
    if ext is None:
        return None
    if ext.desired_direction is not None:
        return None if ext.desired_direction == "neutral" else ext.desired_direction
    if ext.higher_is_better is not None:
        return "increase" if ext.higher_is_better else "decrease"
    ossie = ((info.field(measure) or {}).get("extended_metadata") or {}).get("desired_direction")
    return _OSSIE.get(ossie)


# ================================================================ which benchmark (BEN-6)
def members(info, measure: str, b: Benchmark) -> list[str]:
    """Every member that a benchmark names (SHR-4): its measure, target measure, peer column, splits, filter columns
    and the members of its rule."""
    from phase_b.engine import calculated_rules         # local: keeps the import of this module light
    out = [x for x in (measure, b.measure, b.by, *b.splits, *(f.member for f in b.filters)) if x]
    if b.rule:
        rule = calculated_rules.find(info, b.rule)
        if rule is not None:
            views = info.member_views.get(measure, [])              # the area of the measure (its rule date)
            out += calculated_rules.members(info, rule, views[0] if views else None)
    return out


def visible(info, user: UserContext, measure: str) -> list[Benchmark]:
    """The typed benchmarks of `measure`, in the approved order, whose members the user may all see. A hidden one is
    handled everywhere as if it did not exist (BEN-6, BEN-33); a text entry is not used."""
    ext = info.metric_ext(measure)
    if ext is None:
        return []
    allowed = policy.allowed_members(info, user)

    def seen(b: Benchmark) -> bool:
        return all(m in allowed and not (info.dim_ext.get(m) is not None and info.dim_ext[m].pii == "hide")
                   for m in members(info, measure, b))

    return [b for b in ext.benchmarks if isinstance(b, Benchmark) and seen(b)]


def choose(info, user: UserContext, measure: str, use: BenchmarkUse) -> Benchmark | None:
    """The typed benchmark of `measure` that this use means (BEN-6), from those whose members the user may see; None:
    there is none. With a name: that one. Without: the first of the kind that was asked; with `any` the first."""
    typed = visible(info, user, measure)
    if use.name is not None:
        return next((b for b in typed if _word(b.name) == _word(use.name)), None)
    want = _KIND_ASKED.get(use.asked)
    return next((b for b in typed if want is None or b.kind == want), None)


def listed(info, user: UserContext, measure: str) -> list[dict]:
    """SHR-4: the benchmarks for the planner, each with its kind; only those the user may see."""
    return [{"name": b.name, "kind": b.kind} for b in visible(info, user, measure)]


# ================================================================ the result of a comparison
@dataclass
class Judgement:
    texts: list[str]                         # for the card (BEN-T1 to BEN-T8)
    facts: list[str] = field(default_factory=list)      # for the writer: the only place of a judging word
    table: TableSpec | None = None           # the number beside its benchmark value
    refused: str | None = None               # merge_key_ambiguous (BEN-27)
    status: str = "no_match"                 # compared | no_match (spec EF 5.1.2)
    name: str | None = None                  # the benchmark that was compared
    tone: str | None = None                  # better | worse | neutral: one number, judged by code

    def note(self) -> BenchmarkNote:
        """The benchmark block of the card. The number texts (target, difference, change) come later."""
        return BenchmarkNote(status=self.status, name=self.name, tone=self.tone, words=" ".join(self.texts) or None)


def _not_judged(target: bool = False) -> Judgement:
    return Judgement([T3_TARGET if target else T3])


def not_judged(use: BenchmarkUse) -> Judgement:
    """BEN-T3 for a use whose comparison could not be made (BEN-10): the number stays."""
    return _not_judged(use.kind == "benchmark" and use.asked == "target")


def _tone(words: list[str]) -> str | None:
    """The tone of ONE judged number: only from a judging word that code made (BEN-3)."""
    if len(words) != 1:
        return None
    w = words[0]
    return "better" if "better than" in w else "worse" if "worse than" in w else None


# ================================================================ small helpers
def _num(v) -> Decimal | None:
    """A number to calculate with; None for no value and for a hidden small group (step 3, engine/hidden.py)."""
    if v is None or isinstance(v, (bool, Hidden)):
        return None
    return v if isinstance(v, Decimal) else Decimal(str(v))


def _show(v: Decimal | None):
    """A number for a row: an int when whole, else a float."""
    if v is None:
        return None
    return int(v) if v == v.to_integral_value() else float(v)


def _text(v: Decimal) -> str:
    return f"{v.normalize():f}" if v != v.to_integral_value() else str(int(v))


def _day(v) -> str | None:
    """A time bucket as an ISO day (the engine gives a date, a datetime or text)."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)[:10]


def _add_months(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 + n
    y, mo = divmod(m, 12)
    return date(y, mo + 1, min(d.day, _cal.monthrange(y, mo + 1)[1]))


def _period_start(info, d: date, per: str) -> bool:
    fy = info.tenant.calendar.fiscal_year_start_month if per != "month" else 1
    return d.day == 1 and (d.month - fy) % _MONTHS_OF[per] == 0


def _complete(info, start: date | None, end: date | None, per: str, grain: str | None, today: date) -> bool:
    """BEN-14 / BEN-19: exactly one complete period `per`, or a trend with this grain over complete periods only."""
    if start is None or end is None or end > today:
        return False
    if not (_period_start(info, start, per) and _period_start(info, end, per)):
        return False
    if grain is None:
        return end == _add_months(start, _MONTHS_OF[per])
    return grain == per and end > start


def _same(info, a: str, b: str) -> bool:
    """One dimension: the same id, or the same shared_dimension_id (BEN-21)."""
    if a == b:
        return True
    ea, eb = info.dim_ext.get(a), info.dim_ext.get(b)
    sa, sb = getattr(ea, "shared_dimension_id", None), getattr(eb, "shared_dimension_id", None)
    return sa is not None and sa == sb


def _own_filters(info, ir: IRv1) -> list[Filter]:
    """The filters of the question, without the view's default filters (B6 adds the fixed ones)."""
    defaults = [df.filter for df in info.views[ir.view].ext.default_filters] if ir.view in info.views else []
    return [f for f in ir.filters if f not in defaults]


def _limited(info, user: UserContext, view: str) -> tuple[bool, list[str]]:
    """(the user has a row limit in the area `view`, the columns of all its grants and deny rules). Every table of the
    area counts: the engine applies the rights of each of them (rls.view_policies)."""
    limited, cols = False, []
    for dataset in info.views[view].datasets:
        acc = policy.resolve(info, user, view, dataset)
        cols += [p.key for p in acc.predicates] + [f"{dataset}.{g.column}" for g in acc.denies]
        limited |= acc.kind == "GRANTS" or bool(acc.denies)
    return limited, cols


def _against(value: Decimal, other: Decimal, dirn: str | None, what: str) -> str:
    """BEN-T4: above / below / equal to; with a direction also better than / worse than."""
    if value == other:
        return f"equal to {what}"
    up = value > other
    words = f"{'above' if up else 'below'} {what}"
    if dirn is not None:
        words += f", {'better' if up == (dirn == 'increase') else 'worse'} than {what}"
    return words


def _label(row: dict, keys: list[str]) -> str:
    return ", ".join(str(row[k]) for k in keys if row.get(k) is not None) or "the total"


def _table(run_id: str, title: str, columns: list[str], rows: list[list]) -> TableSpec:
    return TableSpec(run_id=f"{run_id}_bm", title=title, columns=columns, truncated=False, grand_total=None,
                     data=VisualData(columns=columns, rows=rows))


# ================================================================ the comparison
def critical(ctx, irs: list[IRv1], resolved) -> bool:
    """BEN-4: a critical data problem of step 6 touches the tables and the period of these plans."""
    records = getattr(ctx, "data_problems", None) or ()
    if not records:
        return False
    from phase_b.flow import problems                   # local: step 6 module
    return any(p.severity == "critical"
               for p in problems.for_card(ctx.manifest, ctx.user, records, irs, [resolved] * len(irs)))


async def judge(engine, ctx, gctx, ir: IRv1, resolved, sr, *, guard_units=None) -> Judgement:
    """Compare the number of one plan (`sr`, its ShapedRun) with what `ir.benchmark` asks for."""
    info = policy.get_model(ctx.manifest)
    measure, use = ir.measures[0], ir.benchmark
    if use.kind == "usual_change":
        return await _usual(engine, ctx, gctx, info, ir, resolved, sr)
    b = choose(info, ctx.user, measure, use)
    if b is None:
        return Judgement([T2])                                       # BEN-10
    if b.kind in _NOT_BUILT:
        return _not_judged()
    if b.kind == "target":
        return await _target(engine, ctx, gctx, info, ir, resolved, sr, b, guard_units or {})
    if b.kind == "historical_baseline":
        return await _earlier(engine, ctx, gctx, info, ir, resolved, sr, b)
    return _threshold(ctx, info, ir, resolved, sr, b)


# ---------------------------------------------------------------- target (BEN-18 to BEN-33)
def _target_member(info, view: str, split: str) -> str | None:
    return next((m for m in info.view_members(view) if info.kinds.get(m) == "dimension" and _same(info, m, split)),
                None)


def _units_agree(info, measure: str, target: str, own, theirs) -> bool:
    """BEN-23: the same unit, and on both sides one currency (one unit) read from the rows, equal. Nothing converted."""
    if (info.metric_ext(measure).unit or None) != (info.metric_ext(target).unit or None):
        return False
    for kind in ("currency", "unit"):
        a, b = own.get((measure, kind)), theirs.get((target, kind))
        if a is None and b is None:
            continue
        if a is None or b is None or len(a) != 1 or len(b) != 1:
            return False
        if _word(next(iter(a))) != _word(next(iter(b))):
            return False
    return True


async def _target(engine, ctx, gctx, info, ir, resolved, sr, b: Benchmark, guard_units) -> Judgement:
    user, measure = ctx.user, ir.measures[0]
    start, end = resolved.time.start, resolved.time.end
    if not _complete(info, start, end, b.per, ir.time_grain, resolved.today):            # BEN-19
        return _not_judged(True)
    if b.rule is not None:                                                                # BEN-20
        if len(ir.rules) != 1 or _word(ir.rules[0].name) != _word(b.rule) or ir.rules[0].keep != "yes":
            return _not_judged(True)
    elif ir.rules:
        return _not_judged(True)
    by_dim, by_filter = [], []                                                            # BEN-21
    own = _own_filters(info, ir)
    for s in b.splits:
        d = next((d for d in ir.dimensions if _same(info, d, s)), None)
        if d is not None:
            by_dim.append((d, s))
            continue
        f = next((f for f in own if _same(info, f.member, s) and f.op in ("eq", "in") and len(f.values) == 1), None)
        if f is None:
            return _not_judged(True)
        by_filter.append((f, s))
    if any(not any(_same(info, d, s) for s in b.splits) for d in ir.dimensions):
        return _not_judged(True)
    used = [f for f, _ in by_filter]                                                      # BEN-22
    rest = [f for f in own if f not in used]

    def key(f: Filter):                                       # a stored code counts as its word (VAL-12)
        words = value_meaning.of(info, f.member)
        op = {"in": "eq", "not_in": "neq"}.get(f.op, f.op)    # "is one of [x]" is "is x"
        return f.member, op, frozenset(_word(value_meaning.to_word(words, str(v))) for v in f.values)

    if sorted(map(key, rest), key=repr) != sorted(map(key, b.filters), key=repr):
        return _not_judged(True)
    views = policy.member_views(info, user).get(b.measure, [])
    if not views:
        return Judgement([T2])
    view = views[0]
    limited_any = False                                                                   # BEN-30, BEN-31
    for v in (ir.view, view):
        limited, cols = _limited(info, user, v)
        if limited:
            limited_any = True
            if ir.rules or any(value_meaning.of(info, c) or not any(_same(info, c, s) for s in b.splits)
                               for c in cols):                                            # BEN-48: a part of a word
                return _not_judged(True)
    if sr.run.rows_meta is not None and sr.run.rows_meta.truncated:                       # BEN-27
        return _not_judged(True)
    dims = [_target_member(info, view, s) for _, s in by_dim]
    flts = [_target_member(info, view, s) for _, s in by_filter]
    if None in dims or None in flts:
        return _not_judged(True)
    date_of = info.metric_ext(b.measure).date or info.views[view].ext.default_time_dim   # BEN-25
    target_ir = IRv1(view=view, measures=[b.measure], dimensions=dims,                    # BEN-26
                     filters=[Filter(member=m, op="eq", values=list(f.values)) for m, (f, _) in zip(flts, by_filter)],
                     time=TimeRange(kind="absolute", start=start, end=end, time_dim=date_of),
                     time_grain=ir.time_grain)
    res = await engine.run(target_ir, user, gctx, today=resolved.today)
    if res.status not in ("ok", "empty") or res.truncated:
        return _not_judged(True)
    if not _units_agree(info, measure, b.measure, guard_units, res.guard_units):           # BEN-23
        return _not_judged(True)
    trend = ir.time_grain is not None
    own_keys = ([_time_key()] if trend else []) + [d for d, _ in by_dim]
    mine = [tuple([_day(r.get(_time_key()))] if trend else []) + tuple(r.get(d) for d, _ in by_dim)
            + (r.get(measure),) for r in sr.rows]
    cols = list(res.columns)
    time_col = next((c for c in cols if c not in dims and c != b.measure), None) if trend else None
    theirs = [tuple([_day(r[cols.index(time_col)])] if trend else []) + tuple(r[cols.index(d)] for d in dims)
              + (r[cols.index(b.measure)],) for r in res.rows]
    try:
        merged = merge_keys.merge_rows([mine, theirs], len(own_keys), [True, True], widths=[1, 1])
    except merge_keys.MergeRefusal as e:
        if e.code == "merge_key_ambiguous":
            return Judgement([], refused=e.code)
        return _not_judged(True)
    quiet = critical(ctx, [ir, target_ir], resolved)                                     # BEN-4
    dirn, what = (None if quiet else direction(info, measure)), "the target"
    k = len(own_keys)
    rows, facts, no_data = [], [], 0
    for m in merged:
        keys, value, target, has_value = m[:k], _num(m[k]), _num(m[k + 1]), m[k + 2]
        if not has_value:
            no_data += 1                                                                  # BEN-29
            continue
        if isinstance(m[k], Hidden) or isinstance(m[k + 1], Hidden):                      # step 3: never compared
            rows.append([*keys, m[k] if isinstance(m[k], Hidden) else _show(value),
                         m[k + 1] if isinstance(m[k + 1], Hidden) else _show(target), None, None, None])
            continue
        label = _label(dict(zip(own_keys, keys)), own_keys)
        if target is None or value is None:                                               # BEN-28
            rows.append([*keys, _show(value), NO_TARGET, None, None, NO_TARGET])
            facts.append(f"{label}: no target.")
            continue
        diff = value - target
        pct = _show(diff / target) if target != 0 else None
        words = _against(value, target, dirn, what)
        rows.append([*keys, _show(value), _show(target), _show(diff), pct, words])
        facts.append(f"{label}: {_text(value)} is {words} ({_text(target)}).")
    texts = [T1.format(name=b.name, source=b.source)]
    if no_data and not limited_any:
        texts.append(T5.format(n=no_data))
    columns = [*own_keys, measure, b.measure, "difference", "difference_pct", "against_target"]
    judged = [r[-1] for r in rows if r[-1] != NO_TARGET]
    return Judgement(texts, texts + facts, _table(sr.run.run_id, f"Against {b.name}", columns, rows),
                     status="compared", name=b.name, tone=_tone(judged) if len(rows) == 1 else None)


# ---------------------------------------------------------------- earlier period (BEN-11 to BEN-13)
async def _earlier(engine, ctx, gctx, info, ir, resolved, sr, b: Benchmark) -> Judgement:
    start, end, today = resolved.time.start, resolved.time.end, resolved.today
    if start is None or end is None or ir.time_grain is not None or start.day != 1:
        return _not_judged()
    back = b.offset_months
    if end.day == 1 and end <= today:                                   # whole months
        before = (_add_months(start, -back), _add_months(end, -back))
    elif start <= today <= end:                                         # the current period up to today (BEN-12)
        # up to today ends at today + 1 (b6_resolve._relative_span): today is in the number, and in the earlier part;
        # that part never goes past its own period (the month start after its last day, moved back)
        stop = min(end, today + timedelta(days=1))
        last = stop - timedelta(days=1)
        first = _add_months(start, -back)
        own_end = _add_months(date(last.year, last.month, 1), 1 - back)
        before = (first, min(first + (stop - start), own_end))
    else:
        return _not_judged()
    if sr.run.rows_meta is not None and sr.run.rows_meta.truncated:
        return _not_judged()
    time_dim = ir.time.time_dim if ir.time is not None else None
    past = ir.model_copy(update={"time": TimeRange(kind="absolute", start=before[0], end=before[1],
                                                   time_dim=time_dim), "benchmark": None})
    res = await engine.run(past, ctx.user, gctx, today=today)
    if res.status not in ("ok", "empty") or res.truncated:
        return _not_judged()
    measure, keys = ir.measures[0], list(ir.dimensions)
    cols = list(res.columns)
    mine = [tuple(r.get(d) for d in keys) + (r.get(measure),) for r in sr.rows]
    theirs = [tuple(r[cols.index(d)] for d in keys) + (r[cols.index(measure)],) for r in res.rows]
    try:
        merged = merge_keys.merge_rows([mine, theirs], len(keys), [True, True], widths=[1, 1])
    except merge_keys.MergeRefusal:
        return _not_judged()
    quiet = critical(ctx, [ir, past], resolved)                                           # BEN-4
    dirn, what = (None if quiet else direction(info, measure)), "the earlier period"
    rows, facts = [], []
    k = len(keys)
    for m in merged:
        vals, value, prev = m[:k], _num(m[k]), _num(m[k + 1])
        label = _label(dict(zip(keys, vals)), keys)
        if value is None or prev is None:                   # also a hidden small group (step 3): never compared
            rows.append([*vals, m[k] if isinstance(m[k], Hidden) else _show(value),
                         m[k + 1] if isinstance(m[k + 1], Hidden) else _show(prev), None, None, None])
            continue
        diff = value - prev
        words = _against(value, prev, dirn, what)
        rows.append([*vals, _show(value), _show(prev), _show(diff), _show(diff / prev) if prev else None, words])
        facts.append(f"{label}: {_text(value)} is {words} ({_text(prev)}).")
    texts = [T1.format(name=b.name, source=b.source)]
    columns = [*keys, measure, "earlier_period", "difference", "difference_pct", "against_earlier_period"]
    judged = [r[-1] for r in rows if r[-1]]
    return Judgement(texts, texts + facts, _table(sr.run.run_id, f"Against {b.name}", columns, rows),
                     status="compared", name=b.name, tone=_tone(judged) if len(rows) == 1 else None)


# ---------------------------------------------------------------- threshold (BEN-14 to BEN-17)
def limit_word(value: Decimal, warn, bad, dirn: str) -> str:
    """BEN-15: a value on a limit has reached it; `bad` is tested first."""
    inc = dirn == "increase"

    def reached(lim) -> bool:
        return lim is not None and (value <= _num(lim) if inc else value >= _num(lim))

    return CRITICAL if reached(bad) else WARNING if reached(warn) else WITHIN


def _threshold(ctx, info, ir, resolved, sr, b: Benchmark) -> Judgement:
    if ir.dimensions or _own_filters(info, ir) or ir.rules:                                 # BEN-14
        return _not_judged()
    if not _complete(info, resolved.time.start, resolved.time.end, b.per, ir.time_grain, resolved.today):
        return _not_judged()
    measure = ir.measures[0]
    if _limited(info, ctx.user, ir.view)[0]:                                                # BEN-32
        return _not_judged()
    if sr.run.rows_meta is not None and sr.run.rows_meta.truncated:
        return _not_judged()
    dirn = None if critical(ctx, [ir], resolved) else direction(info, measure)              # BEN-4
    texts = [T1.format(name=b.name, source=b.source)]
    for r in sr.rows:
        value = _num(r.get(measure))
        if value is None:
            continue
        label = _day(r.get(_time_key())) or "the period"
        if dirn is None:                                                                    # BEN-16
            parts = [_against(value, _num(lim), None, _text(_num(lim))) for lim in (b.warn, b.bad) if lim is not None]
            texts.append(f"{label}: {_text(value)} is {' and '.join(parts)}.")
        else:
            texts.append(f"{label}: {_text(value)} is {limit_word(value, b.warn, b.bad, dirn)}.")
    if len(texts) == 1:                                     # every value hidden (step 3) or blank: nothing judged
        return _not_judged()
    return Judgement(texts, list(texts), status="compared", name=b.name)


# ---------------------------------------------------------------- usual monthly change (BEN-34 to BEN-39)
async def _usual(engine, ctx, gctx, info, ir, resolved, sr) -> Judgement:
    measure = ir.measures[0]
    ext = info.metric_ext(measure)
    if ext is None or ext.usual_change is None:
        return Judgement([T2])
    start, end = resolved.time.start, resolved.time.end
    if ir.dimensions or _own_filters(info, ir) or ir.rules or ir.time_grain is not None:     # BEN-35
        return _not_judged()
    if not _complete(info, start, end, "month", None, resolved.today):
        return _not_judged()
    if _limited(info, ctx.user, ir.view)[0]:                                                # BEN-32
        return _not_judged()
    if ext.change_unit != "pct" or len(sr.rows) != 1:                                       # BEN-37
        return _not_judged()
    current = _num(sr.rows[0].get(measure))
    first = _add_months(start, -1)
    time_dim = ir.time.time_dim if ir.time is not None else None
    past = ir.model_copy(update={"time": TimeRange(kind="absolute", start=first, end=start, time_dim=time_dim),
                                 "benchmark": None})
    res = await engine.run(past, ctx.user, gctx, today=resolved.today)
    if res.status not in ("ok", "empty") or current is None:
        return _not_judged()
    cols = list(res.columns)
    prev = _num(res.rows[0][cols.index(measure)]) if res.rows else None
    if prev is None or prev <= 0:
        return _not_judged()
    usual = Decimal(str(ext.usual_change))
    inside = abs((current - prev) / prev) <= usual                                         # BEN-36: exact
    texts = [(T6 if inside else T7).format(x=_text(usual * 100), source=ext.usual_change_source)]   # BEN-39
    for month in (start.month, first.month):                                               # BEN-38
        if month in ext.high_months:
            texts.append(T8.format(month=_cal.month_name[month], kind="high"))
        elif month in ext.low_months:
            texts.append(T8.format(month=_cal.month_name[month], kind="low"))
    return Judgement(texts, texts + [f"{_text(current)} against {_text(prev)} in the month before."],
                     status="compared", name="usual monthly change")
