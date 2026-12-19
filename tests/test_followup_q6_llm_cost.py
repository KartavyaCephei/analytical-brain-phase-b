"""Follow-up Q6: per-model LLM price table, so cost_usd is computed and never hard-coded.
No database, no network. Synthetic names only."""
from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from phase_b import config
from phase_b.flow import b12_narrate
from phase_b.llm import cost as costmod
from phase_b.llm.base import LLMResult


class _Out(BaseModel):
    narrative: str = "ok"
    headline: str = ""
    summary: str = "sum"


def test_price_table_covers_every_configured_model():
    ids = {config.MODEL_B4_PLAN, config.MODEL_B11_WHY, config.MODEL_B12_NARRATE,
           config.MODEL_TURN_SUMMARY}
    if config.MODEL_ESCALATION:
        ids.add(config.MODEL_ESCALATION)
    for m in ids:
        p = config.MODEL_PRICES_USD_PER_MTOK[m]
        assert p.input > 0 and p.output > 0


def test_cost_is_computed_from_the_table(monkeypatch):
    monkeypatch.setitem(config.MODEL_PRICES_USD_PER_MTOK, "m-test",
                        config.ModelPrice(input=2.0, output=10.0))
    assert costmod.cost_usd("m-test", 1_000_000, 500_000) == pytest.approx(7.0)
    assert costmod.cost_usd("m-test", 0, 0) == 0.0


def test_unknown_model_with_tokens_raises():
    with pytest.raises(costmod.UnknownModelPrice):
        costmod.cost_usd("no-such-model", 10, 5)


def test_unknown_model_with_zero_tokens_is_zero():
    assert costmod.cost_usd("no-such-model", 0, 0) == 0.0


def test_config_load_rejects_a_configured_model_without_price(monkeypatch):
    # no module reload: a reload would leave other modules holding stale LIMITS / Limits objects
    monkeypatch.setattr(config, "MODEL_B12_NARRATE", "model-without-price")
    with pytest.raises(RuntimeError, match="MODEL_B12_NARRATE=model-without-price"):
        config._check_prices()


def test_llm_result_cost_property(monkeypatch):
    r = LLMResult(output=_Out(), input_tokens=1_000_000, output_tokens=1_000_000,
                  llm_model=config.MODEL_B4_PLAN)
    p = config.MODEL_PRICES_USD_PER_MTOK[config.MODEL_B4_PLAN]
    assert r.cost_usd == pytest.approx(p.input + p.output)
    assert LLMResult(output=_Out()).cost_usd == 0.0   # tokens unknown (fake adapter)


class _UsageLLM:
    llm_adapter = "fake"

    def __init__(self, n_in, n_out):
        self.n_in, self.n_out, self.models = n_in, n_out, []

    async def run(self, **kw):
        self.models.append(kw["model"])
        return LLMResult(output=_Out(narrative="ok", headline="", summary="sum"),
                         input_tokens=self.n_in, output_tokens=self.n_out, llm_model=kw["model"])


def test_counting_llm_sums_tokens_and_cost():
    llm = costmod.CountingLLM(_UsageLLM(1_000_000, 0))
    asyncio.run(llm.run(model=config.MODEL_B12_NARRATE))
    asyncio.run(llm.run(model=config.MODEL_B12_NARRATE))
    p = config.MODEL_PRICES_USD_PER_MTOK[config.MODEL_B12_NARRATE]
    assert llm.tokens_in == 2_000_000
    assert llm.cost_usd == pytest.approx(2 * p.input)


def test_summarize_turn_reports_cost():
    heads = [type("H", (), {"verified": True, "text": f"h{i}", "runs": []})() for i in range(2)]
    llm = _UsageLLM(1_000_000, 1_000_000)
    res = asyncio.run(b12_narrate.summarize_turn(
        heads, None, llm, lambda t, r: type("C", (), {"ok": True})()))
    p = config.MODEL_PRICES_USD_PER_MTOK[config.MODEL_TURN_SUMMARY]
    assert res.tokens_in == 1_000_000 and res.tokens_out == 1_000_000
    assert res.cost_usd == pytest.approx(p.input + p.output)


def test_narrate_result_has_usage_fields():
    r = b12_narrate.NarrateResult(None, None, None)
    assert (r.tokens_in, r.tokens_out, r.cost_usd) == (0, 0, 0.0)
