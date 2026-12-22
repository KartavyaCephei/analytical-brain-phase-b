"""Tests for phase_b.engine.bucket_position.bucket_offset."""
from __future__ import annotations

from datetime import date, datetime

import pytest

from phase_b.contracts.s1_ext import CalendarConfig
from phase_b.engine.bucket_position import bucket_offset


def _cal(
    *,
    fiscal_year_start_month: int = 1,
    week_start: str = "mon",
    calendar_type: str = "gregorian",
) -> CalendarConfig:
    return CalendarConfig(
        type=calendar_type,
        fiscal_year_start_month=fiscal_year_start_month,
        fiscal_year_label="end_year",
        week_start=week_start,
        timezone="UTC",
    )


# 1. Months: January to March gives 0, 1, 2
def test_month_offsets():
    cal = _cal()
    assert bucket_offset(date(2024, 1, 1), date(2024, 1, 15), "month", cal) == 0
    assert bucket_offset(date(2024, 2, 1), date(2024, 1, 15), "month", cal) == 1
    assert bucket_offset(date(2024, 3, 1), date(2024, 1, 15), "month", cal) == 2


# 2. Days
def test_day_offsets():
    cal = _cal()
    assert bucket_offset(date(2024, 3, 31), date(2024, 3, 1), "day", cal) == 30
    assert bucket_offset(date(2024, 2, 28), date(2024, 2, 1), "day", cal) == 27
    assert bucket_offset(date(2024, 3, 1), date(2024, 2, 1), "day", cal) == 29  # leap year


# 3. Weeks
def test_week_offsets_monday():
    cal = _cal(week_start="mon")
    # start = Wednesday March 6, 2024; first bucket = Monday March 4, 2024
    assert bucket_offset(date(2024, 3, 4), date(2024, 3, 6), "week", cal) == 0
    assert bucket_offset(date(2024, 3, 11), date(2024, 3, 6), "week", cal) == 1
    assert bucket_offset(date(2024, 3, 18), date(2024, 3, 6), "week", cal) == 2


def test_week_offsets_sunday():
    cal = _cal(week_start="sun")
    # start = Wednesday March 6, 2024; first bucket = Sunday March 3, 2024
    assert bucket_offset(date(2024, 3, 3), date(2024, 3, 6), "week", cal) == 0
    assert bucket_offset(date(2024, 3, 10), date(2024, 3, 6), "week", cal) == 1


def test_week_over_year_end():
    cal = _cal(week_start="mon")
    # start = Wednesday December 30, 2020; first bucket = Monday December 28, 2020
    assert bucket_offset(date(2020, 12, 28), date(2020, 12, 30), "week", cal) == 0
    assert bucket_offset(date(2021, 1, 4), date(2020, 12, 30), "week", cal) == 1


# 4. Fiscal quarters
def test_fiscal_quarter_offsets():
    cal = _cal(fiscal_year_start_month=4, calendar_type="fiscal_month")
    # 1 April is 0
    assert bucket_offset(date(2024, 4, 1), date(2024, 4, 1), "quarter", cal) == 0
    # 1 July is 1
    assert bucket_offset(date(2024, 7, 1), date(2024, 4, 1), "quarter", cal) == 1
    # 1 January next year is 3
    assert bucket_offset(date(2025, 1, 1), date(2024, 4, 1), "quarter", cal) == 3

    # start month 2: 1 February is 0
    cal2 = _cal(fiscal_year_start_month=2, calendar_type="fiscal_month")
    assert bucket_offset(date(2024, 2, 1), date(2024, 2, 1), "quarter", cal2) == 0
    # 1 May is 1
    assert bucket_offset(date(2024, 5, 1), date(2024, 2, 1), "quarter", cal2) == 1


# 5. Years
def test_year_offsets():
    cal = _cal()  # gregorian, fiscal_year_start_month = 1
    assert bucket_offset(date(2025, 1, 1), date(2024, 1, 1), "year", cal) == 1

    cal_fiscal = _cal(fiscal_year_start_month=4, calendar_type="fiscal_month")
    # Fiscal start month 4: bucket = Apr 1 2025, start = Apr 1 2024: offset = 1
    assert bucket_offset(date(2025, 4, 1), date(2024, 4, 1), "year", cal_fiscal) == 1
    # the first fiscal year may begin before the period
    assert bucket_offset(date(2024, 4, 1), date(2025, 1, 1), "year", cal_fiscal) == 0


def test_a_calendar_year_ignores_the_fiscal_start_month():
    cal = _cal(fiscal_year_start_month=2)       # type "gregorian"
    assert bucket_offset(date(2024, 4, 1), date(2024, 1, 1), "quarter", cal) == 1
    assert bucket_offset(date(2025, 1, 1), date(2024, 4, 1), "year", cal) == 1


def test_a_date_inside_a_fiscal_year_is_not_its_start():
    with pytest.raises(ValueError):
        bucket_offset(date(2025, 1, 1), date(2024, 4, 1), "year", _cal(fiscal_year_start_month=4, calendar_type="fiscal_month"))


# 6. Period starting on 15 May by month
def test_month_from_mid_month():
    cal = _cal()
    assert bucket_offset(date(2024, 5, 1), date(2024, 5, 15), "month", cal) == 0
    assert bucket_offset(date(2024, 6, 1), date(2024, 5, 15), "month", cal) == 1


# 7. ValueError cases
def test_unknown_grain():
    cal = _cal()
    with pytest.raises(ValueError):
        bucket_offset(date(2024, 1, 1), date(2024, 1, 1), "fortnight", cal)


def test_unsupported_calendar_type():
    cal = CalendarConfig(
        type="4-4-5",
        fiscal_year_start_month=1,
        fiscal_year_label="end_year",
        week_start="mon",
        timezone="UTC",
    )
    with pytest.raises(ValueError):
        bucket_offset(date(2024, 1, 1), date(2024, 1, 1), "month", cal)


def test_bucket_not_at_start():
    cal = _cal()
    with pytest.raises(ValueError):
        bucket_offset(date(2024, 3, 15), date(2024, 3, 1), "month", cal)


def test_bucket_before_first():
    cal = _cal()
    with pytest.raises(ValueError):
        bucket_offset(date(2024, 2, 1), date(2024, 3, 15), "month", cal)


# 8. Datetime at midnight
def test_datetime_at_midnight():
    cal = _cal()
    assert bucket_offset(datetime(2024, 3, 1, 0, 0), date(2024, 3, 1), "month", cal) == 0


def test_datetime_with_time():
    cal = _cal()
    with pytest.raises(ValueError):
        bucket_offset(datetime(2024, 3, 1, 12, 0), date(2024, 3, 1), "month", cal)
