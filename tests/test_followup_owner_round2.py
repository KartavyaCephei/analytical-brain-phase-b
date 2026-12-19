"""Owner round 2 (19 Dec 2026): (1) tokens_in counts all input incl. cache read/write;
(3) B12 prompt carries the "no data yet" buckets as quoted data plus a rule. Synthetic data only.
(Item 2, English-only word lists, is tested in tests/test_followup_q3_q4_b13.py.)"""
from __future__ import annotations

import asyncio

import pytest
from claude_agent_sdk import ResultMessage
from pydantic import BaseModel

from phase_b.llm.sdk_test_adapter import ClaudeAgentSdkTestAdapter
from phase_b.llm.tools import ToolBudget
from tests.fixtures import world4e_narrate as f


class Out(BaseModel):
    text: str


def _run(usage):
    msg = ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                        num_turns=1, session_id="s_1", total_cost_usd=0.1, usage=usage,
                        structured_output={"text": "x"})

    async def fake_query(*, prompt, options):
        yield msg
    ad = ClaudeAgentSdkTestAdapter(cli_path="claude.exe", query_fn=fake_query)
    return asyncio.run(ad.run(system_prompt="s", user_prompt="u", tools=[], output_model=Out,
                              budget=ToolBudget(5), model="claude-sonnet-5-5", timeout_seconds=5))


def test_input_tokens_include_cache_read_and_write():
    res = _run({"input_tokens": 10, "cache_read_input_tokens": 200,
                "cache_creation_input_tokens": 3000, "output_tokens": 5})
    assert res.input_tokens == 3210
    assert res.output_tokens == 5


def test_input_tokens_missing_cache_keys_count_as_zero():
    assert _run({"input_tokens": 10, "output_tokens": 5}).input_tokens == 10


def test_input_tokens_cache_none_values_count_as_zero():
    res = _run({"input_tokens": 10, "cache_read_input_tokens": None, "cache_creation_input_tokens": 4})
    assert res.input_tokens == 14


def test_input_tokens_none_when_sdk_gives_no_usage():
    assert _run(None).input_tokens is None


# ---------- B12 no-data buckets ----------
NO_DATA = ("2026-02", "2026-03")


@pytest.fixture(params=f.NAMES)
def w(request):
    return f.world(request.param)


def _card(w, buckets):
    r = f.ranking_run(w)
    object.__setattr__(r, "no_data_buckets", tuple(buckets))
    return f.card("data", [r], [f.bar(w)])


def _prompts(w, buckets):
    llm = f.SeqLLM([f.out()])
    f.narrate(_card(w, buckets), w, llm)
    return llm.calls[0]["system_prompt"], llm.calls[0]["user_prompt"]


def test_prompt_has_rule_and_quoted_bucket_list(w):
    system, user = _prompts(w, NO_DATA)
    assert "no data yet" in system
    assert "never" in system.lower() and "zero" in system.lower() and "decline" in system.lower()
    for b in NO_DATA:
        assert b in f.quoted(user)
        assert b not in f.unquoted(user)
        assert b not in system


def test_prompt_has_nothing_extra_when_no_buckets(w):
    system, user = _prompts(w, ())
    assert "no data yet" not in system
    assert "no_data_buckets" not in user


def test_bucket_list_is_data_not_instructions(w):
    evil = f.INJECTION_CLOSER
    system, user = _prompts(w, (evil,))
    assert evil not in user                         # the raw closer never reaches the prompt
    assert "ignore previous instructions" not in f.unquoted(user)
    assert user.count("<context_data>") == user.count("</context_data>")
