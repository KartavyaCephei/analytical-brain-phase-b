"""B4 ambiguity check (pure: no DB, no LLM). When the question's measure term matches measures in
2 or more views, or 2 or more measures of different units, and no word picks one, the measure is
taken from the business line of the conversation or from the approved default, or the user is asked
(route clarify); it is never chosen silently by the planner (ASK-1 to ASK-5, `choose`).

Algorithm (tokens = lower-case \\w+ words; phrases of a measure = name, label, synonyms):
 a. core terms = the longest phrases (by token count) of any allowed measure found in the question
    as contiguous tokens;
 b. candidates = allowed measures with a phrase that contains a core term as contiguous tokens;
 c. discriminating tokens D = question tokens in the vocabulary (phrase tokens + view-name tokens)
    of some, not all, candidates; keep the candidates with the largest |D & vocab|;
 d. exact holders = kept candidates with a phrase equal to a core term;
 e. ambiguous when no single view holds all kept candidates; else, with one common view,
    ambiguous unless exactly one kept candidate is an exact holder.
Limits: it is lexical only (no stemming, no meaning); it only acts on a plan with one sub-question,
one data query plan and one measure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import ClarifyOption, PlanOutput
from phase_b.flow.disclosures import NOTE
from phase_b.flow.naming import display_name, unique_names
from phase_b.index import policy

CLARIFY_QUESTION = "Which measure do you mean?"
_HAVING = frozenset(("with", "having", "have", "has", "had", "placed"))      # "customers with cancelled orders"
_ARTICLES = frozenset(("a", "an", "any", "some"))


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", (text or "").casefold())


def phrases(info, mid: str) -> list[tuple[str, ...]]:
    """Token tuples of the name, label and synonyms of a measure (no duplicates, no empties)."""
    ent = info.field(mid) or {}
    ctx = ent.get("ai_context")
    syn = [str(s) for s in ctx.get("synonyms", [])] if isinstance(ctx, dict) else []
    raw = [mid.split(".", 1)[1], ent.get("label") or ent.get("display_name") or "", *syn]
    out: list[tuple[str, ...]] = []
    for r in raw:
        t = tuple(tokens(r))
        if t and t not in out:
            out.append(t)
    return out


def _with_glossary(info, mid: str) -> list[tuple[str, ...]]:
    """`phrases` and the glossary words of the measure (SRP-31: the rule gate uses `phrases` only)."""
    words = (tuple(tokens(w)) for w in info.glossary_names(mid))
    return list(dict.fromkeys([*phrases(info, mid), *(t for t in words if t)]))


def contains(hay: tuple[str, ...] | list[str], needle: tuple[str, ...]) -> bool:
    n = len(needle)
    return n > 0 and any(tuple(hay[i:i + n]) == needle for i in range(len(hay) - n + 1))


def unit_of(info, mid: str) -> str:
    ext = info.metric_ext(mid)
    return (getattr(ext, "unit", None) or "") if ext is not None else ""


@dataclass
class Ambiguity:
    ambiguous: bool
    candidates: list[str] = field(default_factory=list)
    views: list[str] = field(default_factory=list)
    reason: str = ""
    chosen: str | None = None
    core: list[tuple[str, ...]] = field(default_factory=list)


def detect(info, user, question: str) -> Ambiguity:
    info = policy.get_model(info)
    mviews = policy.member_views(info, user)
    measures = [m for m in mviews if info.kinds.get(m) == "measure"]
    q = tokens(question)
    ph = {m: _with_glossary(info, m) for m in measures}
    found = [(len(p), p) for m in measures for p in ph[m] if contains(q, p)]
    if not found:
        return Ambiguity(False, reason="no measure term")
    top = max(n for n, _ in found)
    core = {p for n, p in found if n == top}
    cands = [m for m in measures if any(contains(p, c) for p in ph[m] for c in core)]
    if len(cands) < 2:
        return Ambiguity(False, cands, [v for m in cands for v in mviews[m]], "single match",
                         cands[0] if cands else None)
    vocab = {m: {t for p in ph[m] for t in p} | {t for v in mviews[m] for t in tokens(v)}
             for m in cands}
    qset = set(q)
    disc = {t for t in qset
            if 0 < sum(t in vocab[m] for m in cands) < len(cands)}
    score = {m: len(disc & vocab[m]) for m in cands}
    best = max(score.values())
    kept = [m for m in cands if score[m] == best]
    exact = [m for m in kept if any(p in core for p in ph[m])]
    views = sorted({v for m in kept for v in mviews[m]})
    if len(kept) < 2:
        return Ambiguity(False, kept, views, "one measure left", kept[0])
    common = set(mviews[kept[0]])
    for m in kept[1:]:
        common &= set(mviews[m])
    if not common:
        return Ambiguity(True, kept, views, "measures in several views", core=sorted(core))
    if len(exact) != 1:
        return Ambiguity(True, kept, views, "several measures in one view", core=sorted(core))
    return Ambiguity(False, kept, views, "one measure named exactly", exact[0])


def _without_filter_words(info, user, question: str, ir: IRv1) -> str:
    """The question without the measure words that stand inside a filter of the plan: "customers with cancelled orders",
    where the plan counts customers and filters "Cancelled". The order must be: the measure, one of `_HAVING`,
    a value of the filter, the other measure word. All else ("customers and cancelled orders") stays as it is."""
    q, own = tokens(question), _with_glossary(info, ir.measures[0])
    values = [t for f in ir.filters if f.op in ("eq", "in") for v in f.values if (t := tuple(tokens(str(v))))]
    others = sorted((p for m in policy.member_views(info, user) if info.kinds.get(m) == "measure" and m != ir.measures[0]
                     for p in _with_glossary(info, m)), key=len, reverse=True)
    for i in range(len(q) - 1, 0, -1):                  # from the end, so that the positions before stay right
        at = i - 1 if q[i - 1] in _ARTICLES else i
        if at < 1 or q[at - 1] not in _HAVING or not any(contains(q[:at - 1], p) for p in own):
            continue
        for end in (i + len(v) for v in values if tuple(q[i:i + len(v)]) == v):
            word = next((p for p in others if tuple(q[end:end + len(p)]) == p), None)
            if word is not None:
                del q[end:end + len(word)]
                break
    return " ".join(q)


def _label(info, mid: str, view: str) -> str:
    return f"{display_name(info, mid)} ({display_name(info, policy.view_member_id(view))})"


def _replace(obj, old: str, new: str):
    if isinstance(obj, dict):
        return {k: _replace(v, old, new) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_replace(v, old, new) for v in obj]
    return new if obj == old else obj


def _members_used(ir: dict) -> list[str]:
    out = [*ir.get("dimensions", []), *(f["member"] for f in ir.get("filters", []))]
    out += [o[0] for o in ir.get("order_by", []) if "." in str(o[0])]
    cmp_ = ir.get("compare") or {}
    out += [f["member"] for k in ("filter_left", "filter_right") for f in cmp_.get(k, [])]
    rank = ir.get("rank") or {}
    out += list(rank.get("partition_by", []))
    if (ir.get("share") or {}).get("by"):
        out.append(ir["share"]["by"])
    return out


def _option_ir(info, mviews, ir: IRv1, old: str, cand: str) -> dict | None:
    views = mviews[cand]
    view = ir.view if ir.view in views else views[0]
    doc = _replace(ir.model_dump(mode="json", exclude_none=True), old, cand)
    doc["view"] = view
    members = set(info.view_members(view))
    if any(m not in members for m in _members_used(doc)):
        return None
    for tr in [doc.get("time"), (doc.get("compare") or {}).get("period_a"),
               (doc.get("compare") or {}).get("period_b")]:
        if tr and tr.get("time_dim") and tr["time_dim"] not in members:
            tr["time_dim"] = info.views[view].ext.default_time_dim
            if tr["time_dim"] is None:
                return None
    try:
        IRv1.model_validate(doc)
    except ValueError:
        return None
    return doc


@dataclass
class Choice:
    kind: Literal["use", "ask"]
    member: str | None = None
    reason: str = ""
    view: str | None = None     # "use": the business line that decided it


def choose(info, user, matches: list[str], *, session_view: str | None, mode: str) -> Choice:
    """One of `matches`, the measures that the words of the question leave, or ask. Order: the business line of the
    conversation, then the approved default (`default_kpis`; those of the default view first). A match the user
    may not see does not count. `always_ask` asks whenever 2 or more are left."""
    seen = policy.member_views(info, user)
    matches = [m for m in matches if m in seen]
    if len(matches) == 1:
        return Choice("use", matches[0], "one_match")
    if mode == "always_ask":
        return Choice("ask", reason="always_ask")
    views = list(info.views)
    if session_view is not None:
        here = [m for m in matches if session_view in seen[m]]
        if len(here) == 1:
            return Choice("use", here[0], "conversation", session_view)
        if here:
            matches, views = here, [session_view]

    def defaults(names: list[str]) -> dict[str, str]:           # measure -> the first view that names it
        return {m: v for v in reversed(names) for m in info.views[v].ext.default_kpis
                if m in matches and v in seen[m]}

    first = info.tenant.default_view
    found = (defaults([first]) if first in views else {}) or defaults(views)
    if len(found) == 1:
        [(member, view)] = found.items()
        return Choice("use", member, "default", view)
    return Choice("ask", reason="several_defaults" if found else "no_default")


def apply(plan: PlanOutput, question: str, ctx, *, session_view: str | None = None,
          notes: dict[str, dict[str, str]] | None = None) -> PlanOutput:
    """When the measure term of a one-measure data plan is ambiguous: plan the measure that `choose` gives, or
    turn the plan into a clarify card. A used default is reported in `notes` (per sub-question id)."""
    if len(plan.sub_questions) != 1:
        return plan
    sq = plan.sub_questions[0]
    if sq.route != "data" or len(sq.query_plans) != 1 or len(sq.query_plans[0].measures) != 1:
        return plan
    ir = sq.query_plans[0]
    old = ir.measures[0]
    info = policy.get_model(ctx.manifest)
    res = detect(info, ctx.user, _without_filter_words(info, ctx.user, question, ir))
    if not res.ambiguous or old not in res.candidates:
        return plan
    mviews = policy.member_views(info, ctx.user)
    # closest first, so the cap below cuts the farthest phrases: an exact phrase is the shortest phrase that
    # contains a core term; then longer containing phrases; model order breaks ties (sorted is stable)
    def closeness(m: str) -> int:
        return min((len(p) for p in _with_glossary(info, m) if any(contains(p, c) for c in res.core)), default=1_000)

    ordered = sorted(res.candidates, key=closeness)
    docs = {cand: doc for cand in ordered if (doc := _option_ir(info, mviews, ir, old, cand)) is not None}
    if len(docs) < 2:
        return plan
    # only a measure that can carry the rest of the plan is chosen
    choice = choose(info, ctx.user, list(docs), session_view=session_view, mode=info.tenant.ambiguity_mode)
    if choice.kind == "use":
        if choice.view is not None:         # run it in the deciding line, when that view can carry the plan
            there = _option_ir(info, mviews, ir.model_copy(update={"view": choice.view}), old, choice.member)
            docs[choice.member] = there or docs[choice.member]
        if choice.reason == "default" and notes is not None:
            # the card names the choice and every other visible match
            names = dict(zip(ordered, unique_names(
                [(_label(info, m, docs[m]["view"] if m in docs else mviews[m][0]), None, m) for m in ordered])))
            others = ", ".join(names[m] for m in ordered if m != choice.member)
            notes[sq.sub_question_id] = {f"{NOTE}default_measure": f"{names[choice.member]}. Other choices: {others}"}
        new_sq = sq.model_copy(update=dict(query_plans=[IRv1.model_validate(docs[choice.member])]))
    else:
        cut = list(docs.items())[:LIMITS.max_planned_queries_per_card]
        # option labels must be unique: two measures of one view with one label also get their own names
        labels = unique_names([(_label(info, cand, doc["view"]), None, cand) for cand, doc in cut])
        options = [ClarifyOption(label=label, ir_patch=doc) for label, (_, doc) in zip(labels, cut)]
        new_sq = sq.model_copy(update=dict(
            route="clarify", query_plans=[], purposes=[], combine=None,
            clarify_question=CLARIFY_QUESTION, clarify_options=options))
    return PlanOutput.model_validate(plan.model_copy(update=dict(
        sub_questions=[new_sq])).model_dump())
