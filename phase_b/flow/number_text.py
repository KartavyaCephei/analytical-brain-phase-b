"""UI-1, UI-2, UI-4: the ready text of a value that the screen shows. The rules of a number are those of the sentence
(text_repair.number_text), those of a date are flow/fmt.py: no second rule set."""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from decimal import Decimal

from babel.dates import format_date

from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow import fmt
from phase_b.flow.facts import Fact
from phase_b.flow.text_repair import number_text

_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_STEPS = (Decimal(1), Decimal(2), Decimal("2.5"), Decimal(5))
_MOST, _FEWEST = 6, 4                  # ticks of an axis


def number(value: float | int | Decimal, unit: str | None, locale: LocaleConfig) -> str:
    """A value as the sentence writes it, with its sign. `unit` "pct" and "pp": `value` is a fraction."""
    return number_text(Fact(id="", kind="value", value=Decimal(str(value)), unit=unit, measure="", subject=(),
                            period=None, side=None, run_id="", label=None), locale)


def unknown(locale: LocaleConfig) -> str:
    return locale.null_display_label


def date_text(value: str, grain: str | None, locale: LocaleConfig) -> str:
    """An ISO date (or instant) in words; another text as it is, also one that only looks like a date."""
    found = _DATE.fullmatch(value)
    if found is None:
        return value
    try:
        day = date.fromisoformat(found[1])
    except ValueError:              # no such day: it is a label, as fmt.localize_dates treats it
        return value
    if grain == "year":
        return str(day.year)
    if grain == "quarter":
        return f"Q{(day.month - 1) // 3 + 1} {day.year}"
    if grain == "month":
        return fmt.period((day, (day.replace(day=28) + timedelta(days=4)).replace(day=1)), locale)
    return fmt.local_date(day, locale)


def weekday_date(day: date, locale: LocaleConfig) -> str:
    return format_date(day, format="full", locale=fmt._locale(locale))


def ticks(low: float, high: float, unit: str | None, locale: LocaleConfig, *,
          with_zero: bool) -> list[tuple[float, str]]:
    """Four to six round values from `low` or below to `high` or above, each with its own text. A step is widened
    while two ticks would have the same text."""
    lo, hi = Decimal(str(low)), Decimal(str(high))
    if with_zero:
        lo, hi = min(lo, Decimal(0)), max(hi, Decimal(0))
    if lo == hi:
        margin = abs(lo) / 10 or Decimal(1)
        lo, hi = (lo if not lo else lo - margin), hi + margin
    power = math.floor(math.log10(float(hi - lo))) - 1
    while True:
        for base in _STEPS:
            step = base.scaleb(power)
            first, last = math.floor(lo / step), math.ceil(hi / step)
            if last - first + 1 > _MOST:
                continue
            last = max(last, first + _FEWEST - 1)
            out = [(float(n * step), number(n * step, unit, locale)) for n in range(first, last + 1)]
            if len({text for _, text in out}) == len(out):
                return out
        power += 1
