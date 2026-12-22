"""Step 4d: the real ShapeStep adapter (phase_b/flow/step_shape.py). No database, no warehouse: a fake async
engine records every statement; the S2 lookup is replaced by a recorder. Synthetic names only (spec 0.1).

Owner decisions (19 Dec 2026): every source statement is one counted engine statement through the turn's
GatewayContext; the sync Shaper runs in a worker thread and every statement hops back to the turn's loop; the
empty-result diagnostic is ONE statement (user filters removed, default filters / time / policy kept)."""
from __future__ import annotations

import asyncio
import functools
import threading
import time
from datetime import date

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter
from phase_b.engine.base import EngineResult
from phase_b.flow import step_shape, steps
from phase_b.flow.b10_shape import (FILTERS_REMOVED_ALL_ROWS, NO_DATA_IN_TIME_RANGE, NO_ROWS_MATCHED, TIME_KEY)
from phase_b.gateway.gateway import GatewayContext
from phase_b.gateway.turn_counter import CAP_CODE
from phase_b.index import policy
from tests.fixtures import world4d_shape as w

NAME = "alpha"
CAP_LIMIT = LIMITS.max_total_warehouse_statements_per_turn


def aio(fn):
    """Run an async test on its own event loop (the repo has no pytest-asyncio)."""
    @functools.wraps(fn)
    def run(*a, **k):
        return asyncio.run(fn(*a, **k))
    return run


class FakeEngine:
    """Async engine fake. `script` maps a purpose key to an EngineResult; every call is recorded. A call past
    the cap answers like the real engine: status error, error_code CAP_CODE."""

    def __init__(self, *, results=None, prior=0, delay=0.0):
        self.results = list(results or [])
        self.calls: list[dict] = []
        self.statements = prior
        self.delay = delay
        self.threads: list[int] = []
        self.loops: list = []

    async def run(self, ir, user, ctx, *, slice_filters=True, today=None):
        self.loops.append(asyncio.get_running_loop())
        self.calls.append({"ir": ir, "user": user, "ctx": ctx, "slice_filters": slice_filters, "today": today})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.statements + 1 > CAP_LIMIT:
            return EngineResult([], [], "error", CAP_CODE)
        self.statements += 1
        return self.results.pop(0) if self.results else EngineResult([], [], "empty")


def _ok(rows, columns):
    return EngineResult(rows, columns, "ok" if rows else "empty", sql="SELECT 1")


class _Conn:
    closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def s2_calls(monkeypatch):
    calls = []

    def fake_lookup(dimension_id, term, model, user, live, *, conn, tenant_id, version, limit, limits):
        calls.append({"dimension_id": dimension_id, "term": term, "live": live, "limits": limits,
                      "conn": conn, "tenant_id": tenant_id, "version": version, "limit": limit})
        return ["val_near"]

    monkeypatch.setattr(step_shape.s2, "lookup_values", fake_lookup)
    return calls


def gctx_of(ctx):
    info = policy.get_model(ctx.manifest)
    return GatewayContext(tenant_id=ctx.tenant_id, user_id=ctx.user.user_id, turn_id="turn_x",
                          model_version=ctx.model_version, policy_hash="ph", data_freshness=None,
                          warehouse_policy=info.tenant.warehouse_policy)


def make(engine, conns=None):
    ctx = w.ctx(NAME)
    conns = conns if conns is not None else []

    def store_connect():
        c = _Conn()
        conns.append(c)
        return c

    return step_shape.B10ShapeStep(engine, store_connect), ctx, gctx_of(ctx)


async def go(step, ctx, gctx, ir, rows, columns, resolved=None):
    run = w.run_for(ir, [dict()] * len(rows))
    return await step.shape(ctx, gctx, run, rows, columns, resolved or w.resolved_of(ir))


def _empty_ir():
    d = w.dim_of(NAME)
    return w.make_ir(NAME, dimensions=[d], filters=[Filter(member=d, op="eq", values=["val_zzz"])])


