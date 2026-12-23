"""Calculation rules (spec 7A.2, 12.2-12.4): the closed operator set with the pct_diff sign rules, share before
Top N with the remainder row, gap fill and partial periods. Pure functions: no SQL, no I/O.

Percentages are fractions (0.5 means 50 %). Bucket labels are the bucket start date as an ISO string."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from datetime import date, datetime, timedelta
from typing import Literal

from phase_b.engine.hidden import NOT_SHOWN, Hidden

Op = Literal["diff", "abs_diff", "pct_diff", "ratio", "sum"]
Grain = Literal["day", "week", "month", "quarter", "year"]

SIGN_CHANGE = "sign change"
NEW_BASELINE_ZERO = "new (baseline was 0)"
ABS_DENOMINATOR = "abs_denominator"          # flag in derived_labels when (a - b) / ABS(b) is shown


_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _finite(value: float | None, *, unit: str | None) -> Derived:
    """Never return inf or nan: a non-finite value becomes None."""
    return Derived(value if value is not None and math.isfinite(value) else None, None, unit)


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(y, m + 1, 1)


def _bucket_start(d: date, grain: Grain, week_start: str, fiscal_year_start_month: int) -> date:
    """Start date of the bucket holding `d`. Month is calendar; quarter and year follow the fiscal start month."""
    if grain == "day":
        return d
    if grain == "week":
        return d - timedelta(days=(d.weekday() - _WEEKDAYS[week_start]) % 7)
    into_year = (d.month - fiscal_year_start_month) % 12        # months since the fiscal year began
    back = {"month": 0, "quarter": into_year % 3, "year": into_year}[grain]
    return _add_months(d.replace(day=1), -back)


def _next_bucket(d: date, grain: Grain) -> date:
    if grain == "day":
        return d + timedelta(days=1)
    if grain == "week":
        return d + timedelta(days=7)
    return _add_months(d, {"month": 1, "quarter": 3, "year": 12}[grain])


def bucket_label(start: date, grain: Grain, fiscal_year_start_month: int = 1,
                 fiscal_year_label: str = "end_year", *, fiscal: bool = True) -> str:
    """Readable label for a bucket start; fiscal quarters and years use the tenant's FY naming rule."""
    if grain not in ("quarter", "year") or not fiscal:
        return start.isoformat()
    first_year = start.year if start.month >= fiscal_year_start_month else start.year - 1
    year = first_year + (1 if fiscal_year_label == "end_year" and fiscal_year_start_month > 1 else 0)
    fy = f"FY{year}"
    if grain == "year":
        return fy
    quarter = ((start.month - fiscal_year_start_month) % 12) // 3 + 1
    return f"{fy} Q{quarter}"


def _grid_key(key: date | datetime, grain: Grain, week_start: str, fiscal_year_start_month: int) -> date:
    """A row key as a date on the bucket grid. A datetime must be a midnight value; a key that is not the start
    of a bucket raises ValueError (a row is never dropped silently)."""
    if isinstance(key, datetime):
        if key.time() != datetime.min.time():
            raise ValueError(f"bucket key has a time of day: {key!r}")
        key = key.date()
    if _bucket_start(key, grain, week_start, fiscal_year_start_month) != key:
        raise ValueError(f"key {key.isoformat()} is not the start of a {grain} bucket")
    return key


@dataclass(frozen=True)
class Derived:
    """One derived value. `value` None = not shown (never 0, never Infinity). `label` explains why, or flags
    the abs_denominator mode. `unit` is the unit of the value ("pct", "pp", a measure unit, "unit_a / unit_b")."""
    value: float | None
    label: str | None = None
    unit: str | None = None


def apply_op(op: Op, a: float | None, b: float | None, *, unit_a: str | None = None,
             unit_b: str | None = None, change_unit: str = "pct",
             negative_baseline_mode: str = "suppress") -> Derived:
    """One op of 7A.2 on two engine values; `b` is the baseline. A None side gives a None value."""
    if op not in ("diff", "abs_diff", "pct_diff", "ratio", "sum"):
        raise ValueError(f"unknown op: {op!r}")
    if isinstance(a, Hidden) or isinstance(b, Hidden):      # PRV-16: the result would give the hidden number away
        return Derived(None, NOT_SHOWN)
    if op == "pct_diff":
        return pct_diff(a, b, negative_baseline_mode=negative_baseline_mode, change_unit=change_unit)
    if a is None or b is None:
        return Derived(None)
    if op == "ratio":
        if unit_a is None and unit_b is None:
            unit = None                                   # no unit on either side is not "the same unit"
        else:
            unit = "pct" if unit_a == unit_b else (f"{unit_a} / {unit_b}" if unit_a and unit_b else None)
        return _finite(a / b if b != 0 else None, unit=unit)
    value = {"diff": a - b, "abs_diff": abs(a - b), "sum": a + b}[op]
    return _finite(value, unit=unit_a)


