"""B4 ambiguity check (pure: no DB, no LLM). When the question's measure term matches measures in
2 or more views, or 2 or more measures of different units, and no word picks one, the planner
must ask (route clarify) instead of silently choosing.

Algorithm (tokens = lower-case \\w+ words; phrases of a measure = name, label, synonyms):
 a. core terms = the longest phrases (by token count) of any allowed measure found in the question
    as contiguous tokens;
 b. candidates = allowed measures with a phrase that contains a core term as contiguous tokens;
 c. discriminating tokens D = question tokens in the vocabulary (phrase tokens + view-name tokens)
    of some, not all, candidates; keep the candidates with the largest |D & vocab|;
 d. exact holders = kept candidates with a phrase equal to a core term;
 e. ambiguous when no single view holds all kept candidates; else, with one common view,
    ambiguous when there is no exact holder and the kept candidates have 2 or more units.
Limits: it is lexical only (no stemming, no meaning); it only acts on a plan with one sub-question,
one data query plan and one measure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import ClarifyOption, PlanOutput
from phase_b.index import policy

CLARIFY_QUESTION = "Which measure do you mean?"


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
    ph = {m: phrases(info, m) for m in measures}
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
    units = {unit_of(info, m) for m in kept}
    if not exact and len(units) >= 2:
        return Ambiguity(True, kept, views, "measures with different units", core=sorted(core))
    return Ambiguity(False, kept, views, "one view and one kind", exact[0] if exact else kept[0])


def _human(text: str) -> str:
    return " ".join(text.replace("_", " ").split())


def _label(info, mid: str, view: str) -> str:
    ent = info.field(mid) or {}
    ctx = ent.get("ai_context")
    syn = [str(s) for s in ctx.get("synonyms", []) if str(s).strip()] if isinstance(ctx, dict) else []
    base = syn[0] if syn else (ent.get("label") or _human(mid.split(".", 1)[1]))
    return f"{base} ({_human(view)})"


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


def apply(plan: PlanOutput, question: str, ctx) -> PlanOutput:
    """Turn a one-measure data plan into a clarify card when the measure term is ambiguous."""
    if len(plan.sub_questions) != 1:
        return plan
    sq = plan.sub_questions[0]
    if sq.route != "data" or len(sq.query_plans) != 1 or len(sq.query_plans[0].measures) != 1:
        return plan
    ir = sq.query_plans[0]
    old = ir.measures[0]
    info = policy.get_model(ctx.manifest)
    res = detect(info, ctx.user, question)
    if not res.ambiguous or old not in res.candidates:
        return plan
    mviews = policy.member_views(info, ctx.user)
    # closest first, so the cap below cuts the farthest phrases: an exact phrase is the shortest phrase that
    # contains a core term; then longer containing phrases; model order breaks ties (sorted is stable)
    def closeness(m: str) -> int:
        return min((len(p) for p in phrases(info, m) if any(contains(p, c) for c in res.core)), default=1_000)

    options = []
    for cand in sorted(res.candidates, key=closeness):
        doc = _option_ir(info, mviews, ir, old, cand)
        if doc is not None:
            options.append(ClarifyOption(label=_label(info, cand, doc["view"]), ir_patch=doc))
    options = options[:LIMITS.max_planned_queries_per_card]
    if len(options) < 2:
        return plan
    new_sq = sq.model_copy(update=dict(
        route="clarify", query_plans=[], purposes=[], combine=None,
        clarify_question=CLARIFY_QUESTION, clarify_options=options))
    return PlanOutput.model_validate(plan.model_copy(update=dict(
        sub_questions=[new_sq])).model_dump())
