"""Follow-up questions (spec 7.5, v1.1): code applies the planner's typed edits to the plan of an earlier card.

- `base_of`: what S4 saves of a data card for this: the plan without the view's fixed default filters (they are added
  again by B6 on every run, so a user can never remove one) and with the exact dates that ran.
- `usable_turns`: the turns a follow-up and the planner may see: inside the session time limit, same model version and
  same policy hash. A turn saved by v1.0 has neither and is never used.
- `sub_question`: target card + edits -> one planned card. It goes through B6, B7 and the gateway like a new plan. It
  asks back when there are two or more cards, no usable card, or an edit that cannot be applied (all edits or none)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import ClassVar

from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import ClarifyOption, FollowUp, FollowUpEdit, PlannedSubQuestion
from phase_b.engine import capabilities
from phase_b.flow import b6_resolve
from phase_b.index import policy

Q_WHICH = "Which answer do you want to change?"
Q_FULL = "I cannot tell which earlier answer to change, or how. Please ask the full question."
_GOOD = ("ok", "empty", "partial")


class EditRefused(Exception):
    """An edit that cannot be applied. Nothing of the list is applied."""


@dataclass(frozen=True)
class Message:
    """The whole answer to a follow-up is this text: one card, no query."""
    route: ClassVar[str] = "acknowledge"
    text: str


# ---------------------------------------------------------------- what is saved, what may be used
def base_of(resolved, ctx) -> dict | None:
    """The saved base of a card with ONE plan (its final ResolvedIR), or None when it cannot be changed later."""
    ir: IRv1 = resolved.ir
    if ir.compare is not None:
        return None
    fixed = [df.filter for df in b6_resolve._view_ext(ctx, ir.view).default_filters if not df.overridable]
    time = ir.time
    if resolved.time.start is not None:
        time = TimeRange(kind="absolute", start=resolved.time.start, end=resolved.time.end,
                         calendar=time.calendar, time_dim=time.time_dim)
    elif resolved.time.source == "date_filter":
        time = None                                      # a changed filter may bring the default time range back
    if capabilities.DECLARATIONS["measure.date"] is None and time is not None and time.time_dim:
        info = policy.get_model(ctx.manifest)
        if time.time_dim in {info.metric_ext(m).date for m in ir.measures}:
            time = time.model_copy(update={"time_dim": None})    # a changed measure brings its own date
    return ir.model_copy(update={"filters": [f for f in ir.filters if f not in fixed], "time": time}
                         ).model_dump(mode="json")


def usable_turns(ctx, now: datetime) -> list[dict]:
    limit = now - timedelta(minutes=LIMITS.session_ttl_minutes)
    return [t for t in ctx.session_turns
            if t.get("model_version") == ctx.model_version and t.get("policy_hash") == ctx.user.policy_hash
            and t.get("saved_at") and datetime.fromisoformat(t["saved_at"]) >= limit]


def active_cards(turns: list[dict]) -> list[dict]:
    """The data cards that ran in the newest turn that has one. A failed follow-up never becomes the base."""
    for turn in reversed(turns):
        cards = [c for c in turn.get("cards", []) if c.get("route") == "data" and c.get("status") in _GOOD]
        if cards:
            return cards
    return []


def base_members(turns: list[dict]) -> frozenset[str]:
    """The measures, dimensions, filter fields and date fields of the active cards."""
    out: set[str] = set()
    for c in active_cards(turns):
        for ir in [c["base"]] if c.get("base") else c.get("irs", []):
            compare = ir.get("compare") or {}
            filters = [*(ir.get("filters") or []), *(compare.get("filter_left") or []), *(compare.get("filter_right") or [])]
            times = [ir.get("time"), compare.get("period_a"), compare.get("period_b")]
            out |= {*ir.get("measures", []), *ir.get("dimensions", []), *(f["member"] for f in filters),
                    *(t["time_dim"] for t in times if t and t.get("time_dim"))}
    return frozenset(out)


def session_view(turns: list[dict]) -> str | None:
    """The business line of the active cards when there is exactly one."""
    views = {ir["view"] for c in active_cards(turns) for ir in c.get("irs", [])}
    return views.pop() if len(views) == 1 else None


# ---------------------------------------------------------------- the edits
def _before(start: date, unit: str, n: int) -> date:
    try:
        return b6_resolve._shift(start, unit, -n)
    except (ValueError, OverflowError):
        raise EditRefused("period") from None


def _apply_one(d: dict, e: FollowUpEdit) -> None:
    """One edit on the plan `d` (field -> value of an IRv1)."""
    ranked = d["rank"] is not None or d["share"] is not None or d["having"] or \
        (d["limit"] is not None and d["order_by"])
    if e.op == "set_grouping":
        if ranked and e.dimensions != d["dimensions"]:
            raise EditRefused("rank_or_share")           # "top 5" of another grouping is another question
        gone = set(d["dimensions"]) - set(e.dimensions)
        d["dimensions"] = list(e.dimensions)
        d["order_by"] = [(m, x) for m, x in d["order_by"] if m not in gone]
    elif e.op == "set_measure":
        if d["rank"] is not None or d["share"] is not None or d["having"] or len(d["measures"]) != 1:
            raise EditRefused("measure")
        d["order_by"] = [(e.measure if m == d["measures"][0] else m, x) for m, x in d["order_by"]]
        d["measures"] = [e.measure]
        d["benchmark"] = None                            # it belongs to the measure (SHR-7)
    elif e.op == "set_period":
        d["time"] = e.time
    elif e.op == "period_before":
        t = d["time"]
        if t is None or t.kind != "absolute":
            raise EditRefused("no_period")
        d["time"] = t.model_copy(update={"start": _before(t.start, e.unit, e.n), "end": t.start})
    elif e.op == "set_time_grain":
        if d["having"] and e.grain != d["time_grain"]:
            raise EditRefused("group_filter")            # the filter would read other groups
        if d["rank"] is not None and e.grain != d["time_grain"]:
            raise EditRefused("rank_or_share")           # it would rank other groups
        d["time_grain"] = e.grain
    elif e.op in ("add_filter", "replace_filter"):
        if e.op == "replace_filter":
            d["filters"] = [f for f in d["filters"] if f.member != e.filter.member]
        if e.filter not in d["filters"]:
            d["filters"] = [*d["filters"], e.filter]
    elif e.op == "remove_filter":
        kept = [f for f in d["filters"] if f.member != e.member]
        if len(kept) == len(d["filters"]):
            raise EditRefused("no_such_filter")
        d["filters"] = kept
    elif e.op == "level_down":
        raise EditRefused("level")                       # level_down is not built yet
    elif e.op == "set_order":
        d["order_by"], d["limit"] = list(e.order_by), e.limit
    elif e.op == "set_rule":
        d["rules"] = [e.rule]                            # one rule for each query plan (RUL-9)
    elif e.op == "remove_rule":
        if not d["rules"]:
            raise EditRefused("no_such_rule")
        d["rules"] = []
    elif e.op == "set_benchmark":                        # SHR-7 (step 9): the benchmark stays in the saved plan
        d["benchmark"] = e.benchmark
    else:
        raise EditRefused("invalid_plan")


def apply_edits(base: IRv1, edits: list[FollowUpEdit]) -> IRv1:
    """A changed copy of `base`, or EditRefused. `base` itself is never changed."""
    d = {name: getattr(base, name) for name in IRv1.model_fields}
    for e in edits:
        _apply_one(d, e)
    try:
        return IRv1.model_validate(IRv1.model_construct(**d).model_dump(mode="json"))
    except ValidationError:
        raise EditRefused("invalid_plan") from None


def removed_rules(follow_up: FollowUp, turns: list[dict]) -> frozenset[str]:
    """The rules of the earlier answers that this follow-up takes away (SHR-7): its text may name them ("without the active
    customers"), and the new plan does not use them."""
    if not any(e.op == "remove_rule" for e in follow_up.edits):
        return frozenset()
    cards = [c for c in active_cards(turns) if follow_up.card in (None, c["sub_question_id"])]
    return frozenset(r["name"] for c in cards for r in (c.get("base") or {}).get("rules") or [])


# ---------------------------------------------------------------- the planned card
def _data(question: str, ir: IRv1) -> PlannedSubQuestion:
    purpose = "trend" if ir.time_grain else "breakdown" if ir.dimensions else "headline_kpi"
    return PlannedSubQuestion(sub_question_id="sq_1", question_span=question, route="data", query_plans=[ir],
                              purposes=[purpose])


def sub_question(question: str, follow_up: FollowUp, turns: list[dict],
                 ctx=None) -> PlannedSubQuestion | Message | None:
    """The changed card, a question back with one option per card, a Message, or None: the user must ask the full
    question. `ctx`: the model and the user, for the edits that need them."""
    cards = active_cards(turns)
    unknown = False
    if follow_up.card is not None:                       # the question names one card
        named = [c for c in cards if c["sub_question_id"] == follow_up.card]
        unknown = not named                              # never another card in its place: the user picks one
        cards = named or cards
    changed: list[tuple[str, IRv1]] = []
    for c in cards:
        if c.get("base") is None:
            continue                                     # several queries, or a compare: not changed yet
        try:
            changed.append((c["label"] or c["sub_question_id"],
                            apply_edits(IRv1.model_validate(c["base"]), follow_up.edits)))
        except EditRefused:
            continue
    if not changed:
        return None
    if len(cards) == 1 and not unknown:
        return _data(question, changed[0][1])
    seen: dict[str, int] = {}
    options = []
    for label, ir in changed:
        seen[label] = seen.get(label, 0) + 1
        name = label if seen[label] == 1 else f"{label} ({seen[label]})"
        options.append(ClarifyOption(label=name, ir_patch=ir.model_dump(mode="json")))
    return PlannedSubQuestion(sub_question_id="sq_1", question_span=question, route="clarify", query_plans=[],
                              clarify_question=Q_WHICH, clarify_options=options)
