"""The planner sees the newest turns only, and always the turn that a follow-up builds on. Pure."""
import json

from phase_b.config import LIMITS
from phase_b.flow.b4_extras import turns_for_llm
from phase_b.flow.followup import active_cards


def turn(n: int, status: str = "ok") -> dict:
    return {"turn_id": f"t{n}", "cards": [{"route": "data", "status": status, "irs": [{"view": "v"}], "runs": []}]}


def test_the_prompt_does_not_grow_with_the_session():
    n = LIMITS.max_turns_for_llm
    few, many = (turns_for_llm([turn(i) for i in range(100, 100 + k)]) for k in (n, n * 10))
    assert len(json.dumps(few)) == len(json.dumps(many))
    assert [t["turn_id"] for t in many] == [f"t{100 + i}" for i in range(n * 9, n * 10)]


def test_the_base_of_a_follow_up_is_kept_however_old():
    turns = [turn(1), turn(2), *(turn(i, "error") for i in range(3, 20))]
    shown = turns_for_llm(turns)
    assert active_cards(turns) == turns[1]["cards"]
    assert [t["turn_id"] for t in shown] == ["t2", *(f"t{i}" for i in range(20 - LIMITS.max_turns_for_llm, 20))]
    assert turns_for_llm([]) == []
