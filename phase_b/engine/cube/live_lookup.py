"""Live dimension lookup through Cube (Step 2 `LiveLookup` protocol, spec 5.3).

The distinct values of one dimension that contain the search term, limited by the user's row policy: grants AND
deny rules are in the compiled SQL (the same rls.py path and SEC-3 check as every query). The statement goes
through the gateway, with `LIMIT live_lookup_limit` and the shorter timeout `live_lookup_timeout_seconds`:
the gateway takes min(per_query_timeout_seconds, ctx.warehouse_policy.statement_timeout_seconds), so the lookup
passes a context whose policy timeout is min(existing, live_lookup_timeout_seconds). No 3a code changes.

The protocol is synchronous and carries no context: the GatewayContext (tenant, user, turn, model version) is
bound when the object is built, one per turn."""
from __future__ import annotations

import asyncio
import dataclasses
from concurrent.futures import ThreadPoolExecutor

from phase_b.config import LIMITS
from phase_b.contracts.user import UserContext
from phase_b.engine.base import CompiledQuery
from phase_b.engine.cube.engine import CubeEngine, EngineRefusal
from phase_b.engine.cube.translate import member_name
from phase_b.gateway.gateway import GatewayContext
from phase_b.index import policy


class CubeLiveLookup:
    def __init__(self, engine: CubeEngine, ctx: GatewayContext):
        self._engine = engine
        self._ctx = dataclasses.replace(
            ctx, warehouse_policy=ctx.warehouse_policy.model_copy(update={
                "statement_timeout_seconds": min(ctx.warehouse_policy.statement_timeout_seconds,
                                                 LIMITS.live_lookup_timeout_seconds)}))
        self.last: list[CompiledQuery] = []          # compiled lookups of the last call (tests, audit)

    def _queries(self, dimension_id: str, term: str, user: UserContext) -> list[tuple[str, dict]]:
        manifest = self._engine._manifest(self._ctx, user)
        views = policy.member_views(manifest, user).get(dimension_id, [])   # views that show it to this user
        ds, name = dimension_id.split(".", 1)
        out = []
        for view in views:
            m = f"{view}.{member_name(ds, name)}"
            out.append((view, {"dimensions": [m], "order": [[m, "asc"]], "limit": LIMITS.live_lookup_limit,
                               "filters": [{"member": m, "operator": "contains", "values": [term]}]}))
        return out

    async def alookup(self, dimension_id: str, search_term: str, user: UserContext) -> list[str]:
        values: list[str] = []
        self.last = []
        for view, query in self._queries(dimension_id, search_term, user):
            try:
                cq = await asyncio.to_thread(self._engine.compile_query, query, view, user, self._ctx)
            except EngineRefusal:
                continue                              # fail closed: a view that cannot be compiled gives no value
            self.last.append(cq)
            res = await self._engine.execute(cq, self._ctx)
            values += [str(r[0]) for r in res.rows if r[0] is not None and str(r[0]) not in values]
            if len(values) >= LIMITS.live_lookup_limit:
                break
        return values[:LIMITS.live_lookup_limit]

    def lookup(self, dimension_id: str, search_term: str, user: UserContext) -> list[str]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.alookup(dimension_id, search_term, user))
        with ThreadPoolExecutor(max_workers=1) as pool:      # called inside a running loop: own loop in a thread
            return pool.submit(asyncio.run, self.alookup(dimension_id, search_term, user)).result()
