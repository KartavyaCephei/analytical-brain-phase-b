"""Follow-up Q6b: for llm_adapter claude_agent_sdk_test the SDK's own total_cost_usd is the cost
(real, includes cache tokens). The price table is only the fallback. No database, no network."""
from __future__ import annotations

import asyncio

import pytest
from claude_agent_sdk import ResultMessage
from pydantic import BaseModel

from phase_b.llm import cost as costmod
from phase_b.llm.base import LLMResult
from phase_b.llm.sdk_test_adapter import ClaudeAgentSdkTestAdapter
from phase_b.llm.tools import ToolBudget


class Out(BaseModel):
    text: str


def _result(cost, usage=None):
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                         num_turns=1, session_id="s_1", total_cost_usd=cost, usage=usage,
                         structured_output={"text": "x"})


def _run(msg, model="claude-sonnet-5-5"):
    async def fake_query(*, prompt, options):
        yield msg
    ad = ClaudeAgentSdkTestAdapter(cli_path="claude.exe", query_fn=fake_query)
    return asyncio.run(ad.run(system_prompt="s", user_prompt="u", tools=[], output_model=Out,
                              budget=ToolBudget(5), model=model, timeout_seconds=5))


def test_sdk_adapter_carries_reported_cost():
    res = _run(_result(0.1234, {"input_tokens": 10, "output_tokens": 5}))
    assert res.reported_cost_usd == pytest.approx(0.1234)
    assert res.cost_usd == pytest.approx(0.1234)     # not the table value


def test_sdk_cost_none_falls_back_to_table():
    res = _run(_result(None, {"input_tokens": 1_000_000, "output_tokens": 0}))
    assert res.reported_cost_usd is None
    assert res.cost_usd == pytest.approx(3.0)        # placeholder table price for the model


def test_sdk_cost_with_unknown_model_does_not_raise():
    res = _run(_result(0.5, {"input_tokens": 10, "output_tokens": 5}), model="model_x")
    assert res.cost_usd == pytest.approx(0.5)


def test_reported_zero_is_used_not_table():
    r = LLMResult(output=Out(text="x"), input_tokens=100, output_tokens=100,
                  llm_model="claude-sonnet-5-5", reported_cost_usd=0.0)
    assert r.cost_usd == 0.0


def test_counting_llm_sums_reported_cost():
    class Fake:
        llm_adapter = "claude_agent_sdk_test"
        async def run(self, **kw):
            return LLMResult(output=Out(text="x"), input_tokens=10, output_tokens=5,
                             llm_model="model_unpriced", reported_cost_usd=0.25)
    c = costmod.CountingLLM(Fake())
    asyncio.run(c.run(model="model_unpriced"))
    asyncio.run(c.run(model="model_unpriced"))
    assert c.cost_usd == pytest.approx(0.5)
    assert c.tokens_in == 20