# ---------------------------------------------------------------- protocol and rows
def test_the_step_satisfies_the_shape_protocol():
    assert isinstance(step_shape.B10ShapeStep(FakeEngine(), lambda: _Conn()), steps.ShapeStep)


@aio
async def test_rows_become_dicts_keyed_by_column_and_the_shape_is_set():
    d, m = w.dim_of(NAME), w.measure(NAME)
    step, ctx, gctx = make(FakeEngine())
    ir = w.make_ir(NAME, dimensions=[d])
    out = await go(step, ctx, gctx, ir, [("c0", 3.0), ("c1", 2.0)], [d, m])
    assert out.rows == [{d: "c0", m: 3.0}, {d: "c1", m: 2.0}]
    assert out.run.shape == "category_breakdown" and out.measure_label == m.split(".")[1].replace("_", " ").capitalize()


@aio
async def test_the_time_column_is_renamed_to_the_bucket_key():
    d, m, t = w.dim_of(NAME), w.measure(NAME), w.W[NAME].fact + "." + w.W[NAME].time_field
    step, ctx, gctx = make(FakeEngine())
    ir = w.make_ir(NAME, time_grain="month", time=w.abs_time(date(2025, 1, 1), date(2025, 3, 1)))
    rows = [(date(2025, 1, 1), 1.0), (date(2025, 2, 1), 2.0)]
    out = await go(step, ctx, gctx, ir, rows, [t, m])
    assert out.run.shape == "time_series"
    assert [r[TIME_KEY] for r in out.rows] == ["2025-01-01", "2025-02-01"]
    assert all(t not in r for r in out.rows)


# ---------------------------------------------------------------- grand total: one counted statement
@aio
async def test_the_grand_total_is_one_counted_engine_statement_with_the_turn_context():
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(results=[_ok([(100.0,)], [m])])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m), order_by=[(m, "desc")], limit=5)
    out = await go(step, ctx, gctx, ir, [("c0", 60.0), ("c1", 40.0)], [d, m])
    assert len(eng.calls) == 1 and eng.statements == 1
    call = eng.calls[0]
    assert call["ctx"] is gctx and call["user"] == ctx.user
    stripped = call["ir"]
    assert stripped.dimensions == [] and stripped.time_grain is None and stripped.limit is None
    assert stripped.order_by == [] and stripped.share is None and stripped.rank is None
    assert call["slice_filters"] is True              # share scope "filtered" keeps the user filters
    assert [r.purpose for r in out.aux_runs] == ["grand_total"]
    assert out.run.rows_meta.grand_total == {m: 100.0}


@aio
async def test_an_unfiltered_total_drops_the_user_filters_through_the_engine():
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(results=[_ok([(200.0,)], [m])])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m, scope="unfiltered"),
                   filters=[Filter(member=d, op="eq", values=["c0"])])
    await go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m])
    assert eng.calls[0]["slice_filters"] is False and eng.statements == 1


@aio
async def test_a_grand_total_refused_at_the_cap_becomes_the_cap_notice():
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(prior=CAP_LIMIT)
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m))
    out = await go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m])
    assert CAP_CODE in out.notices and out.run.status == "error"
    assert eng.statements == CAP_LIMIT                    # the refused statement is not counted


def _share(d, m, scope="filtered"):
    from phase_b.contracts.ir import Share
    return Share(by=d, measure=m, share_scope=scope)


# ---------------------------------------------------------------- loops and threads
@aio
async def test_the_shaper_runs_off_the_loop_and_statements_run_on_the_turn_loop():
    d, m = w.dim_of(NAME), w.measure(NAME)
    seen = {}

    class Probe(FakeEngine):
        async def run(self, *a, **k):
            seen["loop_thread"] = threading.get_ident()
            return await super().run(*a, **k)

    eng = Probe(results=[_ok([(100.0,)], [m])], delay=0.05)
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m))
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.005)
            ticks += 1

    t = asyncio.create_task(ticker())
    loop = asyncio.get_running_loop()
    await go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m])
    t.cancel()
    assert eng.loops == [loop]                           # the statement ran on the turn's loop
    assert seen["loop_thread"] == threading.get_ident()  # ... in the turn's thread, not the worker
    assert ticks >= 3                                    # the loop stayed responsive during the statement


