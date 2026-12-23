"""The factory of the real 4d/4e steps for TurnDeps (in place of the fakes). No database; synthetic names."""
from __future__ import annotations

from phase_b.flow import steps


def test_real_steps_gives_the_four_real_steps_for_turn_deps():
    from phase_b.flow.real_steps import real_steps
    from phase_b.flow.step_narrate import B12Narrate, B13NumberCheck
    from phase_b.flow.step_shape import B10ShapeStep
    from phase_b.flow.step_visuals import DefaultCardVisualsStep

    out = real_steps(engine=object(), llm=object(), store_connect=lambda: None)
    assert set(out) == {"shape", "card_visuals", "narrate", "number_check", "freshness_for"}
    assert isinstance(out["shape"], B10ShapeStep) and isinstance(out["shape"], steps.ShapeStep)
    assert isinstance(out["card_visuals"], DefaultCardVisualsStep)
    assert isinstance(out["card_visuals"], steps.CardVisualsStep)
    assert isinstance(out["narrate"], B12Narrate) and isinstance(out["narrate"], steps.NarrateStep)
    assert isinstance(out["number_check"], B13NumberCheck) and isinstance(out["number_check"], steps.NumberCheckStep)
    for fake in (steps.FakeShape, steps.FakeCardVisuals, steps.FakeNarrate, steps.FakeNumberCheck):
        assert not any(isinstance(v, fake) for v in out.values())
