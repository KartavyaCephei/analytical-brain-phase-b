"""B3: policy-filtered hybrid retrieval, ranked area expansion and short-question breadth.
RRF, S2 scan, plain-vector S3 examples, one hop, small-catalog rule and plain-cosine gate.

Tenant scope: the index functions open or join the tenant scope themselves (index.scope);
row-level security isolates tenants, and the allowed member set is in every SQL WHERE."""
from __future__ import annotations

from dataclasses import asdict
from collections import Counter
from typing import Callable

from phase_b import config
from phase_b.config import LIMITS
from phase_b.contracts.pack import ContextPack, Normalized, PackMember
from phase_b.contracts.user import UserContext
from phase_b.index import cards, policy, s2, s3
from phase_b.index.embed import question_text

VENDOR = "CEPHEI"
WEAK_SEARCH_WHOLE = "search_weak_whole_catalog"      # trace code (signals["fallback"])


def _first_members(order: list[str], exact: set[str], limit: int) -> list[str]:
    """The first `limit` members of `order` (views are not counted), plus every exact match."""
    out, n = [], 0
    for m in order:
        is_member = not m.startswith("view:")
        if n < limit or m in exact:
            out.append(m)
            n += is_member
    return out


def rrf(lists: list[list[str]], k: int = LIMITS.rrf_k) -> dict[str, float]:
    """Reciprocal rank fusion: score = sum 1/(k + rank), rank from 1. Orders only."""
    scores: dict[str, float] = {}
    for items in lists:
        for rank, item in enumerate(items, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


def _views(model: dict) -> list[dict]:
    for e in model.get("nonportable_extensions", []):
        if e.get("vendor_name") == VENDOR:
            return e["data"].get("views", [])
    return []


def _kinds(view: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, kind in (("measures", "measure"), ("dimensions", "dimension"),
                      ("time_dimensions", "time_dimension")):
        for m in view.get(key, []):
            out[m] = kind
    return out


def _hop(model: dict, chosen: set[str], allowed: set[str], views_ok: set[str] | None = None,
         ) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Return ({member_id: (kind, view)}, views) added by one hop from `chosen`. Only views in
    `views_ok` (when given) are used or named."""
    views_hit, added = [], {}
    rels = model.get("relationships", [])
    for v in _views(model):
        if views_ok is not None and v["name"] not in views_ok:
            continue
        kinds = _kinds(v)
        if not chosen & set(kinds):
            continue
        views_hit.append(v["name"])
        ext = v.get("ext", {})
        cand: dict[str, str] = {}
        if ext.get("default_time_dim"):
            cand[ext["default_time_dim"]] = "time_dimension"
        for df in ext.get("default_filters", []):
            mem = df.get("filter", {}).get("member")
            if mem:
                cand[mem] = kinds.get(mem, "dimension")
        in_view = set(v.get("datasets", []))
        for r in rels:
            if r["from"] in in_view and r["to"] in in_view:
                for ds, cols in ((r["from"], r["from_columns"]), (r["to"], r["to_columns"])):
                    for c in cols:
                        cand.setdefault(f"{ds}.{c}", kinds.get(f"{ds}.{c}", "key"))
        for mem, kind in cand.items():
            if mem in allowed and mem not in chosen and mem not in added:
                added[mem] = (kind, v["name"])
    return added, views_hit


def _refuse(reason: str, **kw) -> ContextPack:
    return ContextPack(not_covered=True, reason=reason, **kw)


def retrieve(conn, tenant_id: str, version: int, model: dict, user: UserContext,
             norm: Normalized, embed_fn, *, session_ir_active: bool = False,
             choose: Callable[[list[str], set[str]], list[str]] | None = None,
             keep: frozenset[str] = frozenset()) -> ContextPack:
    """`choose(hits, exact)` is used in catalog_mode "always_search" only: it re-orders the hits of the joined search
    before the first LIMITS.search_chosen_max_members are taken. `keep`: members of the plan that a follow-up builds on;
    the question ("and by city?") does not name them."""
    if not norm.script_ok:
        return _refuse("language_not_supported")
    allowed = policy.allowed_members(model, user)
    if not allowed:
        return _refuse("no_allowed_members")

    results = joined_search(conn, tenant_id, version, norm.text, allowed, embed_fn)
    qvec = results["plain_vector"]
    vec, fts, exact = results["vector"], results["fts"], results["exact"]
    top_cosine = results["plain_top"]
    ranked, scores = results["ranked"], results["scores"]
    signals: dict = {"top_cosine": top_cosine, "prefixed_top_cosine": results["prefixed_top"],
                     "members": {}}
    for name, items in ranked.items():
        for rank, m in enumerate(items, start=1):
            signals["members"].setdefault(m, {})[name] = rank

    allowed_views = policy.allowed_views(model, user)
    n_members = sum(not m.startswith("view:") for m in allowed)
    small = n_members <= LIMITS.small_catalog_max_members
    search = config.CATALOG_MODE == "always_search"
    fuzzy_evidence = max((score for _, score in results["fuzzy"]), default=0) >= LIMITS.search_fuzzy_evidence_words
    info, low = policy.get_model(model), norm.text.casefold()
    term_word = any(cards.holds_term(low, w) for t in info.visible_terms(user)     # SRP-35
                    for w in (t.term, *t.other_words))
    weak = not fts and not exact and not fuzzy_evidence and (
        top_cosine is None or top_cosine < LIMITS.not_covered_min_cosine)
    weak_small = weak or (search and small and not exact and not fuzzy_evidence
                          and (top_cosine is None or top_cosine < LIMITS.not_covered_min_cosine)
                          and not cards.content_hit(conn, tenant_id, version, norm.text, allowed))
    whole = small and (not search or weak_small)
    if search and whole:
        signals["fallback"] = WEAK_SEARCH_WHOLE
    if not whole and not session_ir_active and weak and not term_word:
        return _refuse("no_matching_member", top_cosine=top_cosine, signals=signals)

    kinds: dict[str, tuple[str, str | None]] = {m: ("view", m[5:]) for m in allowed
                                                 if m.startswith("view:")}
    mviews = policy.member_views(model, user)       # views in which the user may see a member
    for v in _views(model):
        for m, kind in _kinds(v).items():
            if v["name"] in mviews.get(m, []):
                kinds.setdefault(m, (kind, v["name"]))

    order = sorted(scores, key=lambda m: (-scores[m], m))
    selected_areas = best_areas(info=policy.get_model(model), user=user, order=order)
    selected_areas += [v for v in sorted(allowed_views)     # SRP-12: the question names the area
                       if v not in selected_areas
                       and any(cards.holds_term(low, n) for n in cards.area_names(info, v))]
    signals["selected_areas"] = selected_areas
    area_members = {m for v in selected_areas for m in policy.get_model(model).view_members(v)
                    if v in mviews.get(m, [])}
    breadth = breadth_members(model, user, norm.text, selected_areas, results["name_scores"], results["fuzzy_scores"])
    if search:
        if choose is not None:
            order = choose(order, set(exact))
        if not whole:
            order = _first_members(order, set(exact), LIMITS.search_chosen_max_members)
    sources = {m: list(signals["members"][m]) for m in order}
    if whole:
        rest = sorted(allowed - set(order))
        for m in rest:
            sources[m] = []
        order += rest
        for m in order:
            sources[m] = sources[m] + ["whole_catalog"]
    # Exact names precede other hits, even without the optional reranker.
    order = [m for m in order if m in exact] + [m for m in order if m not in exact]
    for m in sorted((keep & allowed) - set(order)):
        order.append(m)
        sources[m] = ["session"]
    for m in sorted((area_members | breadth) - set(order)):
        order.append(m)
        sources[m] = ["area" if m in area_members else "breadth"]
    chosen = set(order)

    values = [asdict(h) for h in
              s2.scan(conn, tenant_id, version, norm.text, norm.code_tokens, model, user)]
    added, views = _hop(model, chosen, allowed, allowed_views)
    # ASK-6: a found dimension (a search hit or a value hit) brings the measures of all its views
    found = [m for m in order if kinds.get(m, ("",))[0] in ("dimension", "time_dimension")]
    found += [v["dimension_id"] for v in values]
    of_view = {v["name"]: v.get("measures", []) for v in _views(model)}
    for view in dict.fromkeys(v for d in found for v in mviews.get(d, [])):
        for m in of_view[view]:
            if view in mviews.get(m, []) and m not in chosen and m not in added:
                added[m] = ("measure", view)
                if view not in views:
                    views.append(view)
    hits = [m for m in order if m in scores]
    # SRP-51: a found measure brings its declared date; LEV-32: a found level brings the others of its list
    related = [(date, "time_dimension", m) for m in hits
               if kinds.get(m, ("",))[0] == "measure" and (date := getattr(info.metric_ext(m), "date", None))]
    related += [(other, "dimension", m) for _, levels in info.visible_levels(user) for m in hits if m in levels
                for other in levels]
    for member, kind, by in related:
        view = next((v for v in mviews.get(by, []) if v in mviews.get(member, [])), None)
        if view is not None and member not in chosen and member not in added:
            added[member] = (kind, view)
            if view not in views:
                views.append(view)
    members = [PackMember(member_id=m, kind=kinds.get(m, ("member", None))[0],
                          view=kinds.get(m, ("member", None))[1],
                          score=scores.get(m, 0.0), sources=sources[m]) for m in order]
    members += [PackMember(member_id=m, kind=k, view=v, score=0.0,
                           sources=["dimension" if k == "measure" else "hop"])
                for m, (k, v) in sorted(added.items(), key=lambda x: (x[1][0] == "measure", x[0]))]

    examples = s3.search(conn, tenant_id, version, qvec, model, user, LIMITS.max_approved_examples)
    return ContextPack(members=members, values=values, examples=examples, views=views,
                       whole_catalog=whole, top_cosine=top_cosine, signals=signals)


def joined_search(conn, tenant_id, version, text, allowed, embed_fn, *, include_fts=True):
    """One policy-scoped search shared by B3 and the planner's catalog tool."""
    prefixed, plain = embed_fn([question_text(text), text])
    k = LIMITS.search_list_size
    vector = cards.vector_search(conn, tenant_id, version, prefixed, allowed, k)
    plain_hits = cards.vector_search(conn, tenant_id, version, plain, allowed, k)
    # Breadth needs scores outside the first 60; only the first 60 enter RRF.
    names = cards.short_name_search(conn, tenant_id, version, prefixed, allowed, max(k, len(allowed)))
    fuzzy = cards.fuzzy_search(conn, tenant_id, version, text, allowed, max(k, len(allowed)))
    fts = cards.fts_search(conn, tenant_id, version, text, allowed, k) if include_fts else []
    exact = cards.exact_search(conn, tenant_id, version, text, allowed)
    ranked = {"vector": [m for m, _ in vector], "names": [m for m, _ in names[:k]],
              "fuzzy": [m for m, _ in fuzzy[:k]], "fts": [m for m, _ in fts], "exact": list(exact)}
    return {"vector": vector, "fts": fts, "exact": exact, "fuzzy": fuzzy,
            "plain_vector": plain, "plain_top": max((s for _, s in plain_hits), default=None),
            "prefixed_top": max((s for _, s in vector), default=None),
            "ranked": ranked, "scores": rrf(list(ranked.values()), LIMITS.rrf_k),
            "name_scores": dict(names), "fuzzy_scores": dict(fuzzy)}


def best_areas(info, user, order):
    """Reviewed best_areas rule, before reranking; multiple view membership is preserved."""
    visible = policy.member_views(info, user)
    count = Counter(v for m in order[:LIMITS.search_chosen_max_members] for v in visible.get(m, []))
    chosen = []
    for mid in order:
        areas = visible.get(mid, [])
        if not areas or any(v in chosen for v in areas):
            continue
        chosen.append(max(areas, key=lambda v: (count[v], v)))
        if len(chosen) == LIMITS.search_area_count:
            break
    return chosen


def breadth_members(model, user, text, selected, name_scores, fuzzy_scores):
    if len(cards.content_words(text)) > LIMITS.search_short_words:
        return set()
    info = policy.get_model(model)
    visible = policy.member_views(info, user)
    def score(mid):
        return name_scores.get(mid, -1.0) + LIMITS.search_fuzzy_bonus * fuzzy_scores.get(mid, 0)
    by_area = {}
    for view in sorted(policy.allowed_views(info, user) - set(selected)):
        members = [m for m in info.views[view].measures if view in visible.get(m, [])]
        by_area[view] = sorted(members, key=lambda m: (-score(m), m))[:LIMITS.search_breadth_measures]
    areas = sorted((v for v in by_area if by_area[v]), key=lambda v: (-score(by_area[v][0]), v))
    return {m for v in areas[:LIMITS.search_breadth_areas] for m in by_area[v]}


def area_directory(model, user):
    info = policy.get_model(model)
    visible = policy.member_views(info, user)
    result = []
    for name in sorted(policy.allowed_views(info, user)):
        view = info.views[name]
        members = sorted(m for m in info.view_members(name) if name in visible.get(m, []))
        row = {"name": name, "examples": members[:3]}
        for key in ("label", "description"):
            value = getattr(view.ext, key, None)
            if value:
                row[key] = value
        seen = {info.dataset_of(m) for m in members}     # a table with no visible member gives no line
        use = [getattr(info._m.ds_ext[ds], "when_to_use", None) for ds in view.datasets if ds in seen]
        if any(use):
            row["when_to_use"] = [u for u in use if u]
        result.append(row)
    return result
