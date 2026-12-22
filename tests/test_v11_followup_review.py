"""Regression probes for follow-up review."""

import pytest

from phase_b.contracts.plan import FollowUp, FollowUpEdit
from phase_b.flow import followup
from tests.test_step4c_turn_e2e import sq

pytest_plugins = ("tests.test_step4c_turn_e2e",)


def test_named_card_that_does_not_exist_is_never_replaced_by_another_card(hx):
    base = hx.ir()
    card = {"sub_question_id": "sq_1", "label": "Sales", "route": "data",
            "status": "ok", "base": base.model_dump(mode="json"),
            "irs": [base.model_dump(mode="json")]}
    edit = FollowUpEdit(op="set_grouping", dimensions=[hx.text_dim()])
    result = followup.sub_question("Show that by zone", FollowUp(card="sq_missing", edits=[edit]),
                                   [{"cards": [card]}])
    assert result is None or result.route == "clarify"


def test_session_save_failure_does_not_discard_completed_answer(hx):
    class BrokenSession:
        def save_turn(self, ctx, **kwargs):
            raise RuntimeError("session store unavailable")

    hx.session = BrokenSession()
    answer = hx.run(sq(1, plans=[hx.ir()]))
    assert [card.status for card in answer.answers] == ["ok"]
    assert "could not be saved" in answer.answers[0].narrative_notice
