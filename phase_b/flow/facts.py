"""Typed facts (v1.1 TXT-1 to TXT-4): code makes them from a complete result; the writer states only these.

Pure code. A fact that is not valid is not made:
- total and share only for a measure the model calls additive; no share with a negative value;
- a cut result (row cap, Top N, limit, having) gets no total, smallest or row count; rank, gap and largest only when
  the cut kept the largest values of that measure. A share run keeps the engine's shares and full total;
- an amount of a guarded measure without one currency / unit gets no fact that uses two rows;
- no % change against a zero baseline or over a sign change (engine/calc.py); a measure that changes in percentage
  points gets differences in "pp" and no % change;
- no change or extreme that a partial time bucket (still open, or cut by the range) could turn around;
- a hidden count of people, or a value calculated from it, gets no fact, and no fact says or needs its size: no sum, no
  smallest, no change over the buckets (spec 5, PRV-16);
- in a trend of two periods each value has the bucket of its own period.
Percentages are fractions with unit "pct", as in calc.py. The same input gives the same ids and order."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from phase_b.engine import calc
from phase_b.engine.bucket_position import bucket_calendar, label_of
from phase_b.engine.crossview import _op_kwargs
from phase_b.engine.hidden import Fewer, Hidden, Masked, number
from phase_b.flow.b10_shape import TIME_KEY, Shaper, baseline_col, derived_key, split_derived_key

if TYPE_CHECKING:
    from phase_b.flow.naming import ColumnInfo
    from phase_b.flow.steps import ShapedRun

FactKind = Literal["value", "total", "share", "rank", "gap_to_next", "diff", "pct_change",
                   "largest", "smallest", "biggest_rise", "biggest_fall", "row_count"]

# TXT-4: the order in which facts fill the limit
_ASKED, _TOTAL, _EXTREME, _CHANGE, _OTHER = range(5)
OVERALL = "first to last bucket"        # label: the change over a whole trend, between complete buckets only
# engine op -> (fact kind, label). abs_diff keeps its label: it has no direction
_OPS: dict[str, tuple[FactKind, str | None]] = {
    "diff": ("diff", None), "abs_diff": ("diff", "absolute difference"), "pct_diff": ("pct_change", None),
    "ratio": ("value", "ratio"), "sum": ("total", "sum")}


@dataclass(frozen=True)
class Fact:
    id: str
    kind: FactKind
    value: Decimal | None
    unit: str | None
    measure: str
    subject: tuple[tuple[str, str], ...]        # (dimension name, category)
    period: tuple[date, date] | None            # end exclusive
    side: str | None
    run_id: str
    label: str | None
    bucket_name: str | None = None              # "FY2026 Q1": the fiscal name of its quarter or year


@dataclass(frozen=True)
class _Row:
    subject: tuple[tuple[str, str], ...]
    series: tuple[tuple[str, str], ...]         # the subject without the time bucket
    start: date | None                          # of the time bucket
    end: date | None
    partial: bool
    remainder: bool
    before: tuple[date, date] | None = None     # a trend of two periods: the bucket of the baseline period
    before_partial: bool = False


@dataclass(frozen=True)
class _Point:
    value: Decimal
    row: _Row
    data: dict
    period: tuple[date, date] | None


def build_facts(info, shaped: list[ShapedRun], *, limit: int) -> list[Fact]:
    found: list[tuple[int, Fact]] = []
    for sr in shaped:
        if sr.run.status == "ok" and sr.run.ir is not None and sr.rows:
            found += _Run(info, sr).facts()
    found.sort(key=lambda item: item[0])        # stable: run order, then row order, inside one tier
    return [fact for _, fact in found[:limit]]


def _number(v) -> Decimal | None:
    v = number(v)
    if v is None:
        return None
    if isinstance(v, bool):
        raise TypeError("a measure value is not a boolean")
    d = Decimal(str(v)) if isinstance(v, float) else Decimal(v)
    return d if d.is_finite() else None


def _clip(start: date | None, end: date | None, period: tuple[date, date] | None):
    if start is None or end is None:
        return period
    return (start, end) if period is None else (max(start, period[0]), min(end, period[1]))


class _Run:
    def __init__(self, info, sr: ShapedRun):
        self.info, self.sr, self.run, self.ir = info, sr, sr.run, sr.run.ir
        self.keys = {k for r in sr.rows for k in r}
        self.measures = [c for c in sr.columns if c.kind == "measure" and c.key in self.keys]
        self.dims = [c for c in sr.columns if c.kind in ("dimension", "time") and c.key in self.keys and not c.baseline]
        self.before = next((c for c in sr.columns if c.key == baseline_col(TIME_KEY) and c.key in self.keys), None)
        # columns with a hidden number; `unknown`: with one that can be larger than a number that is shown
        hidden = [(k, v) for r in sr.rows for k, v in r.items() if isinstance(v, Hidden)]
        self.hidden = {k for k, _ in hidden}
        self.unknown = {k for k, v in hidden if not isinstance(v, Fewer)}
        # a line for each masked name would mix people with the same text
        self.masked = any(isinstance(v, Masked) for r in sr.rows for v in r.values())
        self.timed = any(c.kind == "time" for c in self.dims)
        self.scalar = not self.dims
        self.out: list[tuple[int, Fact]] = []
        self.counts: Counter = Counter()

        ir, meta, rank, share = self.ir, self.run.rows_meta, self.ir.rank, self.ir.share
        self.truncated = bool(meta and meta.truncated)
        # LEV-29: B10 asked the engine for the total of this list; without its answer no row is added up instead
        self.total_asked = share is None and any(a.purpose == "grand_total" for a in getattr(sr, "aux_runs", ()))
        # calc.share_top_n: the kept rows (n, or more with ties), then the remainder as the last row
        kept = rank and (meta.row_count if meta and meta.ties_extend_beyond_n else rank.n)
        remainder = bool(share and share.remainder_row and rank and len(sr.rows) == kept + 1)
        items = len(sr.rows) - remainder
        self.stitched_rank = "rank" in self.keys
        self.cut = bool(self.truncated or ir.having or self.stitched_rank
                        or (rank and items >= rank.n)
                        or (ir.limit is not None and len(sr.rows) >= ir.limit)
                        or (meta and meta.ties_extend_beyond_n))
        self.rows = [self._row(r, remainder and i == len(sr.rows) - 1) for i, r in enumerate(sr.rows)]

    # ------------------------------------------------------------ rows
    def _row(self, data: dict, remainder: bool) -> _Row:
        subject, series, start, end, partial = [], [], None, None, False
        for c in self.dims:
            value = data.get(c.key)
            grain = None
            if c.kind == "time":            # "bucket", or the stitched "<dataset>.<name>.<grain>"
                grain = (c.key.rsplit(".", 1)[1] if c.key.count(".") >= 2
                         else self.ir.time_grain if "." not in c.key else None)
            if grain and value is not None:
                grain = grain.removeprefix("fiscal_")
                start = Shaper._bucket_key(value)
                end = calc._next_bucket(start, grain)
                partial = self._partial(start, end, c)
                subject.append((c.name, start.isoformat()))
                continue
            if grain and self.before is not None:       # only the baseline period has this bucket
                continue
            blank = value is None or str(value).strip() == ""
            text = self.info.tenant.locale.null_display_label if blank else str(value)
            subject.append((c.name, text))
            series.append((c.name, text))
        first = data.get(self.before.key) if self.before is not None else None
        if first is None:
            return _Row(tuple(subject), tuple(series), start, end, partial, remainder)
        first = Shaper._bucket_key(first)
        before = first, calc._next_bucket(first, self.ir.time_grain)
        return _Row(tuple(subject), tuple(series), start, end, partial, remainder, before,
                    self._partial(*before, self.before))

    def _partial(self, start: date, end: date, column: ColumnInfo) -> bool:
        meta = self.run.rows_meta
        return meta is not None and start.isoformat() in meta.partial_period_buckets \
            or column.period is not None and (start < column.period[0] or end > column.period[1])

    def _guard(self, column: ColumnInfo) -> str | None:
        ext = self.info.metric_ext(column.member_id)
        return (ext.currency_column or ext.unit_column) if ext is not None else None

    def _known(self, column: ColumnInfo) -> bool:
        """One currency / unit for all its rows. Without a guard column, no unit is also one unit."""
        return column.unit is not None or self._guard(column) is None

    def _additive(self, column: ColumnInfo) -> bool:
        ext = self.info.metric_ext(column.member_id)
        return ext is not None and ext.additivity == "additive"

    def _from_top(self, column: ColumnInfo) -> bool:
        """The rows surely hold the largest values of this measure."""
        if not self.cut:
            return True
        rank = self.ir.rank
        if self.ir.having or (self.stitched_rank and rank is None):
            return False
        if rank is not None:
            by, direction = (None, None) if rank.partition_by else (rank.by, rank.direction)
        else:
            by, direction = self.ir.order_by[0] if self.ir.order_by else (None, None)
        return direction == "desc" and column.key in (by, f"a:{by}")

    def _difference_unit(self, column: ColumnInfo) -> str | None:
        """The unit of a difference of two amounts of the measure: two percentages differ in points."""
        ext = self.info.metric_ext(column.member_id)
        return "pp" if ext is not None and ext.change_unit == "pp" else column.unit

    # ------------------------------------------------------------ facts
    def _add(self, tier: int, kind: FactKind, value: Decimal | None, unit: str | None, measure: str, *,
             subject=(), period=None, side=None, label=None) -> None:
        if value is None:
            return
        self.counts[kind] += 1
        fact = Fact(f"{self.run.run_id}:{kind}:{self.counts[kind]}", kind, value, unit, measure, subject, period,
                    side, self.run.run_id, label, self._bucket_name(subject))
        self.out.append((tier, fact))

    def _bucket_name(self, subject) -> str | None:
        """The fiscal name of the time bucket of a fact; None for every other bucket: its date says it."""
        if self.ir.time_grain not in ("quarter", "year"):
            return None
        calendar, times = self.info.tenant.calendar, {c.name for c in (*self.dims, self.before) if c and c.kind == "time"}
        if bucket_calendar(self.ir, calendar).type != "fiscal_month":
            return None
        return next((label_of(date.fromisoformat(v), self.ir.time_grain, self.ir, calendar) for n, v in subject
                     if n in times and v[:1].isdigit()), None)

    def _at(self, tier: int, kind: FactKind, value, unit, column: ColumnInfo, point: _Point, label=None) -> None:
        self._add(tier, kind, value, unit, column.name, subject=point.row.subject, period=point.period,
                  side=column.side, label=label)

    def facts(self) -> list[tuple[int, Fact]]:
        for column in self.measures:
            self._measure(column)
        if self.ir.compare is None:
            self._engine_derived(self.measures)
        else:                                   # one comparison: every measure is compared with itself only
            for column in self.measures:
                self._engine_derived([column])
        if not self.scalar and self.measures and not self.cut:
            count = sum(1 for r in self.rows
                        if not r.remainder and not (r.start and r.start.isoformat() in self.sr.no_data_buckets))
            self._add(_OTHER, "row_count", Decimal(count), None, self.measures[0].name, label="rows")
        if self.ir.compare is None or len(self.measures) < 2:
            return self.out
        # the limit must not leave a measure without facts: the first fact of each measure in a tier, then the second
        place, taken = [], Counter()
        for tier, fact in self.out:
            place.append(taken[tier, fact.measure])
            taken[tier, fact.measure] += 1
        return [item for _, item in sorted(zip(place, self.out), key=lambda x: x[0])]

    def _points(self, column: ColumnInfo) -> list[_Point]:
        out = []
        for data, row in zip(self.sr.rows, self.rows):
            value = _number(data.get(column.key))
            if value is not None:
                out.append(_Point(value, row, data, _clip(row.start, row.end, column.period)))
        return out

    def _values(self, column: ColumnInfo, points: list[_Point], label: str | None = None) -> None:
        tier = _ASKED if self.scalar or self.ir.rank is not None else _OTHER
        own = f"{column.member_id.split('.', 1)[0]}.{self._guard(column)}"
        by_row = next((c for c in self.dims if c.member_id == own), None)    # grouped by the currency itself
        for p in points:
            unit = column.unit
            if not self._known(column):
                unit = str(p.data.get(by_row.key) or "").strip().upper() if by_row else ""
                if not unit:
                    continue
            note = label or ("remainder" if p.row.remainder else "partial period" if p.row.partial else None)
            self._at(tier, "value", p.value, unit, column, p, note)

    def _measure(self, column: ColumnInfo) -> None:
        points = self._points(column)
        self._values(column, points)
        self._against_baseline(column, points)
        if not self._known(column):
            return
        self._total_and_share(column, points)
        items = [p for p in points if not p.row.remainder]
        self._extremes(column, items)
        if not self.timed:
            if self.dims:
                self._ranks(column, items)
        elif not self.cut and not self.masked and column.key not in self.hidden:
            self._bucket_changes(column, items)

    def _total_and_share(self, column: ColumnInfo, points: list[_Point]) -> None:
        share = self.ir.share
        of_share = share is not None and share.measure == column.member_id
        many = len(points) >= 2                       # one row is a share of something only in a share run
        if self.truncated:
            return
        additive, total = self._additive(column), None
        if not additive:                # LEV-29: a distinct count or a ratio has only the total of the engine
            if many and share is None and column.key not in self.hidden:
                total = _number((self.run.rows_meta.grand_total or {}).get(column.member_id))
                self._add(_TOTAL, "total", total, column.unit, column.name, period=column.period, side=column.side)
            return
        if not (many or of_share):
            return
        if of_share and share.share_scope == "filtered":      # the engine's total of the complete result
            total = _number((self.run.rows_meta.grand_total or {}).get(column.member_id))
        unfiltered = of_share and share.share_scope == "unfiltered"   # a sum of the rows is not the denominator
        if column.key in self.hidden and not of_share:
            return
        if total is None and many and share is None and column.key not in self.hidden:    # LEV-29: the engine's total
            total = _number((self.run.rows_meta.grand_total or {}).get(column.member_id))
        if total is None and self.total_asked:                  # rules 4 and 5: no total, also not for the writer
            return
        if total is None and many and not self.cut and not unfiltered and column.key not in self.hidden:
            total = sum((p.value for p in points), Decimal(0))
        self._add(_TOTAL, "total", total, column.unit, column.name, period=column.period, side=column.side)

        if self.timed or self.scalar or any(p.value < 0 for p in points):
            return
        label = None
        if of_share and "share" in self.keys:               # B10: against the full total, before the Top N cut
            tier, shares = _ASKED, [_number(p.data.get("share")) for p in points]
            label = "of unfiltered total" if share.share_scope == "unfiltered" else None
        elif share is None and not self.cut:
            tier = _OTHER
            shares = [r.share for r in calc.share_top_n(
                [(i, p.value) for i, p in enumerate(points)], total, None, remainder_row=False, remainder_label="")]
        else:
            return
        for p, value in zip(points, shares):
            self._at(tier, "share", value, "pct", column, p, label)

    def _extremes(self, column: ColumnInfo, items: list[_Point]) -> None:
        complete = [p for p in items if not p.row.partial]
        if len({p.value for p in complete}) < 2:            # one row, or all equal: nothing is the largest
            return
        for kind, pick, valid in (("largest", max, self._from_top(column) and column.key not in self.unknown),
                                  ("smallest", min, not self.cut and column.key not in self.hidden)):
            best = pick(p.value for p in complete)
            if not valid or pick(p.value for p in items) != best:       # an open bucket is beyond it
                continue
            for p in complete:
                if p.value == best:
                    self._at(_EXTREME, kind, best, column.unit, column, p)

    def _ranks(self, column: ColumnInfo, items: list[_Point]) -> None:
        if len(items) < 2 or not self._from_top(column) or column.key in self.unknown:
            return
        rank = self.ir.rank             # asked: the place inside a group, or by a measure that is not shown
        if rank is not None and (rank.partition_by or "." in rank.by and rank.by not in self.ir.measures):
            return
        tier = _ASKED if self.ir.rank is not None else _OTHER
        ordered = sorted(items, key=lambda p: p.value, reverse=True)
        for p in ordered:
            self._at(tier, "rank", Decimal(1 + sum(q.value > p.value for q in ordered)), None, column, p)
        for p in ordered:
            lower = next((q.value for q in ordered if q.value < p.value), None)
            if lower is not None:
                self._at(_OTHER, "gap_to_next", p.value - lower, self._difference_unit(column), column, p)

    def _bucket_changes(self, column: ColumnInfo, items: list[_Point]) -> None:
        series: dict[tuple, list[_Point]] = {}
        for p in items:
            if p.row.start is not None:
                series.setdefault(p.row.series, []).append(p)
        if len(series) == 1:                    # one line only: the change over the whole of it
            whole = sorted((p for p in items if p.row.start is not None and not p.row.partial), key=lambda p: p.row.start)
            if len(whole) > 1:
                self._add(_CHANGE, "diff", whole[-1].value - whole[0].value, self._difference_unit(column), column.name,
                          period=(whole[0].period[0], whole[-1].period[1]), side=column.side, label=OVERALL)
        changes = []
        for points in series.values():
            points.sort(key=lambda p: p.row.start)
            changes += [(b.value - a.value, b) for a, b in zip(points, points[1:])
                        if a.row.end == b.row.start and not a.row.partial and not b.row.partial]
        self._rise_and_fall(column.name, self._difference_unit(column), column.side, changes, "vs previous bucket")

    def _rise_and_fall(self, measure: str, unit: str | None, side: str | None,
                       changes: list[tuple[Decimal, _Point]], label: str) -> None:
        for kind, pick, sign in (("biggest_rise", max, 1), ("biggest_fall", min, -1)):
            moved = [(d, p) for d, p in changes if d * sign > 0]
            if not moved:
                continue
            best = pick(d for d, _ in moved)
            for d, p in moved:
                if d == best:
                    self._add(_CHANGE, kind, d, unit, measure, subject=p.row.subject, period=p.period, side=side,
                              label=label)

    def _against_baseline(self, column: ColumnInfo, points: list[_Point]) -> None:
        key = baseline_col(column.key)
        base = next((c for c in self.sr.columns if c.key == key and key in self.keys), None)
        if base is None or not self._known(base):
            return
        previous = [_Point(v, *self._before(row, data, column, base)) for data, row in zip(self.sr.rows, self.rows)
                    if (v := _number(data.get(key))) is not None]
        self._values(base, previous, "baseline")
        if not self._known(column) or base.unit != column.unit:
            return
        kwargs = _op_kwargs(self.info, column.member_id, column.member_id) | \
            {"unit_a": column.unit, "unit_b": base.unit}
        changes = []
        for p in points:
            before = _number(p.data.get(key))
            if before is None or p.row.partial or p.row.before_partial or p.row.remainder:
                continue
            diff = calc.apply_op("diff", p.value, before, **kwargs)
            pct = calc.apply_op("pct_diff", p.value, before, **kwargs)
            unit = self._difference_unit(column)
            points_apart = pct.unit == "pp"             # then the % change is the difference itself
            self._at(_ASKED, "diff", diff.value, unit, column, p,
                     pct.label if pct.value is None and not points_apart else None)
            if not points_apart:
                self._at(_ASKED, "pct_change", pct.value, pct.unit, column, p, pct.label)
            changes.append((diff.value, p))
        if len(changes) > 1 and not self.cut and not {column.key, key} & self.hidden:
            self._rise_and_fall(column.name, self._difference_unit(column), column.side, changes, "vs baseline")

    def _before(self, row: _Row, data: dict, column: ColumnInfo, base: ColumnInfo):
        """(row, data, period) of a baseline value. In a trend its bucket is the one of its own period, not of `row`."""
        if not self.timed:
            return row, data, base.period
        if row.before is not None:
            subject = (*row.series, (self.before.name, row.before[0].isoformat()))
            return replace(row, subject=subject), data, _clip(*row.before, base.period)
        same = self.ir.compare is not None and self.ir.compare.kind == "segments"
        return row, data, _clip(row.start, row.end, column.period) if same else None

    # ------------------------------------------------------------ values the engine derived from two sides
    @staticmethod
    def _ratio_unit(sides: list[ColumnInfo]) -> str | None:
        """"unit_a / unit_b" as calc.apply_op; None when a unit or the baseline side is not known."""
        known = len(sides) == 2 and sides[1].baseline and all(c.unit for c in sides)
        return f"{sides[0].unit} / {sides[1].unit}" if known else None

    def _engine_derived(self, measures: list[ColumnInfo]) -> None:
        sides = sorted(measures, key=lambda c: c.baseline)              # "a / b": the baseline last
        # an op uses two sides; with more, the ShapedRun does not say which two
        if not sides or len(sides) > 2 or not all(self._known(c) for c in sides):
            return
        compared = baseline_col(sides[0].key) in self.keys
        if len(sides) < 2 and self._guard(sides[0]) and not compared:
            return                                      # the other side's currency is not known
        exts = [self.info.metric_ext(c.member_id) for c in sides]
        same = len({c.unit for c in sides}) == 1
        money = any(e.currency_column for e in exts)
        points_apart = all(e.change_unit == "pp" for e in exts)
        difference = "pp" if points_apart else sides[0].unit
        units = {"diff": difference, "abs_diff": difference, "sum": sides[0].unit,
                 "pct_diff": "pp" if points_apart else "pct",
                 "ratio": "pct" if same and sides[0].unit else self._ratio_unit(sides)}
        allowed = {"diff": same, "abs_diff": same, "pct_diff": same, "ratio": same or not money,
                   "sum": same and all(e.additivity == "additive" for e in exts)}
        measure = " / ".join(dict.fromkeys(c.name for c in sides))
        ops = dict(_OPS)
        if points_apart:                                # pct_diff is then the difference: made once
            ops["pct_diff"] = _OPS["diff"]
            if "diff" in self.keys or any(split_derived_key(k)[0] == "diff" for k in self.run.derived_metrics):
                del ops["pct_diff"]
        if compared:                                    # _against_baseline makes these from both values
            ops = {op: v for op, v in ops.items() if op not in ("diff", "pct_diff")}

        for key, value in self.run.derived_metrics.items():
            op, of = split_derived_key(key)
            if compared and of != sides[0].key:
                continue
            if op in ops and allowed[op]:
                kind, label = ops[op]
                self._add(_ASKED, kind, _number(value), units[op], measure,
                          label=self.run.derived_labels.get(key) or label)

        for op, (kind, label) in ops.items():            # one column per op on stitched rows
            key = derived_key(op, sides[0].key) if compared else op
            if key not in self.keys or key in self.run.derived_metrics or not allowed[op]:
                continue
            changes = []
            for data, row in zip(self.sr.rows, self.rows):
                value = _number(data.get(key))
                if value is None or row.partial or row.before_partial:
                    continue
                point = _Point(value, row, data, _clip(row.start, row.end, None))
                self._add(_ASKED, kind, value, units[op], measure, subject=row.subject, period=point.period,
                          label=label)
                changes.append((value, point))
            if kind == "diff" and op != "abs_diff" and len(changes) > 1 and not self.cut and key not in self.hidden:
                self._rise_and_fall(measure, units[op], None, changes, "between sides")
