"""Pure ranking contract shared by result paths."""

from decimal import Decimal

import pytest

from phase_b.contracts.ir import Rank
from phase_b.engine.ranking import rank_rows


@pytest.mark.parametrize("mode,expected,positions", [
    ("rank", [0, 1], {0: 1, 1: 1}),
    ("dense_rank", [0, 1, 2], {0: 1, 1: 1, 2: 2}),
    ("row_number", [0, 1], {0: 1, 1: 2}),
])
def test_three_modes_with_tie_at_n(mode, expected, positions):
    rows = [(10,), (10,), (8,), (7,)]
    assert rank_rows(rows, 0, Rank(by="amount", n=2, rank_mode=mode), []) == (expected, positions)


@pytest.mark.parametrize("direction,expected", [
    ("desc", ([1, 2, 0, 3], {1: 1, 2: 1, 0: 3, 3: 4})),
    ("asc", ([0, 1, 2, 3], {0: 1, 1: 2, 2: 2, 3: 4})),
])
def test_both_directions_keep_blanks_last(direction, expected):
    rows = [(1,), (3,), (3,), (None,)]
    assert rank_rows(rows, 0, Rank(by="amount", direction=direction, n=4), []) == expected


def test_partition_and_blank_group():
    rows = [("A", 5), ("B", 7), (None, 3), ("A", 4), ("B", 7), (None, 8)]
    rank = Rank(by="amount", n=1, partition_by=["group"])
    assert rank_rows(rows, 1, rank, [0]) == ([0, 1, 4, 5], {0: 1, 1: 1, 4: 1, 5: 1})


@pytest.mark.parametrize("mode", ["rank", "dense_rank", "row_number"])
def test_n_larger_than_rows_and_empty(mode):
    rank = Rank(by="amount", n=5, rank_mode=mode)
    assert rank_rows([(2,), (None,), (1,)], 0, rank, []) == ([0, 2, 1], {0: 1, 2: 2, 1: 3})
    assert rank_rows([], 0, rank, []) == ([], {})


def test_decimal_and_negative_values():
    rows = [(Decimal("-1.2"),), (Decimal("2.1"),), (Decimal("-1.2"),)]
    assert rank_rows(rows, 0, Rank(by="amount", n=2), []) == ([1, 0, 2], {1: 1, 0: 2, 2: 2})


def test_equal_rows_keep_input_order():
    rows = [("first", 4), ("second", 4), ("third", 4)]
    assert rank_rows(rows, 1, Rank(by="amount", n=2), []) == ([0, 1, 2], {0: 1, 1: 1, 2: 1})


@pytest.mark.parametrize("mode", ["rank", "dense_rank", "row_number"])
def test_blanks_fill_free_places_and_never_go_past_n(mode):
    rank = Rank(by="amount", n=2, rank_mode=mode)
    assert rank_rows([(None,), (5,), (None,)], 0, rank, []) == ([1, 0], {1: 1, 0: 2})
    assert rank_rows([(5,), (5,), (None,)], 0, rank, [])[0] == [0, 1]
    assert rank_rows([(None,), (None,), (None,)], 0, rank, [])[0] == [0, 1]


def test_blanks_that_are_kept_have_the_number_of_sql_rank():
    """RANK() OVER (ORDER BY amount DESC NULLS LAST): equal blanks share a number."""
    assert rank_rows([(5,), (None,), (None,)], 0, Rank(by="amount", n=3), []) == ([0, 1, 2], {0: 1, 1: 2, 2: 2})
