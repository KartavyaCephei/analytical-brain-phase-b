"""A number that is not shown because the group is too small (spec 5.3). It is a text, so no calculation can take it by
mistake: a place that calculates asks `number`, a place that only sorts or compares with an allowed limit asks
`order_value`."""
from __future__ import annotations


class Hidden(str):
    """A cell without its number."""


class Masked(str):
    """The masked name of one person. Two equal texts are not the same person."""


class Fewer(Hidden):
    """A count of people from 1 to N-1: "fewer than N"."""


NOT_SHOWN = Hidden("not shown")         # a value calculated from such a count


def shown(value, label):
    """The cell of a derived value: "not shown" when a hidden number was in its calculation."""
    return label if isinstance(label, Hidden) else value


def number(cell):
    """The value to calculate with: None for a hidden one."""
    return None if isinstance(cell, Hidden) else cell


def order_value(cell):
    """The value to sort by: a hidden count is more than 0 and less than every count that is shown. All are equal."""
    return 0.5 if isinstance(cell, Fewer) else number(cell)
