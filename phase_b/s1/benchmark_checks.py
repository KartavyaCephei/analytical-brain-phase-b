"""Load checks of the typed benchmarks (spec block D, step 9, BEN-17). No warehouse statement."""
from __future__ import annotations

from phase_b.contracts.s1_ext import Benchmark
from phase_b.s1.errors import LoaderRefusal

_OSSIE = {"higher_is_better": "increase", "lower_is_better": "decrease"}


def _direction(metric: dict, ext) -> str | None:
    """The direction of a measure in the order of BEN-1 (flow/benchmarks.direction, on the loader's model)."""
    if ext.desired_direction is not None:
        return None if ext.desired_direction == "neutral" else ext.desired_direction
    if ext.higher_is_better is not None:
        return "increase" if ext.higher_is_better else "decrease"
    return _OSSIE.get((metric.get("extended_metadata") or {}).get("desired_direction"))


def check(m) -> None:
    """Raise LoaderRefusal when a typed benchmark of the model `m` cannot be compared. BEN-17: with direction
    `increase` the critical limit `bad` must be below the warning limit `warn`; with `decrease`, above. Equal limits
    are refused too: the warning limit could never be reached alone."""
    for mid, ext in m.metric_ext.items():
        dirn = _direction(m.metrics.get(mid) or {}, ext)
        for b in ext.benchmarks:
            if not isinstance(b, Benchmark) or b.kind != "threshold" or b.warn is None or b.bad is None:
                continue
            ok = b.bad < b.warn if dirn == "increase" else b.bad > b.warn if dirn == "decrease" else True
            if not ok:
                raise LoaderRefusal("benchmark_limits_reversed", {"member": mid, "benchmark": b.name,
                                                                  "direction": dirn})
