"""Join complete, already aggregated results by key (v1.1 CMP-8, MEA-5). Pure.

Keys are matched exactly first. Two different keys that are close (the same after case, end spaces and Unicode
form are ignored) are refused when each is on a side that lacks the other: code never chooses.

Exact key, part by part: blank matches blank only; numbers match by value (a float by its shortest text); a truth
value is not a number; text is never a number; a date is the date-time at midnight; date-times with a time zone
match by instant. A key column that has values both with and without a zone is refused: the zone would be a guess."""
from __future__ import annotations

import datetime as dt
import unicodedata
from decimal import Decimal
from itertools import combinations


class MergeRefusal(Exception):
    def __init__(self, code: str, detail: str | None = None):
        super().__init__(f"{code}: {detail or ''}".strip())
        self.code, self.detail = code, detail


def _exact(v) -> tuple:
    if isinstance(v, bool):                                         # before int: bool is a subclass
        return "bool", v
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
        return "number", "nan" if d.is_nan() else d
    if isinstance(v, dt.datetime):                                  # before date: datetime is a subclass
        if v.utcoffset() is not None:
            return "instant", v.astimezone(dt.timezone.utc)
        return ("day", v.date()) if v.time() == dt.time() else ("local", v)
    if isinstance(v, dt.date):
        return "day", v
    return type(v).__name__, v


def _fold(s: str) -> str:
    """Unicode canonical caseless form, without end spaces."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", s).casefold()).strip()


def _close(part: tuple) -> tuple:
    tag, v = part
    if tag == "str":
        return tag, _fold(v)
    if tag == "bool":                                               # True and 1 are refused, never joined
        return "number", Decimal(int(v))
    return part


def merge_rows(sides: list[list[tuple]], key_count: int, complete: list[bool],
               widths: list[int] | None = None) -> list[tuple]:
    """Each side's rows are (keys..., measures...), one row per key. Output, in first-seen order: the keys as
    first seen, each side's measures in side order (None when the side lacks the key, never 0), then the presence
    flags 1 / 0. `widths`: the number of measures of each side; without it a side with no rows contributes no measure
    columns (its width is unknown), only its flag."""
    if len(sides) != len(complete):
        raise ValueError("one complete flag per side")
    cut = [i for i, c in enumerate(complete) if not c]
    if cut:
        raise MergeRefusal("cross_fact_truncated_v1_1", f"truncated sides: {cut}")
    found = []
    for s, rows in enumerate(sides):
        w = {len(r) - key_count for r in rows}
        if len(w) > 1 or any(x < 0 for x in w) or (widths and w - {widths[s]}):
            raise MergeRefusal("merge_width_mismatch", f"rows of side {s} differ in width")
        found.append(w.pop() if w else 0)
    widths = widths or found

    merged: dict[tuple, tuple[tuple, dict[int, tuple]]] = {}        # exact key -> (keys as seen, side -> measures)
    for s, rows in enumerate(sides):
        for r in rows:
            key = tuple(r[:key_count])
            parts = merged.setdefault(tuple(map(_exact, key)), (key, {}))[1]
            if s in parts:
                raise MergeRefusal("merge_key_repeated", f"side {s} is not aggregated")
            parts[s] = tuple(r[key_count:])

    for column in zip(*merged):
        tags = {tag for tag, _ in column}
        if "instant" in tags and tags & {"day", "local"}:
            raise MergeRefusal("merge_key_ambiguous", "a key has values with and without a time zone")
    groups: dict[tuple, list[set[int]]] = {}
    for exact, (_, parts) in merged.items():
        groups.setdefault(tuple(map(_close, exact)), []).append(set(parts))
    for present in groups.values():
        if any(a - b and b - a for a, b in combinations(present, 2)):
            raise MergeRefusal("merge_key_ambiguous", "keys of two sides differ only by case, spaces or type")

    out = []
    for key, parts in merged.values():
        meas: list = []
        for s, width in enumerate(widths):
            meas += parts.get(s, [None] * width)
        out.append(key + tuple(meas) + tuple(int(s in parts) for s in range(len(sides))))
    return out
