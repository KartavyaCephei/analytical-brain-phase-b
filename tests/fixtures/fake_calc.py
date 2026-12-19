"""Recording delegate for the real calculation API; contains no calculation rules.

Optional result transforms support pass-through assertions. Every call still invokes
real calc first, so signatures and input validation cannot be bypassed by a sentinel.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from phase_b.engine import calc
from phase_b.engine.calc import Derived, GapFill, ShareRow


@dataclass
class Call:
    name: str
    args: tuple
    kwargs: dict


class SpyCalc:
    def __init__(self, transforms: dict[str, Callable] | None = None):
        self.transforms = transforms or {}
        self.calls: list[Call] = []

    def calls_of(self, name: str) -> list[Call]:
        return [c for c in self.calls if c.name == name]

    def _call(self, name, *args, **kwargs):
        self.calls.append(Call(name, args, dict(kwargs)))
        result = getattr(calc, name)(*args, **kwargs)
        transform = self.transforms.get(name)
        return transform(result) if transform is not None else result

    def apply_op(self, op, a, b, **kwargs):
        return self._call("apply_op", op, a, b, **kwargs)

    def share_top_n(self, rows, total, n, **kwargs):
        return self._call("share_top_n", rows, total, n, **kwargs)

    def gap_fill(self, rows, start, end, grain, **kwargs):
        return self._call("gap_fill", rows, start, end, grain, **kwargs)

    def partial_periods(self, bucket_starts, grain, today, **kwargs):
        return self._call("partial_periods", bucket_starts, grain, today, **kwargs)
