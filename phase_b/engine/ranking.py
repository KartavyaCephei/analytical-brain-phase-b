"""Pure ranking of result rows by one column, optionally within partitions."""
from __future__ import annotations

from phase_b.contracts.ir import Rank
from phase_b.engine.hidden import order_value


def _sorted_nulls_last(rows: list[tuple], perm: list[int], at: int, desc: bool) -> list[int]:
    value = {j: order_value(rows[j][at]) for j in perm}     # a hidden count: below every count that is shown
    present = [j for j in perm if value[j] is not None]
    present.sort(key=value.__getitem__, reverse=desc)
    return present + [j for j in perm if value[j] is None]


def rank_rows(rows: list[tuple], by: int, rank: Rank, partition: list[int]) -> tuple[list[int], dict[int, int]]:
    """Return kept row indexes in rank order and the rank number for each.

    Sorting is stable, and equal values at the cutoff are retained for rank and
    dense_rank. NULLs come last and only fill the places that are still free up
    to n: they never extend the result. Partitions follow first appearance.
    """
    groups: dict[tuple, list[int]] = {}
    for j, row in enumerate(rows):
        groups.setdefault(tuple(row[k] for k in partition), []).append(j)
    kept: list[int] = []
    rank_n: dict[int, int] = {}
    for group in groups.values():
        ordered = _sorted_nulls_last(rows, group, by, rank.direction == "desc")
        previous, sparse, dense = object(), 0, 0
        for position, j in enumerate(ordered, 1):
            if rows[j][by] != previous or rank.rank_mode == "row_number":
                sparse, dense, previous = position, dense + 1, rows[j][by]
            number = {"rank": sparse, "dense_rank": dense, "row_number": position}[rank.rank_mode]
            if number <= rank.n and (rows[j][by] is not None or position <= rank.n):
                kept.append(j)
                rank_n[j] = number
    kept.sort(key=lambda j: rank_n[j])
    return kept, rank_n
