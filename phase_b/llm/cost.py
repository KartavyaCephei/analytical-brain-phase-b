"""LLM cost (Q6). A provider-reported cost (SDK total_cost_usd) wins; the price table in config is
the fallback for other adapters (placeholder values, owner to confirm).

Unknown model: with tokens > 0 it raises UnknownModelPrice (a false 0 would hide spend); with zero
tokens (fake adapter, no usage) the cost is truly 0.0. Config load already rejects configured models
without a price (config._check_prices)."""
from __future__ import annotations

from typing import Any

from phase_b import config
from phase_b.llm.base import LLMError


class UnknownModelPrice(ValueError):
    pass


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    if not tokens_in and not tokens_out:
        return 0.0
    price = config.MODEL_PRICES_USD_PER_MTOK.get(model)
    if price is None:
        raise UnknownModelPrice(f"no price for model {model!r} in config.MODEL_PRICES_USD_PER_MTOK")
    return (tokens_in * price.input + tokens_out * price.output) / 1_000_000


class CountingLLM:
    """Wraps an LLM and sums tokens and cost of every call (retries included), also of a failed one that reports them."""
    def __init__(self, llm: Any) -> None:
        self._llm = llm
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost_usd = 0.0

    @property
    def llm_adapter(self) -> str:
        return getattr(self._llm, "llm_adapter", "")

    async def run(self, **kw):
        try:
            res = await self._llm.run(**kw)
        except LLMError as e:
            if e.result is not None:
                self._add(e.result, kw)
            raise
        self._add(res, kw)
        return res

    def _add(self, res, kw: dict) -> None:
        t_in, t_out = res.input_tokens or 0, res.output_tokens or 0
        self.tokens_in += t_in
        self.tokens_out += t_out
        if getattr(res, "reported_cost_usd", None) is not None:
            self.cost_usd += res.reported_cost_usd      # provider-reported (SDK); no table needed
        else:
            self.cost_usd += cost_usd(kw.get("model") or res.llm_model, t_in, t_out)
