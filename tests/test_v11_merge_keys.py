"""v1.1 Task 14 (CMP-8, MEA-5): complete results are joined by key, or refused. Pure."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from phase_b.engine.crossview import python_merge
from phase_b.engine.merge_keys import MergeRefusal, merge_rows

D = dt.date(2026, 1, 1)
MIDNIGHT = dt.datetime(2026, 1, 1)
UTC = dt.timezone.utc


def merge(*sides, keys=1, complete=None):
    return merge_rows(list(sides), keys, complete or [True] * len(sides))


def refused(*sides, code="merge_key_ambiguous", **kw):
    with pytest.raises(MergeRefusal) as exc:
        merge(*sides, **kw)
    assert exc.value.code == code


def one(a, b):
    """One key per side."""
    return merge([(a, 10)], [(b, 20)])


def apart(a, b):
    assert [r[1:] for r in one(a, b)] == [(10, None, 1, 0), (None, 20, 0, 1)]


def joined(a, b):
    assert [r[1:] for r in one(a, b)] == [(10, 20, 1, 1)]


def test_exact_keys_and_blank_keys_match_and_a_missing_side_is_none():
    got = merge([("x", 1), (None, 5), ("", 7)], [(None, 50), ("y", 2)])
    assert got == [("x", 1, None, 1, 0), (None, 5, 50, 1, 1), ("", 7, None, 1, 0), ("y", None, 2, 0, 1)]


def test_keys_that_differ_only_by_case_end_spaces_or_unicode_form_refuse():
    for a, b in [("abc", "ABC"), ("abc", "abc "), ("abc", " abc"), ("straße", "STRASSE"),
                 ("caf\u00e9", "cafe\u0301")]:
        refused([(a, 1)], [(b, 2)])
    apart("abc", "a bc")


def test_two_close_keys_refuse_only_when_each_side_has_one_the_other_lacks():
    both = [("abc", 1), ("ABC", 2)]
    assert merge(both, both) == [("abc", 1, 1, 1, 1), ("ABC", 2, 2, 1, 1)]
    assert merge(both, [("abc", 3)]) == [("abc", 1, 3, 1, 1), ("ABC", 2, None, 1, 0)]
    refused(both, [("Abc", 3)])


def test_a_composite_key_refuses_only_when_every_part_is_close():
    refused([("abc", 1, 10)], [("ABC", 1, 20)], keys=2)
    assert len(merge([("abc", 1, 10)], [("ABC", 2, 20)], keys=2)) == 2


def test_numbers_match_by_value_text_does_not_and_a_truth_value_is_not_a_number():
    joined(1, 1.0)
    joined(1, Decimal("1.00"))
    joined(0.1, Decimal("0.1"))
    joined(float("nan"), Decimal("NaN"))
    apart(1, "1")
    refused([(True, 1)], [(1, 2)])


def test_a_date_matches_midnight_and_a_time_zone_is_never_guessed():
    joined(D, MIDNIGHT)
    apart(D, MIDNIGHT.replace(hour=1))
    joined(MIDNIGHT.replace(tzinfo=UTC), dt.datetime(2026, 1, 1, 2, tzinfo=dt.timezone(dt.timedelta(hours=2))))
    refused([(D, 1)], [(MIDNIGHT.replace(tzinfo=UTC), 2)])
    refused([(MIDNIGHT, 1)], [(MIDNIGHT.replace(hour=5, tzinfo=UTC), 2)])


def test_three_sides():
    got = merge([("x", 1)], [("x", 2), ("y", 3)], [("y", 4)])
    assert got == [("x", 1, 2, None, 1, 1, 0), ("y", None, 3, 4, 0, 1, 1)]
    refused([("abc", 1)], [("abc", 2)], [("ABC", 3)])


def test_a_cut_side_a_repeated_key_and_unequal_widths_refuse():
    refused([("x", 1)], [("x", 2)], complete=[True, False], code="cross_fact_truncated_v1_1")
    refused([("x", 1), ("x", 2)], [], code="merge_key_repeated")
    refused([(D, 1), (MIDNIGHT, 2)], [], code="merge_key_repeated")
    refused([("x", 1), ("y", 2, 3)], [], code="merge_width_mismatch")
    refused([(1,)], [], keys=2, code="merge_width_mismatch")
    with pytest.raises(ValueError):
        merge_rows([[("x", 1)]], 1, [])


def test_the_output_equals_python_merge_when_no_key_is_ambiguous():
    for sides, keys, expected in [
        ([[(1, 10), (2, 20), (None, 5)], [(2, 200), (3, 300), (None, 50)]], 1,
         [(1, 10, None, 1, 0), (2, 20, 200, 1, 1), (None, 5, 50, 1, 1), (3, None, 300, 0, 1)]),
        ([[("a", None, 1)], [], [("a", None, 3), ("b", "c", 4)]], 2,
         [("a", None, 1, 3, 1, 0, 1), ("b", "c", None, 4, 0, 0, 1)]),
        ([[(10,)], [(20,)]], 0, [(10, 20, 1, 1)]),
    ]:
        assert merge_rows(sides, keys, [True] * len(sides)) == expected
        assert python_merge(sides, [False] * len(sides), keys) == expected
