"""Tests for phase_b.llm.usage.LlmCall and UsageLog.

Run directly (no pytest fixtures, no parametrize):
    uv run --no-sync python -c "import tests.test_v11_llm_usage as t; \
    [getattr(t, n)() for n in dir(t) if n.startswith('test_')]; \
    print('all passed')"
"""
from __future__ import annotations

import dataclasses
import threading

from phase_b.llm.usage import LlmCall, UsageLog


def test_one_plan_two_narrate_one_summary() -> None:
    log = UsageLog()
    log.add(LlmCall(step="plan", model="m1", tokens_in=100, tokens_out=50, cost_usd=0.5, ms=10, status="ok", attempt=1))
    log.add(LlmCall(step="narrate", model="m1", tokens_in=200, tokens_out=100, cost_usd=1.0, ms=20, status="error", attempt=1))
    log.add(LlmCall(step="narrate", model="m1", tokens_in=200, tokens_out=100, cost_usd=1.0, ms=20, status="ok", attempt=2))
    log.add(LlmCall(step="summary", model="m1", tokens_in=50, tokens_out=25, cost_usd=0.25, ms=5, status="ok", attempt=1))

    calls = log.calls()
    assert len(calls) == 4
    assert calls[0] == LlmCall(step="plan", model="m1", tokens_in=100, tokens_out=50, cost_usd=0.5, ms=10, status="ok", attempt=1)
    assert calls[1] == LlmCall(step="narrate", model="m1", tokens_in=200, tokens_out=100, cost_usd=1.0, ms=20, status="error", attempt=1)
    assert calls[2] == LlmCall(step="narrate", model="m1", tokens_in=200, tokens_out=100, cost_usd=1.0, ms=20, status="ok", attempt=2)
    assert calls[3] == LlmCall(step="summary", model="m1", tokens_in=50, tokens_out=25, cost_usd=0.25, ms=5, status="ok", attempt=1)

    ti, to, cost = log.totals()
    assert ti == 100 + 200 + 200 + 50  # 550
    assert to == 50 + 100 + 100 + 25  # 275
    assert cost == 0.5 + 1.0 + 1.0 + 0.25  # 2.75


def test_failed_call_with_tokens_counted() -> None:
    log = UsageLog()
    log.add(LlmCall(step="plan", model="m1", tokens_in=100, tokens_out=50, cost_usd=0.5, ms=10, status="error", attempt=1))

    ti, to, cost = log.totals()
    assert ti == 100
    assert to == 50
    assert cost == 0.5
    assert log.unknown() == 0


def test_failed_call_without_tokens() -> None:
    log = UsageLog()
    log.add(LlmCall(step="plan", model="m1", tokens_in=None, tokens_out=None, cost_usd=None, ms=10, status="error", attempt=1))

    ti, to, cost = log.totals()
    assert ti == 0
    assert to == 0
    assert cost == 0.0
    assert log.unknown() == 1


def test_eight_threads_100_calls_each() -> None:
    log = UsageLog()
    errors: list[Exception] = []

    def add_calls() -> None:
        try:
            for i in range(100):
                log.add(LlmCall(step="plan", model="m1", tokens_in=10, tokens_out=5, cost_usd=0.1, ms=1, status="ok", attempt=1))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=add_calls) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert errors == []
    calls = log.calls()
    assert len(calls) == 800

    ti, to, cost = log.totals()
    assert ti == 800 * 10  # 8000
    assert to == 800 * 5  # 4000
    assert abs(cost - 800 * 0.1) < 1e-9  # 80.0, with float tolerance
    assert log.unknown() == 0


def test_returned_tuple_and_record_cannot_be_changed() -> None:
    log = UsageLog()
    log.add(LlmCall(step="plan", model="m1", tokens_in=100, tokens_out=50, cost_usd=0.5, ms=10, status="ok", attempt=1))

    calls = log.calls()
    try:
        calls.append(LlmCall(step="narrate", model="m1", tokens_in=10, tokens_out=5, cost_usd=0.1, ms=1, status="ok", attempt=1))  # type: ignore[attr-defined]
    except AttributeError:
        pass
    else:
        raise AssertionError("tuple should not allow append")

    try:
        calls[0] = LlmCall(step="narrate", model="m1", tokens_in=10, tokens_out=5, cost_usd=0.1, ms=1, status="ok", attempt=1)  # type: ignore[index]
    except TypeError:
        pass
    else:
        raise AssertionError("tuple should not allow item assignment")

    record = calls[0]
    try:
        record.tokens_in = 999  # type: ignore[attr-defined]
    except dataclasses.FrozenInstanceError:
        pass
    else:
        raise AssertionError("frozen dataclass should not allow field assignment")
