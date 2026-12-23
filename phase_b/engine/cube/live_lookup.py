"""Live dimension lookup through Cube (Step 2 `LiveLookup` protocol, spec 5.3).

The distinct values of one dimension that contain the search term, limited by the user's row policy: grants AND
deny rules are in the compiled SQL (the same rls.py path and SEC-3 check as every query). The statement goes
through the gateway, with `LIMIT live_lookup_limit` and the shorter timeout `live_lookup_timeout_seconds`:
the gateway takes min(per_query_timeout_seconds, ctx.warehouse_policy.statement_timeout_seconds), so the lookup
passes a context whose policy timeout is min(existing, live_lookup_timeout_seconds). No 3a code changes.

The protocol is synchronous and carries no context: the GatewayContext (tenant, user, turn, model version) is
bound when the object is built, one per turn.

Inside a turn (step 4c, B1/B2) build it with `live_for(engine)(ctx, gctx)` ON the turn's event loop: the lookup is
then bound to that loop and to the turn's GatewayContext (server turn_id, B1 policy_hash, shared statement count).
A sync `lookup` from a worker thread (B4 tool handler, B5 detector) runs `alookup` ON THE TURN'S LOOP
(run_coroutine_threadsafe) and waits; it never starts a second loop, so the B9 semaphore of the loop's Gateway bounds
it too. A sync call on the loop's own thread is refused (it would block the loop it waits for).
Without a bound loop (standalone use, tests) `lookup` keeps its old behaviour: its own asyncio.run."""
from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from phase_b.config import LIMITS
from phase_b.contracts.user import UserContext
from phase_b.engine.base import CompiledQuery
from phase_b.engine.cube.engine import CubeEngine, EngineRefusal
from phase_b.engine.cube.translate import member_name
from phase_b.gateway.gateway import GatewayContext
from phase_b.index import policy, s2


class CubeLiveLookup:
    def __init__(self, engine: CubeEngine, ctx: GatewayContext, *, loop: asyncio.AbstractEventLoop | None = None):
        self._engine = engine
        self._loop = loop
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
        """The values. Raises s2.LookupFailed with the code when an area could not be read: a value that is not found
        then proves nothing. An area whose rows are closed to this user gives no value, unless every area is closed."""
        values: list[str] = []
        closed, read = None, False
        self.last = []
        for view, query in self._queries(dimension_id, search_term, user):
            try:
                cq = await asyncio.to_thread(self._engine.compile_query, query, view, user, self._ctx)
            except EngineRefusal as e:
                if e.status != "policy_denied":
                    raise s2.LookupFailed(e.code, dimension_id) from None
                closed = closed or e.code
                continue
            self.last.append(cq)
            res = await self._engine.execute(cq, self._ctx)
            if res.status not in ("ok", "empty"):
                raise s2.LookupFailed(res.error_code or res.status, dimension_id)
            read = True
            values += [str(r[0]) for r in res.rows if r[0] is not None and str(r[0]) not in values]
            if len(values) >= LIMITS.live_lookup_limit:
                break
        if closed is not None and not read:
            raise s2.LookupFailed(closed, dimension_id)
        return values[:LIMITS.live_lookup_limit]

    def lookup(self, dimension_id: str, search_term: str, user: UserContext) -> list[str]:
        if self._loop is not None:
            return self._on_bound_loop(dimension_id, search_term, user)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.alookup(dimension_id, search_term, user))
        with ThreadPoolExecutor(max_workers=1) as pool:      # called inside a running loop: own loop in a thread
            return pool.submit(asyncio.run, self.alookup(dimension_id, search_term, user)).result()

    def _on_bound_loop(self, dimension_id: str, search_term: str, user: UserContext) -> list[str]:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            raise RuntimeError("a bound live lookup cannot block its own event loop: await alookup")
        coro = self.alookup(dimension_id, search_term, user)
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        except RuntimeError:            # the turn's loop is closed (a late tool thread): nothing runs
            coro.close()
            raise
        try:
            return fut.result(timeout=LOOKUP_WAIT_SECONDS)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            raise


# The longest a worker thread waits for a lookup on the turn's loop: every view of the dimension may run one
# statement (each bounded by the gateway timeout); the B4 tool adapter has its own shorter limit on top.
LOOKUP_WAIT_SECONDS = 4 * LIMITS.per_query_timeout_seconds


def live_for(engine: CubeEngine) -> Callable[[object, GatewayContext], CubeLiveLookup]:
    """The TurnDeps.live_for factory. Call the result on the turn's event loop with the turn's LoadedContext and
    GatewayContext: the lookup carries the server turn_id and B1's policy_hash and runs on that loop."""
    def make(ctx, gctx: GatewayContext) -> CubeLiveLookup:
        return CubeLiveLookup(engine, gctx, loop=asyncio.get_running_loop())
    return make
