"""Step 4f: a combine card's HowMade names every side (definitions, filters, dates), not only the first."""
from __future__ import annotations

from phase_b.contracts.ir import Filter, TimeRange
from phase_b.flow import b14_answer, disclosures as D, notes
from tests.fixtures.world4b_validate import W
from tests.fixtures.world4f import build, card, ir, make_ctx, run


def _sides(fx):
    w = W[fx.name]
    f1 = Filter(member=w.dim, op="eq", values=["side_one_value"])
    f2 = Filter(member=w.dim, op="eq", values=["side_two_value"])
    a = ir(fx, filters=[f1], time=TimeRange(kind="absolute", start="2026-01-01", end="2026-03-01"))
    b = ir(fx, measures=[w.measure_2], filters=[f2], time=TimeRange(kind="absolute", start="2026-04-01",
                                                                    end="2026-06-01"))
    return w, a, b


def test_side_irs_are_attached_to_the_cross_run_except_the_first(fx):
    _, a, b = _sides(fx)
    lab = notes.side_ir_labels([a, b], [0, 1])
    assert list(lab) == [f"{D.SIDE_IR}1"] and notes.side_irs(lab) == [b]
    assert notes.side_ir_labels([a], [0]) == {}


def test_how_made_of_a_combine_card_has_every_side(fx, pb_db):
    w, a, b = _sides(fx)
    ctx = make_ctx(fx, pb_db)
    r = run(fx, ir=a, labels=notes.side_ir_labels([a, b], [0, 1]))
    how = build(b14_answer.AnswerBuilder(), ctx, [card()], {"sq_1": [r]}).answers[0].how_made
    assert w.measure in how.definitions and w.measure_2 in how.definitions
    text = " ".join(how.filters_applied)
    assert "side_one_value" in text and "side_two_value" in text
    assert len(how.date_ranges) == 2