# ---------------------------------------------------------------- empty result diagnostic
@aio
async def test_diagnostic_rows_without_the_filters_gives_the_filters_message_and_s2_suggestions(s2_calls):
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(results=[_ok([("c0", 5.0)], [d, m])])
    conns = []
    step, ctx, gctx = make(eng, conns)
    out = await go(step, ctx, gctx, _empty_ir(), [], [d, m])
    assert out.run.status == "empty" and out.message.startswith(FILTERS_REMOVED_ALL_ROWS)
    assert "val_near" in out.suggestions
    assert eng.statements == 1 and len(eng.calls) == 1            # exactly one diagnostic statement
    assert [r.purpose for r in out.aux_runs] == ["diagnostic"]
    assert s2_calls and s2_calls[0]["term"] == "val_zzz" and s2_calls[0]["live"] is not None
    assert all(c.closed for c in conns)                           # the S2 connection is closed


@aio
async def test_diagnostic_without_rows_gives_the_time_range_message_and_no_suggestions(s2_calls):
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(results=[EngineResult([], [d, m], "empty")])
    step, ctx, gctx = make(eng)
    out = await go(step, ctx, gctx, _empty_ir(), [], [d, m])
    assert out.message == NO_DATA_IN_TIME_RANGE and out.suggestions == []
    assert s2_calls == [] and eng.statements == 1


@aio
async def test_diagnostic_ir_drops_user_filters_keeps_default_filters_time_and_dimensions():
    d, m = w.dim_of(NAME), w.measure(NAME)
    locked = Filter(member=d, op="is_not_null")
    eng = FakeEngine(results=[EngineResult([], [d, m], "empty")])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d], time=w.abs_time(), limit=50, order_by=[(m, "desc")],
                   filters=[Filter(member=d, op="eq", values=["val_zzz"]), locked])
    resolved = w.resolved_of(ir, applied=[f"default_filter:{d}"])
    ctx2 = w.ctx(NAME, None, w.m_locked_default(locked))
    step2 = step_shape.B10ShapeStep(eng, lambda: _Conn())
    await step2.shape(ctx2, gctx_of(ctx2), w.run_for(ir, []), [], [d, m], resolved)
    q = eng.calls[0]["ir"]
    assert q.filters == [locked]                                   # user filter gone, default kept
    assert q.time == ir.time and q.dimensions == [d]               # same time range
    assert q.limit == 1 and q.order_by == [] and q.share is None and q.rank is None
    assert eng.calls[0]["ctx"].turn_id == "turn_x" and eng.calls[0]["user"] == ctx2.user  # same policy / RLS


@aio
async def test_diagnostic_refused_at_the_cap_gives_the_notice_and_no_suggestions(s2_calls):
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(prior=CAP_LIMIT)
    step, ctx, gctx = make(eng)
    out = await go(step, ctx, gctx, _empty_ir(), [], [d, m])
    assert CAP_CODE in out.notices and out.suggestions == [] and s2_calls == []
    assert out.run.status == "empty" and eng.statements == CAP_LIMIT


@aio
async def test_a_scalar_diagnostic_row_of_nulls_is_not_a_row(s2_calls):
    m = w.measure(NAME)
    eng = FakeEngine(results=[_ok([(None,)], [m])])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, filters=[Filter(member=w.dim_of(NAME), op="eq", values=["val_zzz"])])
    out = await go(step, ctx, gctx, ir, [], [m])
    assert out.message == NO_DATA_IN_TIME_RANGE


@aio
async def test_a_non_ok_run_is_returned_unchanged_with_no_statement():
    eng = FakeEngine()
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME)
    run = w.make_run(ir, status="error", error_code="x")
    out = await step.shape(ctx, gctx, run, [], [], w.resolved_of(ir))
    assert out.run.status == "error" and eng.calls == []


