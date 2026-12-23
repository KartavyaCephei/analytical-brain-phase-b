"""The calendar of the time buckets of one query, and the place of a bucket inside its period, counted from 0: it lines
up the buckets of two compared periods."""
from __future__ import annotations

from datetime import date

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.s1_ext import CalendarConfig
from phase_b.engine import calc
from phase_b.engine.calc import _bucket_start, _grid_key, _next_bucket

_GRAINS = ("day", "week", "month", "quarter", "year")


def _year_start(cal: CalendarConfig) -> int:
    return cal.fiscal_year_start_month if cal.type == "fiscal_month" else 1


def bucket_calendar(ir: IRv1, cal: CalendarConfig) -> CalendarConfig:
    """The calendar of the quarter and year buckets of `ir` (FLT-8: empty means the client calendar). The one place that
    decides it: a calendar without a fiscal year always comes back with start month 1."""
    if cal.type == "fiscal_month" and ir.time_grain_calendar != "gregorian":
        return cal
    return cal.model_copy(update={"type": "gregorian", "fiscal_year_start_month": 1}) \
        if cal.type in ("gregorian", "fiscal_month") else cal


def align_range(tr: TimeRange, ir: IRv1, cal: CalendarConfig, *, asked: bool = True) -> TimeRange:
    """A relative range counts its quarters and years in the calendar of the buckets (FLT-9). ValueError when the question
    (`asked`: not a default of the model) names another calendar for the range."""
    if tr.kind != "relative" or ir.time_grain not in ("quarter", "year"):
        return tr
    wanted = "fiscal" if bucket_calendar(ir, cal).type == "fiscal_month" else "gregorian"
    if asked and tr.unit in ("quarter", "half", "year") and "calendar" in tr.model_fields_set \
            and tr.calendar != wanted and cal.type == "fiscal_month" and cal.fiscal_year_start_month != 1:
        raise ValueError("the range and the buckets have different calendars")
    return tr.model_copy(update={"calendar": wanted})


def label_of(start: date, grain: str, ir: IRv1, cal: CalendarConfig) -> str:
    """The bucket as the reader sees it: "FY2026 Q1" for a fiscal quarter or year, else the date of its first day."""
    used = bucket_calendar(ir, cal)
    return calc.bucket_label(start, grain, used.fiscal_year_start_month, used.fiscal_year_label,
                             fiscal=used.type == "fiscal_month")


def buckets_of(start: date, end: date, grain: str, cal: CalendarConfig) -> list[date]:
    """The start of every bucket of the period [start, end); the place in the list is the bucket_offset."""
    out = [_bucket_start(start, grain, cal.week_start, _year_start(cal))]
    while (after := _next_bucket(out[-1], grain)) < end:
        out.append(after)
    return out


def bucket_offset(bucket: date, start: date, grain: str, cal: CalendarConfig) -> int:
    """0 = the bucket that contains `start`, 1 = the next one, and so on; a missing bucket keeps its number.

    `bucket` is the exact start of a bucket (a midnight datetime is accepted); the first one may begin before `start`.
    Quarters and years follow the fiscal year only for the calendar type "fiscal_month". Any other grain, calendar type
    or bucket raises ValueError."""
    if grain not in _GRAINS:
        raise ValueError(f"unknown grain: {grain!r}")
    if cal.type not in ("gregorian", "fiscal_month"):
        raise ValueError(f"unsupported calendar type: {cal.type!r}")
    year_start = _year_start(cal)
    bucket = _grid_key(bucket, grain, cal.week_start, year_start)
    first = _bucket_start(start, grain, cal.week_start, year_start)
    if bucket < first:
        raise ValueError(f"bucket {bucket.isoformat()} is before the first bucket {first.isoformat()}")
    if grain in ("day", "week"):
        return (bucket - first).days // (7 if grain == "week" else 1)
    months = (bucket.year - first.year) * 12 + bucket.month - first.month       # both are bucket starts: exact
    return months // {"month": 1, "quarter": 3, "year": 12}[grain]
