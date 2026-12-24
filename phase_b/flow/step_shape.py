"""4d ShapeStep adapter: wraps the sync B10 `Shaper` for turn.py (steps.ShapeStep protocol).

Every statement B10 needs (grand total, SEC-9 denominator, the empty-result diagnostic) is ONE counted statement
through the same CubeEngine and the turn's GatewayContext, so it carries the turn id and counts in the per-turn cap.
A cap refusal comes back from the engine as status "error" with CAP_CODE; it is re-raised here as the
GatewayRefusal that `Shaper._statement` already handles. This module opens no warehouse connection.

Loops: the sync Shaper runs on its OWN thread pool (_SHAPE_POOL), never the loop's default pool: each statement
it waits for needs default-pool threads itself (engine compile, gateway I/O), so a full default pool of waiting shapes
would deadlock. Each statement hops back to the turn's event loop with `asyncio.run_coroutine_threadsafe` (the
CubeLiveLookup pattern), so the loop is never blocked and the loop's Gateway (B9 semaphore) bounds it. When the turn
is cancelled, the worker sends no further statement and stops waiting for the one in flight (which is cancelled). Close values come from S2 only (`s2.lookup_values`, policy in its SQL) on a
store connection opened in the worker thread and closed after the shape. Rows stay in memory: nothing is logged.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import dataclasses
import threading
import time
from typing import Callable

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.run import QueryRun
from phase_b.engine import calc as real_calc
from phase_b.engine.base import EngineResult
from phase_b.engine.crossview import _strip
from phase_b.engine.unit_guard import CODES, GuardRefusal
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b10_shape import TIME_KEY, Shaper, default_filters
from phase_b.flow.b6_resolve import ResolvedIR
from phase_b.flow.steps import ShapedRun
from phase_b.gateway.gateway import GatewayContext
from phase_b.gateway.guard import GatewayRefusal
from phase_b.gateway.turn_counter import CAP_CODE
from phase_b.index import policy, s2

# The longest a worker thread waits for one statement on the turn's loop (the gateway has its own timeout).
STATEMENT_WAIT_SECONDS = 2 * LIMITS.per_query_timeout_seconds
STATEMENT_TIMEOUT_CODE = "statement_timeout"      # a statement waited longer than STATEMENT_WAIT_SECONDS
_POLL_SECONDS = 0.1             # how often a waiting worker checks that its turn was not cancelled
# shapes wait on the loop; they must never hold the loop's default pool (see the module docstring)
_SHAPE_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=16, thread_name_prefix="b10-shape")


class _NoLive:
    """S2 only: a dimension routed to the live lookup gives no suggestion (no warehouse statement)."""
    def lookup(self, dimension_id, search_term, user):
        return []


@dataclasses.dataclass(frozen=True)
class _Hit:
    value: str
    tags: None = None
    score: float = 1.0
    policy_checked: bool = True      # s2.lookup_values applied the policy in its SQL


class _S2CloseValues:
    """The ValueIndex seam of B10 over s2.lookup_values (the one S2 function that fits). It takes the model, user,
    tenant and version from the turn's context, and reads the policy predicates itself, so `predicates` is
    ignored here. A dimension S2 cannot serve gives no value."""

    def __init__(self, store_connect: Callable, ctx: LoadedContext):
        self._connect, self._ctx = store_connect, ctx
        self._conn = None

    def close_values(self, *, dimension_id, term, min_similarity, predicates, limit):
        if self._conn is None:
            self._conn = self._connect()
        c = self._ctx
        limits = dataclasses.replace(LIMITS, suggestion_min_similarity=min_similarity)
        try:
            values = s2.lookup_values(dimension_id, term, c.manifest, c.user, _NoLive(), conn=self._conn,
                                      tenant_id=c.tenant_id, version=c.model_version, limit=limit,
                                      limits=limits)
        except s2.LookupRefused:
            return []
        return [_Hit(v) for v in values]

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


@dataclasses.dataclass(frozen=True)
class _Diagnosis:
    has_rows: bool | None      # None: the statement failed for a reason other than the cap


class _GatewaySource:
    """The engine source of one shape call. Its methods are sync and run in the worker thread."""

    def __init__(self, engine, ctx: LoadedContext, gctx: GatewayContext, loop, resolved: ResolvedIR,
                 rows: list[tuple], columns: list[str]):
        self.engine, self.ctx, self.gctx, self.loop, self.resolved = engine, ctx, gctx, loop, resolved
        self._rows, self._columns = rows, columns
        self.info = policy.get_model(ctx.manifest)
        self.cancelled = threading.Event()        # set when the turn is cancelled: no further statement

    # ---- rows
    def rows(self, run: QueryRun) -> list[dict]:
        """The engine rows as dicts. With a time grain, the time bucket column is renamed to TIME_KEY: the column
        named by the time dimension id (the engine names it after the time member); without a time_dim in the IR,
        the one column that is neither a measure (shown or only ranked by) nor a dimension. Otherwise no rename (B10
        then fails the run)."""
        ir = run.ir
        cols = list(self._columns)
        if ir is not None and ir.time_grain is not None:
            tdim = ir.time.time_dim if ir.time is not None else None
            if tdim and cols.count(tdim) == 1:
                time_col = tdim
            else:
                known = {*ir.measures, *ir.dimensions, *([ir.rank.by] if ir.rank else [])}
                extra = [c for c in cols if c not in known]
                time_col = extra[0] if not tdim and len(extra) == 1 else None
            if time_col is not None:
                cols = [TIME_KEY if c == time_col else c for c in cols]
        return [dict(zip(cols, r)) for r in self._rows]

    # ---- statements (each ONE counted engine statement on the turn's loop)
    def _run(self, ir: IRv1, *, slice_filters: bool = True):
        if self.cancelled.is_set():
            raise concurrent.futures.CancelledError("the turn was cancelled")
        coro = self.engine.run(ir, self.ctx.user, self.gctx, slice_filters=slice_filters,
                               today=self.resolved.today)
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        deadline = time.monotonic() + STATEMENT_WAIT_SECONDS
        while True:
            try:
                res = fut.result(timeout=_POLL_SECONDS)
                break
            except concurrent.futures.TimeoutError:
                if self.cancelled.is_set():
                    fut.cancel()
                    raise concurrent.futures.CancelledError("the turn was cancelled") from None
                if time.monotonic() >= deadline:
                    # a timed-out statement is a FAILED statement (owner), not an error card: callers treat a
                    # status "error" result like any other failure (grand total {}, diagnostic None)
                    fut.cancel()
                    return EngineResult([], [], "error", STATEMENT_TIMEOUT_CODE)
        if res.status == "error" and res.error_code == CAP_CODE:
            raise GatewayRefusal(CAP_CODE, {})
        return res

    def grand_total(self, run: QueryRun, *, scope: str = "filtered") -> dict:
        ir = run.ir
        if ir.rules and ir.time_grain is not None:      # RUL-32: the whole time is longer than the period of the rule
            return {}
        measures = list(ir.measures)
        if ir.share is not None and ir.share.measure not in measures:
            measures.append(ir.share.measure)
        # of a comparison: the total of the asked side; its segment filter would go with the compare
        filters = [*ir.filters, *(ir.compare.filter_left if ir.compare else ())]
        q = _strip(ir, measures=measures, filters=filters, dimensions=[], time_grain=None, order_by=[], limit=None,
                   having=[], benchmark=None)
        res = self._run(q, slice_filters=scope != "unfiltered")
        if res.error_code in CODES:             # two currencies in the total: the card is refused, not only its total
            raise GuardRefusal(res.error_code)
        if res.status not in ("ok", "empty"):
            self.total_error = res.error_code       # B10 traces a complete list that lost its total
            return {}
        row = res.rows[0] if res.rows else None
        return {m: (row[res.columns.index(m)] if row is not None else None) for m in measures}

    def diagnose(self, run: QueryRun) -> _Diagnosis:
        """The run again with the user's filters removed (same time range, same policy, default filters kept),
        limit 1. Rows back: the filters removed them. An ungrouped aggregate always returns one row (a count is 0,
        not NULL), so a run without dimensions and with a time range is bucketed by year: no data in the range
        means no row. Without a time range, an all-NULL row counts as no row."""
        ir = run.ir
        keep = default_filters(ir, self.resolved, self.info)
        grain = "year" if not ir.dimensions and self.resolved.time.start is not None else None
        if ir.rules:                            # RUL-33: a rule has a number only for its own period
            grain = ir.time_grain
        q = _strip(ir, filters=keep, time_grain=grain, order_by=[], limit=1, having=[], benchmark=None)
        res = self._run(q)
        if res.error_code in CODES:             # refused for what the rows hold: there are rows; no number is shown
            return _Diagnosis(True)
        if res.status not in ("ok", "empty"):
            return _Diagnosis(None)
        if not res.rows:
            return _Diagnosis(False)
        if grain is None and not ir.dimensions and all(v is None or ir.rules and v == 0 for v in res.rows[0]):
            return _Diagnosis(False)            # a count over nobody is 0
        return _Diagnosis(True)


class B10ShapeStep:
    """steps.ShapeStep over B10. `engine` is the CubeEngine of the turn; `store_connect` opens a store connection
    (TurnDeps.store_connect) for the S2 close values."""

    def __init__(self, engine, store_connect: Callable, *, calc=real_calc, limits=LIMITS):
        self._engine, self._store_connect = engine, store_connect
        self._calc, self._limits = calc, limits

    async def shape(self, ctx: LoadedContext, gctx: GatewayContext, run: QueryRun, rows: list[tuple],
                    columns: list[str], resolved: ResolvedIR | None = None) -> ShapedRun:
        if resolved is None:
            raise ValueError("B10 needs the B6 ResolvedIR of the run")
        loop = asyncio.get_running_loop()
        source = _GatewaySource(self._engine, ctx, gctx, loop, resolved, rows, columns)
        index = _S2CloseValues(self._store_connect, ctx)

        def work() -> ShapedRun:
            try:
                return Shaper(ctx, source, self._calc, index=index, limits=self._limits).shape(run, resolved)
            finally:
                index.close()

        call = contextvars.copy_context().run          # as asyncio.to_thread does
        try:
            return await loop.run_in_executor(_SHAPE_POOL, call, work)
        except asyncio.CancelledError:
            source.cancelled.set()
            raise
