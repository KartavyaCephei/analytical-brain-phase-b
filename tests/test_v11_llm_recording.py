"""Tests for phase_b/llm/recording.py: one record for every LLM call (v1.1 LOG-1, LOG-2, LOG-5)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from phase_b.llm.base import LLMError, LLMResult
from phase_b.flow import turn
from phase_b.llm.cost import CountingLLM
from phase_b.llm.recording import TURN_LOG, RecordingLLM, recorded
from phase_b.llm.usage import UsageLog
from phase_b.trace.spans import clean_fields


class FakeLLM:
    """A minimal fake LLM adapter for testing RecordingLLM."""

    def __init__(self, *outcomes):
        self._outcomes = list(outcomes)
        self._call_count = 0

    @property
    def llm_adapter(self) -> str:
        return "fake-adapter"

    async def run(self, **kw) -> LLMResult:
        self._call_count += 1
        if self._call_count <= len(self._outcomes):
            outcome = self._outcomes[self._call_count - 1]
        else:
            outcome = self._outcomes[-1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _make_result(
    tokens_in: int | None = 100,
    tokens_out: int | None = 50,
    reported_cost_usd: float | None = None,
    llm_model: str = "claude-sonnet-5-5",
) -> LLMResult:
    return LLMResult(
        output={},
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        llm_model=llm_model,
        reported_cost_usd=reported_cost_usd,
    )


# ---------------------------------------------------------------------------
# 1. success: all fields are right, and the returned object is the same object
# ---------------------------------------------------------------------------
def test_success_all_fields_right() -> None:
    log = UsageLog()
    llm = FakeLLM(_make_result())
    wrapped = RecordingLLM(llm, step="plan", log=log)

    result = asyncio.run(
        wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="claude-sonnet-5-5",
            timeout_seconds=30,
        )
    )

    # Same object returned
    assert result is llm._outcomes[0]

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.step == "plan"
    assert c.model == "claude-sonnet-5-5"
    assert c.tokens_in == 100
    assert c.tokens_out == 50
    assert c.ms >= 0
    assert c.status == "ok"
    assert c.attempt == 1


# ---------------------------------------------------------------------------
# 2. provider cost wins over the price table; a provider cost of 0.0 stays 0.0
# ---------------------------------------------------------------------------
def test_provider_cost_wins() -> None:
    log = UsageLog()
    llm = FakeLLM(_make_result(reported_cost_usd=0.0))
    wrapped = RecordingLLM(llm, step="plan", log=log)

    asyncio.run(
        wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="claude-sonnet-5-5",
            timeout_seconds=30,
        )
    )

    calls = log.calls()
    assert len(calls) == 1
    assert calls[0].cost_usd == 0.0


# ---------------------------------------------------------------------------
# 3. no provider cost: the value equals cost_usd(...) from config
# ---------------------------------------------------------------------------
def test_no_provider_cost_uses_price_table() -> None:
    log = UsageLog()
    llm = FakeLLM(_make_result(reported_cost_usd=None))
    wrapped = RecordingLLM(llm, step="plan", log=log)

    asyncio.run(
        wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="claude-sonnet-5-5",
            timeout_seconds=30,
        )
    )

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.cost_usd is not None
    assert c.cost_usd > 0


# ---------------------------------------------------------------------------
# 4. unknown model: the cost is None and the result is still returned
# ---------------------------------------------------------------------------
def test_unknown_model_cost_none() -> None:
    log = UsageLog()
    llm = FakeLLM(_make_result(llm_model="unknown-model-xyz"))
    wrapped = RecordingLLM(llm, step="plan", log=log)

    result = asyncio.run(
        wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="unknown-model-xyz",
            timeout_seconds=30,
        )
    )

    assert result is not None
    calls = log.calls()
    assert len(calls) == 1
    assert calls[0].cost_usd is None


# ---------------------------------------------------------------------------
# 5. tokens None stay None
# ---------------------------------------------------------------------------
def test_tokens_none_stay_none() -> None:
    log = UsageLog()
    llm = FakeLLM(_make_result(tokens_in=None, tokens_out=None))
    wrapped = RecordingLLM(llm, step="plan", log=log)

    asyncio.run(
        wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="claude-sonnet-5-5",
            timeout_seconds=30,
        )
    )

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.tokens_in is None
    assert c.tokens_out is None
    assert c.cost_usd is None
    assert log.unknown() == 1


# ---------------------------------------------------------------------------
# LLMError without a result: one record with the error code and None values;
# the error is raised again
# ---------------------------------------------------------------------------
def test_llm_error_without_result() -> None:
    log = UsageLog()
    err = LLMError(code="timeout", detail="slow")
    llm = FakeLLM(err)
    wrapped = RecordingLLM(llm, step="plan", log=log)

    try:
        asyncio.run(
            wrapped.run(
                system_prompt="sys",
                user_prompt="user",
                tools=[],
                output_model=dict,
                budget=None,
                model="claude-sonnet-5-5",
                timeout_seconds=30,
            )
        )
    except LLMError as e:
        assert e.code == "timeout"
    else:
        raise AssertionError("expected LLMError to be raised")

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.status == "timeout"
    assert c.tokens_in is None
    assert c.tokens_out is None
    assert c.cost_usd is None


# ---------------------------------------------------------------------------
# LLMError with a result: tokens and cost are recorded
# ---------------------------------------------------------------------------
def test_llm_error_with_result() -> None:
    log = UsageLog()
    err = LLMError(code="timeout", detail="slow")
    err.result = _make_result(tokens_in=200, tokens_out=100, reported_cost_usd=1.5)
    llm = FakeLLM(err)
    wrapped = RecordingLLM(llm, step="plan", log=log)

    try:
        asyncio.run(
            wrapped.run(
                system_prompt="sys",
                user_prompt="user",
                tools=[],
                output_model=dict,
                budget=None,
                model="claude-sonnet-5-5",
                timeout_seconds=30,
            )
        )
    except LLMError as e:
        assert e.code == "timeout"
    else:
        raise AssertionError("expected LLMError to be raised")

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.status == "timeout"
    assert c.tokens_in == 200
    assert c.tokens_out == 100
    assert c.cost_usd == 1.5


# ---------------------------------------------------------------------------
# another exception: one record, raised again
# ---------------------------------------------------------------------------
def test_another_exception_raised_again() -> None:
    log = UsageLog()
    llm = FakeLLM(RuntimeError("boom"))
    wrapped = RecordingLLM(llm, step="plan", log=log)

    try:
        asyncio.run(
            wrapped.run(
                system_prompt="sys",
                user_prompt="user",
                tools=[],
                output_model=dict,
                budget=None,
                model="claude-sonnet-5-5",
                timeout_seconds=30,
            )
        )
    except RuntimeError as e:
        assert str(e) == "boom"
    else:
        raise AssertionError("expected RuntimeError to be raised")

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.status == "adapter_error"
    assert c.tokens_in is None
    assert c.tokens_out is None
    assert c.cost_usd is None


# ---------------------------------------------------------------------------
# CancelledError: one record, raised again
# ---------------------------------------------------------------------------
def test_cancelled_error_raised_again() -> None:
    log = UsageLog()
    llm = FakeLLM(asyncio.CancelledError())
    wrapped = RecordingLLM(llm, step="plan", log=log)

    try:
        asyncio.run(
            wrapped.run(
                system_prompt="sys",
                user_prompt="user",
                tools=[],
                output_model=dict,
                budget=None,
                model="claude-sonnet-5-5",
                timeout_seconds=30,
            )
        )
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("expected CancelledError to be raised")

    calls = log.calls()
    assert len(calls) == 1
    c = calls[0]
    assert c.status == "cancelled"
    assert c.tokens_in is None
    assert c.tokens_out is None
    assert c.cost_usd is None


# ---------------------------------------------------------------------------
# two failed calls and one good call give attempts 1, 2, 3
# ---------------------------------------------------------------------------
def test_attempt_numbers_on_failed_then_good() -> None:
    log = UsageLog()
    err = LLMError(code="timeout", detail="slow")
    llm = FakeLLM(err, err, _make_result())
    wrapped = RecordingLLM(llm, step="plan", log=log)

    # First two calls fail
    for _ in range(2):
        try:
            asyncio.run(
                wrapped.run(
                    system_prompt="sys",
                    user_prompt="user",
                    tools=[],
                    output_model=dict,
                    budget=None,
                    model="claude-sonnet-5-5",
                    timeout_seconds=30,
                )
            )
        except LLMError:
            pass

    # Third call succeeds
    asyncio.run(
        wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="claude-sonnet-5-5",
            timeout_seconds=30,
        )
    )

    calls = log.calls()
    assert len(calls) == 3
    assert calls[0].attempt == 1
    assert calls[1].attempt == 2
    assert calls[2].attempt == 3


# ---------------------------------------------------------------------------
# two calls at the same time (asyncio.gather) give two different attempt numbers
# ---------------------------------------------------------------------------
def test_concurrent_calls_different_attempts() -> None:
    log = UsageLog()
    llm = FakeLLM(_make_result())
    wrapped = RecordingLLM(llm, step="plan", log=log)

    async def one_call():
        return await wrapped.run(
            system_prompt="sys",
            user_prompt="user",
            tools=[],
            output_model=dict,
            budget=None,
            model="claude-sonnet-5-5",
            timeout_seconds=30,
        )

    async def run_both():
        return await asyncio.gather(one_call(), one_call())

    results = asyncio.run(run_both())

    assert len(results) == 2
    calls = log.calls()
    assert len(calls) == 2
    attempt_numbers = {c.attempt for c in calls}
    assert attempt_numbers == {1, 2}


def test_one_token_count_alone_gives_no_cost_and_no_error() -> None:
    log = UsageLog()
    asyncio.run(RecordingLLM(FakeLLM(_make_result(tokens_out=None)), "plan", log).run(model="claude-sonnet-5-5"))
    c, = log.calls()
    assert (c.tokens_in, c.tokens_out, c.cost_usd) == (100, None, None)


def test_the_steps_add_up_to_the_total_also_with_a_failed_call_and_every_field_reaches_the_trace() -> None:
    async def one_turn():
        log = UsageLog()
        TURN_LOG.set(log)
        error = LLMError("invalid_output", result=_make_result(10, 5, 0.25))
        counting = CountingLLM(recorded(FakeLLM(error, _make_result(20, 6, 0.5)), "narrate"))
        for _ in range(2):
            try:
                await counting.run(model="claude-sonnet-5-5")
            except LLMError:
                pass
        try:
            await recorded(FakeLLM(LLMError("timeout")), "summary").run(model="claude-sonnet-5-5")
        except LLMError:
            pass
        spans = []

        async def span(step, **kw):
            spans.append((step, kw))
        await turn._llm_spans(SimpleNamespace(span=span))
        return log, counting, spans

    log, counting, spans = asyncio.run(one_turn())
    assert log.totals() == (counting.tokens_in, counting.tokens_out, counting.cost_usd) == (30, 11, 0.75)
    assert [(step, kw["status"], kw["attempt"]) for step, kw in spans] == [
        ("llm_narrate", "error", 1), ("llm_narrate", "ok", 2), ("llm_summary", "error", 1)]
    assert spans[2][1]["usage_unknown"] and spans[2][1]["tokens_in"] is None            # unknown, not 0
    assert all(clean_fields(kw)[1] == [] for _, kw in spans)


def test_outside_a_turn_the_llm_stays_as_it_is() -> None:
    llm = FakeLLM()
    assert recorded(llm, "plan") is llm
