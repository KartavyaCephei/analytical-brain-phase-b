"""Inputs for B4 that are not part of B3's pack (plan 4f): the default KPI pack for broad questions ("How are we
doing?", spec 14.4) and the LLM view of earlier session turns (no SQL, no parameters: the LLM never sees them)."""
from __future__ import annotations

from phase_b.flow.b1_load import LoadedContext
from phase_b.index import policy


def default_kpi_pack(ctx: LoadedContext) -> dict | None:
    """{"view", "kpis"} of the tenant's default view when the user may use it; only KPIs the user may see.
    None when there is no default view, it is not allowed, or no KPI is left."""
    if not getattr(ctx, "manifest", None):
        return None
    info = policy.get_model(ctx.manifest)
    view = info.tenant.default_view
    if not view or view not in info.views or view not in ctx.allowed_views:
        return None
    seen_in = policy.member_views(ctx.manifest, ctx.user)           # views in which the user may see a member
    kpis = [m for m in info.views[view].ext.default_kpis if view in seen_in.get(m, [])]
    return {"view": view, "kpis": kpis} if kpis else None


def _with_base(card: dict) -> dict:
    """A card with a follow-up base shows that plan only: exact dates and the user's own filters."""
    base = card.get("base")
    out = {k: v for k, v in card.items() if k != "base"}
    return {**out, "irs": [base]} if base else out


def turns_for_llm(turns: list[dict]) -> list[dict]:
    """Earlier turns as B4 may see them: the IRs, statuses and labels; of each run only its id."""
    out = []
    for t in turns:
        if "cards" not in t:
            out.append(t)
            continue
        cards = [{**{k: v for k, v in c.items() if k != "runs"}, "run_ids": [r["run_id"] for r in c.get("runs", [])]}
                 for c in map(_with_base, t.get("cards", []))]
        out.append({**{k: v for k, v in t.items() if k not in ("cards", "model_version", "policy_hash")},
                    "cards": cards})
    return out
