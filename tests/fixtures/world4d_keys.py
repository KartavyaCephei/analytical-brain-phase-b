"""Shared key names for the Step 4d test fixtures (B10 shape and visuals).

The single definition lives in phase_b/flow/b10_shape.py (derived_key, baseline_col,
split_derived_key). These wrappers import it lazily so the test names keep working.
"""
from __future__ import annotations


def derived_key(op: str, measure: str) -> str:
    from phase_b.flow.b10_shape import derived_key as f
    return f(op, measure)


def baseline_col(measure: str) -> str:
    from phase_b.flow.b10_shape import baseline_col as f
    return f(measure)
