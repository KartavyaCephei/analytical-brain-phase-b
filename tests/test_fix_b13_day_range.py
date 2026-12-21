"""Live finding (19 Dec 2026): B13 rejected a correct narrative that wrote the card period as a day range,
"D to D Month YYYY": only "D Month YYYY" was blanked as a date, so the bare start day failed as
number_not_in_card. Also row_count, which B12 is given as card data, was never a source value. Rules now:
- a day range with its month and year is a date when both days are valid and the year has provenance
  (card period or question), like every other date;
- the run's row_count is a source value.
Synthetic locale and values; no database, no LLM."""
from __future__ import annotations

import pytest

from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow.b10_shape import ShapedRun
from phase_b.flow.b13_check import check_card

LOCALE = LocaleConfig(babel_locale="en_IN", currency_symbol="$", compact_scales=[(1000, "K"), (1000000, "M")])


def _src(value=1234, *, rows=None, row_count=None, subtitle="2025-10-01 to 2025-10-31"):
    rows = rows if rows is not None else [{"measure": value}]
    run = QueryRun(run_id="r1", sub_question_id="c1", purpose="headline_kpi", ir=None, sql=None, params=None,
                   statements=0, rows_meta=RowsMeta(row_count=len(rows) if row_count is None else row_count,
                                                    truncated=False, grand_total=None),
                   shape="scalar", derived_metrics={}, derived_labels={}, status="ok")
    return ShapedRun(run, rows, subtitle, "Measure", "m", None)


def _ok(text, src=None):
    return check_card(text, [src or _src()], locale=LOCALE).ok


@pytest.mark.parametrize("text", [
    "Sales were 1,234 from 1 to 31 October 2025.",
    "Sales were 1,234 for 1-31 October 2025.",
    "Sales were 1,234 for 1 – 31 October 2025.",
    "Sales were 1,234 for October 1-31, 2025.",
    "Sales were 1,234 for October 1 to 31, 2025.",
    "Sales were 1,234 from 1 October to 31 October 2025.",      # already passed before; kept
])
def test_a_day_range_with_month_and_year_is_a_date(text):
    assert _ok(text)


@pytest.mark.parametrize("text", [
    "Sales were 1,234 from 1 to 32 October 2025.",     # not a valid day
    "Sales were 1,234 from 0 to 31 October 2025.",
    "Sales were 1,234 from 1 to 31 October 2019.",     # year without provenance
    "Sales were 1,234 from 7 to 31 October.",          # no year: never exempt
])
def test_invalid_or_unproven_day_ranges_still_fail(text):
    assert not _ok(text)


def test_a_wrong_measure_next_to_a_valid_day_range_still_fails():
    assert not _ok("Sales were 9,999 from 1 to 31 October 2025.")


def test_row_count_is_a_source_value():
    src = _src(rows=[{"measure": 10}, {"measure": 20}, {"measure": 30}], row_count=3)
    assert check_card("Across 3 zones the largest was 30.", [src], locale=LOCALE).ok


def test_a_count_that_is_not_the_row_count_still_fails():
    src = _src(rows=[{"measure": 10}, {"measure": 20}, {"measure": 30}], row_count=3)
    assert not check_card("Across 4 zones the largest was 30.", [src], locale=LOCALE).ok