# ---------------------------------------------------------------- opus final review (19 Dec 2026)
def test_r1_shapes_never_starve_the_default_thread_pool():
    """Each statement of a shape needs the loop's default pool (engine compile, gateway I/O). A shape that held a
    default-pool slot while it waits would deadlock when the pool is full: shapes use their own pool."""
    import concurrent.futures as cf
    d, m = w.dim_of(NAME), w.measure(NAME)

    class PoolEngine(FakeEngine):
        async def run(self, *a, **k):
            await asyncio.to_thread(lambda: None)        # like engine compile / gateway execute
            return await super().run(*a, **k)

    async def main():
        asyncio.get_running_loop().set_default_executor(cf.ThreadPoolExecutor(max_workers=1))
        eng = PoolEngine(results=[_ok([(100.0,)], [m]), _ok([(100.0,)], [m])])
        step, ctx, gctx = make(eng)
        ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m))
        return await asyncio.wait_for(asyncio.gather(
            go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m]), go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m])),
            timeout=5)

    outs = asyncio.run(main())
    assert all(o.run.status == "ok" for o in outs)


@aio
async def test_r2_a_scalar_diagnostic_with_a_time_range_buckets_by_year_so_no_data_means_no_rows(s2_calls):
    m = w.measure(NAME)
    eng = FakeEngine(results=[EngineResult([], [m], "empty")])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, time=w.abs_time(),
                   filters=[Filter(member=w.dim_of(NAME), op="eq", values=["val_zzz"])])
    out = await go(step, ctx, gctx, ir, [], [m])
    assert eng.calls[0]["ir"].time_grain == "year" and eng.calls[0]["ir"].time == ir.time
    assert out.message == NO_DATA_IN_TIME_RANGE and eng.statements == 1


@aio
async def test_r2_a_scalar_diagnostic_bucket_with_a_zero_count_is_data(s2_calls):
    m = w.measure(NAME)
    t = w.W[NAME].fact + "." + w.W[NAME].time_field
    eng = FakeEngine(results=[_ok([(date(2025, 1, 1), 0)], [t, m])])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, time=w.abs_time(),
                   filters=[Filter(member=w.dim_of(NAME), op="eq", values=["val_zzz"])])
    out = await go(step, ctx, gctx, ir, [], [m])
    assert out.message.startswith(FILTERS_REMOVED_ALL_ROWS)


def test_r3_a_cancelled_turn_stops_the_worker_thread_promptly():
    d, m = w.dim_of(NAME), w.measure(NAME)
    finished = threading.Event()
    real = step_shape.Shaper

    class Tracked(real):
        def shape(self, *a, **k):
            try:
                return super().shape(*a, **k)
            finally:
                finished.set()

    async def main():
        eng = FakeEngine(results=[_ok([(100.0,)], [m])], delay=30)
        step, ctx, gctx = make(eng)
        ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m))
        task = asyncio.create_task(go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m]))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        started = time.monotonic()
        while not finished.is_set() and time.monotonic() - started < 3:
            await asyncio.sleep(0.05)
        return finished.is_set(), len(eng.calls)

    step_shape.Shaper = Tracked
    try:
        done, calls = asyncio.run(main())
    finally:
        step_shape.Shaper = real
    assert done and calls == 1


@aio
async def test_r5_the_time_column_is_found_by_the_time_dimension_id():
    d, m = w.dim_of(NAME), w.measure(NAME)
    t = w.W[NAME].fact + "." + w.W[NAME].time_field
    step, ctx, gctx = make(FakeEngine())
    tr = w.abs_time(date(2025, 1, 1), date(2025, 3, 1)).model_copy(update={"time_dim": t})
    ir = w.make_ir(NAME, dimensions=[d], time_grain="month", time=tr)
    rows = [(date(2025, 1, 1), "c0", 1.0, "z"), (date(2025, 2, 1), "c0", 2.0, "z")]
    out = await go(step, ctx, gctx, ir, rows, [t, d, m, "other.tail_col"])
    assert [r[TIME_KEY] for r in out.rows] == ["2025-01-01", "2025-02-01"]


