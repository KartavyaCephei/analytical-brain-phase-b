"""Code turns the planner's named sides into the internal plan (spec PLN-1, PLN-5). The LLM names its query plans
and compares them by name; side indices, baseline index, shared dimensions and purposes are made here. The names are
checked by B7 (contract codes). A plan that already has a combine and purposes (built by code, or recorded) is kept
as it is."""
from __future__ import annotations

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import (ClarifyOption, CombineRequest, CrossFactCombine, PlannedSubQuestion, PlanOutput,
                                    Purpose)
from phase_b.flow import b7_validate
from phase_b.index import policy

Q_BASELINE = "Which one is the baseline to compare against?"
BASELINE_OPS = frozenset({"diff", "pct_diff", "ratio"})          # the result depends on which side is the baseline


def needs_baseline(req: CombineRequest) -> bool:
    """With 3 or more sides the engine puts an op on the baseline and one other side only (crossview._ab), so there
    abs_diff also depends on which side is the baseline."""
    ops = BASELINE_OPS | ({"abs_diff"} if len(req.sides) > 2 else set())
    return req.baseline is None and bool(set(req.ops) & ops)


def build_combine(req: CombineRequest, names: list[str], irs: list[IRv1],
                  info: policy.ModelInfo) -> CrossFactCombine:
    """The combine of checked names. The order of `req.sides` has no meaning: the indices are in plan order. An
    operation that needs a baseline is never given one by code."""
    if needs_baseline(req):
        raise ValueError("this comparison needs a baseline")
    sides = sorted(names.index(s) for s in req.sides)
    # the internal form always has a baseline index; no op that reaches here without one depends on it
    # (exception, engine limit: sum over 3 or more sides adds two of them only)
    baseline = names.index(req.baseline) if req.baseline is not None else sides[-1]
    return CrossFactCombine(side_indices=sides, baseline_side_index=baseline, ops=list(req.ops),
                            missing_key_policy=req.missing_key_policy,
                            shared_dimensions=b7_validate.shared_keys(info, [irs[i] for i in sides]))


def purposes_for(irs: list[IRv1], req: CombineRequest | None, names: list[str] = ()) -> list[Purpose]:
    """One purpose per plan, from its shape. An ungrouped plan outside the compared sides is their total."""
    sides = set(req.sides) if req is not None else set()
    out: list[Purpose] = []
    for i, ir in enumerate(irs):
        if i < len(names) and names[i] in sides:
            out.append("cross_view_side")
        elif ir.compare is not None:
            out.append("comparison")
        elif ir.share is not None:
            out.append("share")
        elif ir.time_grain:
            out.append("trend")
        elif ir.dimensions:
            out.append("breakdown")
        else:
            out.append("grand_total" if req is not None else "headline_kpi")
    return out


def _built(sq: PlannedSubQuestion, info: policy.ModelInfo) -> PlannedSubQuestion:
    update: dict = {}
    req = sq.combine_request
    if sq.query_plans and not sq.purposes:
        update["purposes"] = (["rca_step"] * len(sq.query_plans) if sq.route == "why"
                              else purposes_for(sq.query_plans, req, sq.plan_names))
    if (sq.route == "data" and sq.combine is None and req is not None and b7_validate.name_problem(sq) is None
            and not needs_baseline(req)):
        update["combine"] = build_combine(req, sq.plan_names, sq.query_plans, info)
    return sq.model_copy(update=update) if update else sq


def build(plan: PlanOutput, info: policy.ModelInfo) -> PlanOutput:
    """A request that cannot be built (wrong names, no baseline) stays as it is: B7 or the question back handles it."""
    return plan.model_copy(update={"sub_questions": [_built(sq, info) for sq in plan.sub_questions]})


def pending_baseline(sq: PlannedSubQuestion) -> bool:
    return (sq.route == "data" and sq.combine is None and sq.combine_request is not None
            and needs_baseline(sq.combine_request) and b7_validate.name_problem(sq) is None)


def ask_baseline(sq: PlannedSubQuestion) -> PlannedSubQuestion:
    """The clarify card of a comparison without a baseline: one option per side, labelled with its plan name. Its
    patch is the side's whole plan, so B7 checks every side before the question is shown."""
    options = [ClarifyOption(label=name, ir_patch=ir.model_dump(mode="json"))
               for name, ir in zip(sq.plan_names, sq.query_plans) if name in sq.combine_request.sides]
    return PlannedSubQuestion(sub_question_id=sq.sub_question_id, question_span=sq.question_span, route="clarify",
                              query_plans=[], clarify_question=Q_BASELINE, clarify_options=options)


def with_baseline(sq: PlannedSubQuestion, name: str, info: policy.ModelInfo) -> PlannedSubQuestion:
    """The paused comparison with the side the user picked as its baseline."""
    req = sq.combine_request.model_copy(update={"baseline": name})
    return _built(sq.model_copy(update={"combine_request": req}), info)
