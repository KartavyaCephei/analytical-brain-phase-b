"""The real 4d/4e steps for TurnDeps, in place of the fakes of flow/steps.py.

    deps = TurnDeps(..., **real_steps(engine=engine, llm=llm, store_connect=store_connect), answer=..., ...)

B13NumberCheck and the in-narrate check of B12Narrate both use the tenant locale of the turn's context."""
from __future__ import annotations

from typing import Callable

from phase_b.config import LIMITS, Limits
from phase_b.flow.freshness import freshness_for
from phase_b.flow.step_narrate import B12Narrate, B13NumberCheck
from phase_b.flow.step_shape import B10ShapeStep
from phase_b.flow.step_visuals import DefaultCardVisualsStep


def real_steps(*, engine, llm, store_connect: Callable, limits: Limits = LIMITS) -> dict:
    """shape (4d B10), card_visuals (4d), narrate (4e B12), number_check (4e B13) and freshness_for (HON-51)."""
    return {"shape": B10ShapeStep(engine, store_connect, limits=limits),
            "card_visuals": DefaultCardVisualsStep(),
            "narrate": B12Narrate(llm, limits=limits),
            "number_check": B13NumberCheck(),
            "freshness_for": freshness_for(engine, store_connect)}