def pct_diff(a: float | None, b: float | None, *, negative_baseline_mode: str = "suppress",
             change_unit: str = "pct") -> Derived:
    """(a - b) / b with the 12.3 rules; with change_unit "pp" the value is a - b in percentage points."""
    if a is None or b is None:
        return Derived(None)
    if change_unit == "pp":
        return _finite(a - b, unit="pp")
    if b == 0:
        return Derived(None, NEW_BASELINE_ZERO, "pct")
    flagged = b < 0 or a < 0 < b                  # negative baseline or sign change
    if flagged and negative_baseline_mode != "abs_denominator":
        return Derived(None, SIGN_CHANGE, "pct")
    d = _finite((a - b) / abs(b), unit="pct")
    return Derived(d.value, ABS_DENOMINATOR if flagged and d.value is not None else None, "pct")


@dataclass(frozen=True)
class ShareRow:
    key: object
    value: float | None
    share: float | None
    is_remainder: bool = False


def share_top_n(rows: list[tuple[object, float | None]], total: float | None, n: int | None, *,
                remainder_row: bool, remainder_label: str, additive: bool = True,
                truncated: bool = False) -> list[ShareRow]:
    """Share of the full `total` (computed before the cut), then the Top N cut, then the remainder row.
    The remainder value is None (so is its share) when the measure is not additive, when the rows were cut by a
    limit (`truncated`), or when every dropped value is None. One hidden value or total hides every share (PRV-16): the
    total and the other shares would give the hidden value by a subtraction."""
    hidden = isinstance(total, Hidden) or any(isinstance(v, Hidden) for _, v in rows)

    def share(v: float | None) -> float | None:
        if hidden:
            return NOT_SHOWN
        return v / total if v is not None and total else None

    kept = rows if n is None else rows[:n]
    out = [ShareRow(k, v, share(v)) for k, v in kept]
    dropped = rows[len(kept):]
    if remainder_row and dropped:
        real = [v for _, v in dropped if v is not None]
        rest = NOT_SHOWN if any(isinstance(v, Hidden) for v in real) else \
            sum(real) if real and additive and not truncated else None
        out.append(ShareRow(remainder_label, rest, share(rest), is_remainder=True))
    return out


@dataclass(frozen=True)
class GapFill:
    rows: list[tuple[date, float | None]]
    filled: list[str]                         # bucket labels that were filled (HowMade.gap_fill)
    no_data: list[str] = field(default_factory=list)   # Q13: buckets after fill_until, kept with None ("no data yet")


def gap_fill(rows: list[tuple[date, float | None]], start: date, end: date, grain: Grain, *,
             additivity: str, week_start: str = "mon", fiscal_year_start_month: int = 1,
             fill_until: date | None = None) -> GapFill:
    """Fill missing buckets in [start, end): 0 for additive measures, None for ratios and snapshots.
    `fill_until` (the data_as_of date): a missing bucket that starts after it is kept with None (never 0)
    and listed in `no_data`. The bucket holding that date is still filled (it is the partial bucket).
    Real rows are always kept."""
    first = _bucket_start(start, grain, week_start, fiscal_year_start_month)
    have: dict[date, float | None] = {}
    for k, v in rows:
        g = _grid_key(k, grain, week_start, fiscal_year_start_month)
        if g < first or g >= end:
            raise ValueError(f"gap_fill: row key {g.isoformat()} is outside the grid [{first.isoformat()}, {end.isoformat()})")
        if g in have:
            raise ValueError(f"gap_fill: two rows on the bucket {g.isoformat()}")
        have[g] = v
    out: list[tuple[date, float | None]] = []
    filled: list[str] = []
    no_data: list[str] = []
    fill_value = 0 if additivity == "additive" else None
    d = first
    while d < end:
        if d in have:
            out.append((d, have[d]))
        elif fill_until is None or d <= fill_until:
            out.append((d, fill_value))
            filled.append(d.isoformat())
        else:
            out.append((d, None))
            no_data.append(d.isoformat())
        d = _next_bucket(d, grain)
    return GapFill(out, filled, no_data)


def partial_periods(bucket_starts: list[date], grain: Grain, today: date, *, week_start: str = "mon",
                    fiscal_year_start_month: int = 1) -> list[str]:
    """Labels of the open (current, not yet complete) buckets: is_partial_period = true."""
    current = _bucket_start(today, grain, week_start, fiscal_year_start_month)
    keys = [_grid_key(d, grain, week_start, fiscal_year_start_month) for d in bucket_starts]
    return [d.isoformat() for d in keys if d == current]
