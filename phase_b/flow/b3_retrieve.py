"""B3: retrieval (spec 5.2). Policy first, three searches, RRF (orders only), S2 scan,
S3 examples, one hop, small-catalog rule, cosine gate.

Tenant scope: the index functions open or join the tenant scope themselves (index.scope);
row-level security isolates tenants, and the allowed member set is in every SQL WHERE."""
from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from phase_b import config
from phase_b.config import LIMITS
from phase_b.contracts.pack import ContextPack, Normalized, PackMember
from phase_b.contracts.user import UserContext
from phase_b.index import cards, policy, s2, s3

VENDOR = "CEPHEI"
SEARCH_K = 20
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

    qvec = embed_fn([norm.text])[0]
    vec = cards.vector_search(conn, tenant_id, version, qvec, allowed, SEARCH_K)
    fts = cards.fts_search(conn, tenant_id, version, norm.text, allowed, SEARCH_K)
    exact = cards.exact_search(conn, tenant_id, version, norm.text, allowed)
    top_cosine = max((c for _, c in vec), default=None)

    ranked = {"vector": [m for m, _ in vec], "fts": [m for m, _ in fts], "exact": list(exact)}
    scores = rrf(list(ranked.values()), LIMITS.rrf_k)
    signals: dict = {"top_cosine": top_cosine, "members": {}}
    for name, items in ranked.items():
        for rank, m in enumerate(items, start=1):
            signals["members"].setdefault(m, {})[name] = rank

    allowed_views = policy.allowed_views(model, user)
    n_members = sum(1 for m in allowed if not m.startswith("view:"))   # views are not counted
    small = n_members <= LIMITS.small_catalog_max_members
    search = config.CATALOG_MODE == "always_search"
    weak = not fts and not exact and (top_cosine is None or top_cosine < LIMITS.not_covered_min_cosine)
    # A weak search never takes members of a small catalog away. There a full-text hit counts only on a content word.
    weak_small = weak or (search and small and not exact
                          and (top_cosine is None or top_cosine < LIMITS.not_covered_min_cosine)
                          and not cards.content_hit(conn, tenant_id, version, norm.text, allowed))
    whole = small and (not search or weak_small)
    if search and whole:
        signals["fallback"] = WEAK_SEARCH_WHOLE
    if not whole and not session_ir_active and weak:
        return _refuse("no_matching_member", top_cosine=top_cosine, signals=signals)

    kinds: dict[str, tuple[str, str | None]] = {m: ("view", m[5:]) for m in allowed
                                                 if m.startswith("view:")}
    mviews = policy.member_views(model, user)       # views in which the user may see a member
    for v in _views(model):
        for m, kind in _kinds(v).items():
            if v["name"] in mviews.get(m, []):
                kinds.setdefault(m, (kind, v["name"]))

    order = sorted(scores, key=lambda m: (-scores[m], m))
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
    for m in sorted((keep & allowed) - set(order)):
        order.append(m)
        sources[m] = ["session"]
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
    members = [PackMember(member_id=m, kind=kinds.get(m, ("member", None))[0],
                          view=kinds.get(m, ("member", None))[1],
                          score=scores.get(m, 0.0), sources=sources[m]) for m in order]
    members += [PackMember(member_id=m, kind=k, view=v, score=0.0,
                           sources=["dimension" if k == "measure" else "hop"])
                for m, (k, v) in sorted(added.items(), key=lambda x: (x[1][0] == "measure", x[0]))]

    examples = s3.search(conn, tenant_id, version, qvec, model, user, LIMITS.max_approved_examples)
    return ContextPack(members=members, values=values, examples=examples, views=views,
                       whole_catalog=whole, top_cosine=top_cosine, signals=signals)
