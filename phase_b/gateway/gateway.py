"""Gateway B9: every warehouse statement passes here (SEC-12).

Order: guard -> row limit -> load window -> cache lookup (a hit sends nothing, uses no slot) ->
turn slot (spec 7.3 #2) -> semaphore -> runner -> audit row -> cache put.
Every refusal writes a security_audit row, then raises.

The turn slot is counted in the store (turn_counter, table turn_statements under RLS), so the cap holds
across processes and workers. Nothing resets a turn's count (owner 19 Dec 2026). On the first reservation of
a (tenant, turn) in this Gateway, old turn_statements rows of that tenant are deleted by age
(turn_counter.cleanup), best effort: a failure is logged and never fails the statement.
The semaphore (B9) limits parallel statements per Gateway; use one Gateway per event loop (the engine
keeps its own per-loop map, engine.LoopGateways)."""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

import psycopg

from phase_b.config import LIMITS
from phase_b.contracts.s1_ext import WarehousePolicy
from phase_b.gateway import audit, cache, turn_counter
from phase_b.gateway.codec import sha256
from phase_b.gateway.guard import GatewayRefusal, add_row_limit
from phase_b.s1.errors import ReadOnlyViolation
from phase_b.s1.runner import SqlRunner

_WINDOW = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")
_MINUTES_PER_DAY = 24 * 60
_TRACKED_TURNS = 4096          # "turn already seen here" memory only; the count itself lives in the store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class GatewayContext:
    tenant_id: str
    user_id: str
    turn_id: str
    model_version: int
    policy_hash: str | None
    data_freshness: str | None
    warehouse_policy: WarehousePolicy


@dataclass(frozen=True)
class GatewayResult:
    rows: list[tuple]
    columns: list[str] | None
    from_cache: bool
    executed_sql: str


def _minute(h: str, m: str) -> int:
    hh, mm = int(h), int(m)
    if hh > 23 or mm > 59:
        raise ValueError
    return hh * 60 + mm


def _parse_windows(windows: list[str]) -> list[tuple[int, int]]:
    out = []
    for w in windows:
        m = _WINDOW.match(w)
        try:
            if m is None:
                raise ValueError
            out.append((_minute(m[1], m[2]), _minute(m[3], m[4])))
        except ValueError:
            raise GatewayRefusal("load_window_invalid") from None   # fail closed
    return out


def _in_window(now_min: int, start: int, end: int) -> bool:
    # inclusive ends (POC rule); start > end crosses midnight
    return start <= now_min <= end if start <= end else (now_min >= start or now_min <= end)


class Gateway:
    def __init__(self, runner: SqlRunner, store_connect: Callable[[], psycopg.Connection], *,
                 now: Callable[[], datetime] | None = None):
        self._runner = runner
        self._store_connect = store_connect
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._sem = asyncio.Semaphore(LIMITS.max_parallel_warehouse_statements)
        self._lock = threading.Lock()
        # tenants this Gateway reserved slots for, per recent turn (bounded): only to run the age-based
        # cleanup once per (tenant, turn) here. The count itself is never kept here.
        self._turn_tenants: OrderedDict[str, set[str]] = OrderedDict()

    def forget_turn(self, turn_id: str) -> None:
        """In-process bookkeeping only: drop the turn from this Gateway's memory. It does NOT reset the
        shared count (owner decision 19 Dec 2026): the same turn stays capped."""
        with self._lock:
            self._turn_tenants.pop(turn_id, None)

    def _cleanup_old_turns(self, tenant_id: str) -> None:
        """Best effort (owner 19 Dec 2026): a failure is logged and never fails the statement."""
        try:
            self._store(turn_counter.cleanup, tenant_id)
        except Exception as e:      # noqa: BLE001 - housekeeping only; the reservation below still runs
            log.warning("turn_statements cleanup failed: %s", type(e).__name__)

    def _reserve_slot(self, ctx: GatewayContext) -> None:
        """One atomic reservation in the store; raises GatewayRefusal("statement_cap_exceeded")."""
        with self._lock:
            tenants = self._turn_tenants.setdefault(ctx.turn_id, set())
            first = ctx.tenant_id not in tenants
            tenants.add(ctx.tenant_id)
            self._turn_tenants.move_to_end(ctx.turn_id)
            while len(self._turn_tenants) > _TRACKED_TURNS:
                self._turn_tenants.popitem(last=False)
        if first:
            self._cleanup_old_turns(ctx.tenant_id)
        self._store(turn_counter.reserve, ctx.tenant_id, ctx.turn_id,
                    LIMITS.max_total_warehouse_statements_per_turn)

    def _check_window(self, ctx: GatewayContext) -> None:
        windows = _parse_windows(ctx.warehouse_policy.load_windows)
        now = self._now().astimezone(timezone.utc)
        minute = now.hour * 60 + now.minute
        if any(_in_window(minute, s, e) for s, e in windows):
            raise GatewayRefusal("load_window")

    def _store(self, fn, *args) -> None:
        conn = self._store_connect()
        try:
            fn(conn, *args)
        finally:
            conn.close()

    def _cache_get(self, ctx, key):
        conn = self._store_connect()
        try:
            return cache.get(conn, ctx.tenant_id, key, self._now())
        finally:
            conn.close()

    def _execute(self, sql, params, timeout):
        described = getattr(self._runner, "run_described", None)
        if described is not None:
            return described(sql, params, timeout_seconds=timeout)
        return self._runner.run(sql, params, timeout_seconds=timeout), None

    async def run(self, sql: str, params, ctx: GatewayContext, *,
                  use_cache: bool = True) -> GatewayResult:
        dialect = self._runner.dialect
        try:
            limited = add_row_limit(sql, dialect, LIMITS.gateway_row_limit)
            self._check_window(ctx)
            key = cache.cache_key(ctx.tenant_id, ctx.model_version, limited, params,
                                  ctx.policy_hash, ctx.data_freshness) if use_cache else None
            hit = await asyncio.to_thread(self._cache_get, ctx, key) if key else None
            if hit is not None:
                return GatewayResult(hit.rows, hit.columns, True, limited)
            await asyncio.to_thread(self._reserve_slot, ctx)
        except GatewayRefusal as e:
            await asyncio.to_thread(self._store, audit.write_refusal, ctx, e.code, e.detail,
                                    sha256(sql or ""))
            raise
        sql_hash = sha256(limited)
        timeout = min(LIMITS.per_query_timeout_seconds,
                      ctx.warehouse_policy.statement_timeout_seconds)
        started = time.monotonic()
        status, rows, columns = "ok", [], None
        try:
            async with self._sem:
                rows, columns = await asyncio.to_thread(self._execute, limited, params, timeout)
        except BaseException as e:
            status = "timeout" if isinstance(e, ReadOnlyViolation) \
                and e.code == "statement_timeout" else "error"
            raise
        finally:
            ms = int((time.monotonic() - started) * 1000)
            await asyncio.to_thread(self._store, audit.write_statement, ctx, limited, params,
                                    status, ms, len(rows) if status == "ok" else None, sql_hash)
        if key and cache.encodable(rows):     # a value the cache cannot encode: not cached
            await asyncio.to_thread(self._store, cache.put, ctx.tenant_id, key, rows, columns,
                                    ctx.model_version, ctx.data_freshness, self._now())
        return GatewayResult(rows, columns, False, limited)
