"""Benchmarks of a measure (spec block D, step 9). Empty until benchmarks are built."""
from __future__ import annotations

from phase_b.contracts.ir import BenchmarkUse
from phase_b.contracts.s1_ext import Benchmark
from phase_b.contracts.user import UserContext


def choose(info, user: UserContext, measure: str, use: BenchmarkUse) -> Benchmark | None:
    """The typed benchmark of `measure` that this use means (BEN-6), from those whose members the user may see; None:
    there is none."""
    return None
