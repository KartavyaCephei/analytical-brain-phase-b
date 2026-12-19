"""Postgres runner pool (step 4c).

RunnerPool: `size` independent ReadOnlyRunner objects, each with its own connection (a psycopg
connection is not shared between threads). A call takes one idle runner from a thread-safe queue,
runs on it and gives it back, so up to `size` statements run at the same time. The Gateway semaphore
(B9) stays the limit on parallel statements; size the pool to LIMITS.max_parallel_warehouse_statements.

Budget: ONE budget for the whole pool (not split per runner). `statements` counts every statement
of every runner; the (budget + 1)-th call raises LoaderBudgetExceeded, as ReadOnlyRunner does. A call
may pass a smaller `budget`; the pool budget is never raised by a caller.
At question time the pool is long-lived and shared by every turn, so its budget is None (no pool limit):
the per-turn cap is the shared counter in the store (Gateway -> turn_counter,
max_total_warehouse_statements_per_turn). An int budget is for short-lived uses (loaders, tests).
"""
from __future__ import annotations

import queue
import sys
import threading
from collections.abc import Callable

from phase_b.config import LIMITS
from phase_b.s1.runner import LoaderBudgetExceeded, ReadOnlyRunner


class RunnerPool:
    """Same run(...) / type_categories(...) / close() interface as ReadOnlyRunner; N connections."""

    dialect = "postgres"

    def __init__(self, dsn: str, size: int, budget: int | None = None, timeout_seconds: int | None = None):
        if size < 1:
            raise ValueError("size must be at least 1")
        self.budget = budget
        self.timeout_seconds = timeout_seconds or LIMITS.per_query_timeout_seconds
        self.statements = 0
        self._lock = threading.Lock()
        self._closed = False
        # each runner gets the whole budget (no limit when None): the pool counter is the one that refuses
        runner_budget = sys.maxsize if budget is None else budget
        self._runners = [ReadOnlyRunner(dsn, budget=runner_budget, timeout_seconds=self.timeout_seconds)
                         for _ in range(size)]
        self._idle: queue.Queue[ReadOnlyRunner] = queue.Queue()
        for r in self._runners:
            self._idle.put(r)

    @property
    def size(self) -> int:
        return len(self._runners)

    def _take_budget(self, budget: int | None) -> None:
        limits = [b for b in (self.budget, budget) if b is not None]
        effective = min(limits) if limits else None
        with self._lock:
            if self._closed:
                raise RuntimeError("runner pool is closed")
            if effective is not None and self.statements >= effective:
                raise LoaderBudgetExceeded({"budget": effective})
            self.statements += 1

    def _call(self, fn: Callable[[ReadOnlyRunner], object]):
        runner = self._idle.get()          # blocks until a runner is idle
        try:
            return fn(runner)
        finally:
            with self._lock:
                closed = self._closed
            if closed:
                runner.close()
            self._idle.put(runner)

    def run(self, sql: str, params: tuple | list | None = None, *,
            budget: int | None = None, timeout_seconds: int | None = None) -> list[tuple]:
        self._take_budget(budget)
        return self._call(lambda r: r.run(sql, params, timeout_seconds=timeout_seconds))

    def type_categories(self, probes, *, budget: int | None = None,
                        timeout_seconds: int | None = None) -> list[str]:
        self._take_budget(budget)
        return self._call(lambda r: r.type_categories(probes, timeout_seconds=timeout_seconds))

    def close(self) -> None:
        """Close every idle runner now; a runner still in use is closed when it is given back."""
        with self._lock:
            self._closed = True     # new calls are refused from here on
        idle: list[ReadOnlyRunner] = []
        while True:
            try:
                idle.append(self._idle.get_nowait())
            except queue.Empty:
                break
        for r in idle:
            r.close()
            self._idle.put(r)       # put back so a call that raced with close never blocks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