@aio
async def test_r6_an_engine_empty_run_gets_the_one_diagnostic_statement(s2_calls):
    """The engine gives status "empty" for zero rows (engine.py); the owner's diagnostic must run for it."""
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = FakeEngine(results=[_ok([("c0", 5.0)], [d, m])])
    step, ctx, gctx = make(eng)
    ir = _empty_ir()
    run = w.make_run(ir, status="empty", row_count=0)
    out = await step.shape(ctx, gctx, run, [], [d, m], w.resolved_of(ir))
    assert out.run.status == "empty" and out.message.startswith(FILTERS_REMOVED_ALL_ROWS)
    assert eng.statements == 1 and [r.purpose for r in out.aux_runs] == ["diagnostic"]


# ---------------------------------------------------------------- timeout: a failed statement, not an error card
class StalledEngine:
    """An engine whose statements never finish; records the cancellation of the in-flight coroutine."""

    def __init__(self):
        self.calls = 0
        self.cancelled = threading.Event()

    async def run(self, ir, user, ctx, *, slice_filters=True, today=None):
        self.calls += 1
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise


def _stalled(monkeypatch):
    monkeypatch.setattr(step_shape, "STATEMENT_WAIT_SECONDS", 0.3)
    return StalledEngine()


@aio
async def test_a_timed_out_grand_total_keeps_the_rows_of_a_non_share_run(monkeypatch):
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = _stalled(monkeypatch)
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d])
    run = w.make_run(ir, row_count=2, truncated=True)
    out = await step.shape(ctx, gctx, run, [("c0", 3.0), ("c1", 2.0)], [d, m], w.resolved_of(ir))
    assert out.run.status == "ok" and out.rows == [{d: "c0", m: 3.0}, {d: "c1", m: 2.0}]
    assert out.run.rows_meta.grand_total == {}
    assert eng.calls == 1 and eng.cancelled.wait(2)       # the in-flight coroutine was cancelled


@aio
async def test_a_timed_out_share_total_gives_the_denominator_error_only(monkeypatch):
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = _stalled(monkeypatch)
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, dimensions=[d], share=_share(d, m))
    out = await go(step, ctx, gctx, ir, [("c0", 60.0)], [d, m])
    assert out.run.status == "error" and out.run.error_code == "share_denominator_missing"
    assert eng.cancelled.wait(2)


@aio
async def test_a_timed_out_diagnostic_gives_the_no_rows_matched_message(monkeypatch, s2_calls):
    d, m = w.dim_of(NAME), w.measure(NAME)
    eng = _stalled(monkeypatch)
    step, ctx, gctx = make(eng)
    out = await go(step, ctx, gctx, _empty_ir(), [], [d, m])
    assert out.run.status == "empty" and out.message == NO_ROWS_MATCHED and out.suggestions == []
    assert s2_calls == [] and eng.cancelled.wait(2)


def test_the_timeout_error_code_is_a_module_constant():
    assert step_shape.STATEMENT_TIMEOUT_CODE == "statement_timeout"


# ---------------------------------------------------------------- Q7: an all-NULL ungrouped scalar is empty
@aio
async def test_q7_an_all_null_scalar_with_a_time_range_runs_the_empty_path(s2_calls):
    m = w.measure(NAME)
    eng = FakeEngine(results=[EngineResult([], [m], "empty")])
    step, ctx, gctx = make(eng)
    ir = w.make_ir(NAME, time=w.abs_time())
    out = await go(step, ctx, gctx, ir, [(None,)], [m])
    assert out.run.status == "empty" and out.run.shape == "empty" and out.rows == []
    assert out.message == NO_DATA_IN_TIME_RANGE and out.narrate is False
    assert eng.statements == 1 and [r.purpose for r in out.aux_runs] == ["diagnostic"]


@aio
async def test_q7_a_zero_scalar_stays_ok():
    m = w.measure(NAME)
    eng = FakeEngine()
    step, ctx, gctx = make(eng)
    out = await go(step, ctx, gctx, w.make_ir(NAME), [(0,)], [m])
    assert out.run.status == "ok" and out.run.shape == "scalar" and eng.statements == 0
