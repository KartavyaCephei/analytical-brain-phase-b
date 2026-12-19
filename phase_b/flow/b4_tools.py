"""The 3 read-only B4 tools (spec 3.1 B4, SEC-10): get_metric, get_dimension_values,
search_catalog. Every tool is filtered by the policy of ctx.user (allowed views, column blocks,
row grants, deny rules) through the existing policy / S2 / cards code. Output is bounded by
LIMITS. Handlers return plain dicts; the LLM adapter quotes them as data (SEC-13).

Lookup limit: the per-sub-question limit (b4_plan.lookup_limit) is checked after the call, in
b4_plan.plan. During the call only the hard cap LIMITS.lookup_max (5) applies, through the
ToolBudget that the adapter takes before each tool call.

Database use (fail-open fix 5): the adapter runs each handler in a worker thread, and a handler
that outlives a timed-out call keeps running in the background. So a handler never uses a
connection of the caller: each call that reads the database opens its own connection with
`connect_fn`, runs all its statements in one tenant-scoped transaction with
`SET LOCAL statement_timeout` = LIMITS.per_query_timeout_seconds, and closes it. A late
thread therefore cannot touch the caller's connection, and each of its statements ends within
the timeout."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing

import psycopg

from phase_b.config import LIMITS
from phase_b.db import connect
from phase_b.flow.b1_load import LoadedContext
from phase_b.index import cards, policy, s2
from phase_b.llm.tools import ToolSpec

_KINDS_WITH_DEFINITION = ("measure", "dimension", "time_dimension")
_DIM_KINDS = ("dimension", "time_dimension")


def _text(args: dict, key: str) -> str | None:
    v = args.get(key) if isinstance(args, dict) else None
    return v if isinstance(v, str) and v.strip() else None


def _definition(info: policy.ModelInfo, member_id: str, user) -> dict:
    """The safe description of a member (owner decision D3): no expression, no table or column
    name, no literal. `dimensions` are the dimensions of the member's allowed views that the
    user may see (policy and column blocks applied)."""
    ent = info.field(member_id) or {}
    ext = info._m.metric_ext.get(member_id)
    mviews = policy.member_views(info, user)
    dims: list[str] = []
    for view in mviews.get(member_id, []):
        for m in info.view_members(view):
            if info.kinds.get(m) in _DIM_KINDS and view in mviews.get(m, []) and m not in dims:
                dims.append(m)
    return {"name": member_id,
            "description": ent.get("description") or None,
            "unit": getattr(ext, "unit", None),
            "additivity": getattr(ext, "additivity", None),
            "dimensions": dims}


# public name for other flow modules (the routes); `_definition` stays for existing callers
definition = _definition


def make_tools(connect_fn: Callable[[], psycopg.Connection], ctx: LoadedContext,
               live: s2.LiveLookup, embed_fn) -> list[ToolSpec]:
    """`connect_fn` returns a NEW phase_b_app connection; the tool closes it after the call.
    A shared connection is refused: a handler thread may outlive the LLM call."""
    if isinstance(connect_fn, psycopg.Connection) or not callable(connect_fn):
        raise TypeError("make_tools needs a connection factory, not a connection")
    user, tenant, version = ctx.user, ctx.tenant_id, ctx.model_version
    info = policy.get_model(ctx.manifest)

    def with_conn(fn):
        """Run fn(conn) on a new connection, in one tenant-scoped transaction with a
        statement timeout; the connection is closed afterwards (also on error)."""
        timeout_ms = int(LIMITS.per_query_timeout_seconds * 1000)
        with closing(connect_fn()) as conn, connect.tenant_scope(conn, tenant):
            conn.execute("SELECT set_config('statement_timeout', %s, true)", (f"{timeout_ms}ms",))
            return fn(conn)

    def get_metric(args: dict) -> dict:
        member_id = _text(args, "member_id")
        if member_id is None:
            return {"error": "invalid_args"}
        if (member_id not in policy.allowed_members(info, user)
                or info.kinds.get(member_id) not in _KINDS_WITH_DEFINITION):
            return {"error": "not_allowed"}
        return {"member": _definition(info, member_id, user)}

    def get_dimension_values(args: dict) -> dict:
        dim = _text(args, "dimension_id")
        term = args.get("search_term") if isinstance(args, dict) else None
        if dim is None or not isinstance(term, str):
            return {"error": "invalid_args"}
        try:
            values = with_conn(lambda conn: s2.lookup_values(
                dim, term[:LIMITS.tool_term_max_chars], info, user, live, conn=conn,
                tenant_id=tenant, version=version, limit=LIMITS.live_lookup_limit))
        except s2.LookupRefused as e:
            return {"error": e.code}
        return {"values": list(values)}

    def search_catalog(args: dict) -> dict:
        text = _text(args, "text")
        if text is None:
            return {"error": "invalid_args"}
        text = text[:LIMITS.tool_term_max_chars]
        allowed = policy.allowed_members(info, user)
        k = LIMITS.catalog_search_k
        qvec = embed_fn([text])[0]          # before the connection opens: no DB time spent

        def search(conn):
            return (cards.vector_search(conn, tenant, version, qvec, allowed, k),
                    cards.fts_search(conn, tenant, version, text, allowed, k),
                    cards.exact_search(conn, tenant, version, text, allowed))
        vec, fts, exact = with_conn(search)
        scores: dict[str, float] = {}
        for items in ([m for m, _ in vec], [m for m, _ in fts], list(exact)):
            for rank, m in enumerate(items, start=1):
                scores[m] = scores.get(m, 0.0) + 1.0 / (LIMITS.rrf_k + rank)
        order = sorted(scores, key=lambda m: (-scores[m], m))[:LIMITS.catalog_max_results]
        mviews = policy.member_views(info, user)
        out = []
        for m in order:
            if m.startswith("view:"):
                out.append({"member_id": m, "kind": "view", "view": m.removeprefix("view:")})
            else:
                views = mviews.get(m)
                if not views:
                    continue
                out.append({"member_id": m, "kind": info.kinds.get(m, "member"),
                            "view": views[0]})
        return {"members": out}

    def spec(name, description, props):
        return ToolSpec(name=name, description=description, handler=handlers[name],
                        input_schema={"type": "object", "properties": props,
                                      "required": list(props), "additionalProperties": False})

    handlers = {"get_metric": get_metric, "get_dimension_values": get_dimension_values,
                "search_catalog": search_catalog}
    s = {"type": "string"}
    return [
        spec("get_metric", "Read the description, unit, additivity and allowed dimensions of one "
             "member (measure or dimension) that the user may see. Returns "
             "{error: not_allowed} otherwise.", {"member_id": s}),
        spec("get_dimension_values", "Find values of a dimension that match a partial search "
             "term, for the values the user may see. Use it to turn a name in the question "
             "into the exact stored value.", {"dimension_id": s, "search_term": s}),
        spec("search_catalog", "Search the members (measures, dimensions, views) the user may "
             "see by free text. Returns member id, kind and view.", {"text": s}),
    ]
