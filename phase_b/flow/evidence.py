"""Step 12 (spec block EF 5.2): the evidence of a turn. Stub of the seam: nothing is recorded.

One instance serves every turn at the same time: keep state by turn_id and drop it in `build`. flow/turn.py calls
`step` for each step that happened. `facts` always has `ctx` (the LoadedContext of the turn), and by kind:

    search     pack (the B3 context pack)
    interpret  status, plan (PlanOutput or None)
    scope      planned (PlannedSubQuestion), irs (final), resolved (list[ResolvedIR]), plan_notes
    calculate  runs (list[QueryRun])
    chart      card (AnswerCard with its visuals)
    write      narration (Narration)
    check      passed (bool)
    summary    (nothing more)

card: the sub_question_id, or None for a step of the turn. These objects stay in memory; store no rows and no
parameters (EVI-10)."""
from __future__ import annotations


class TurnEvidence:
    def step(self, turn_id: str, card: str | None, kind: str, ms: int, facts: dict) -> None:
        return None

    def build(self, turn_id: str, response, calls) -> dict:
        return {}
