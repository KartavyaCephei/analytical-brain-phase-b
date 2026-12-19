"""4e adapters: B12Narrate (NarrateStep) and B13NumberCheck (NumberCheckStep) over narrate_card and check_card.
Thin glue only. Rows stay in memory: nothing here logs rows or narrative text. Synthetic names only (spec 0.1)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from phase_b.config import LIMITS, Limits
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow.b12_narrate import narrate_card
from phase_b.flow.b10_shape import split_derived_key
from phase_b.flow.b13_check import check_card
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.steps import Narration, ShapedRun
from phase_b.index import policy

# AnswerCard.route -> the kind word narrate_card knows (spec 7.6)
_KIND = {"acknowledge": "acknowledgment"}


def _sources(runs: Iterable[QueryRun], shaped: Mapping[str, ShapedRun]) -> list[ShapedRun]:
    return [shaped[r.run_id] for r in runs if r.run_id in shaped]


class _CountingLLM:
    """Wraps an LLM and sums the token usage of every call that returned (retries included)."""
    def __init__(self, llm: Any) -> None:
        self._llm = llm
        self.tokens_in = 0
        self.tokens_out = 0

    @property
    def llm_adapter(self) -> str:
        return getattr(self._llm, "llm_adapter", "")

    async def run(self, **kw):
        res = await self._llm.run(**kw)
        self.tokens_in += res.input_tokens or 0
        self.tokens_out += res.output_tokens or 0
        return res


_PCT_OPS = {"pct_diff", "ratio"}            # calc.py: pct_diff is "pct"; ratio of equal units is "pct"
_MEASURE_UNIT_OPS = {"diff", "abs_diff", "sum"}  # calc.py: these keep the unit of side a


def _derived_units(sources: list[ShapedRun]) -> dict[str, str]:
    """Unit symbol per derived key, so a backed '5%' is not rejected for a missing unit (spec 9.3)."""
    units: dict[str, str] = {}
    for s in sources:
        for key in s.run.derived_metrics:
            op, _ = split_derived_key(key)
            if op in _PCT_OPS:
                units[key] = "pct"
            elif op in _MEASURE_UNIT_OPS and s.unit:
                units[key] = s.unit
    return units


def _locale_of(ctx: LoadedContext) -> LocaleConfig:
    """The tenant locale of the turn (S1 manifest). No default: a missing context is an error, never en_US."""
    return policy.get_model(ctx.manifest).tenant.locale


def _check_text(text: str, sources: list[ShapedRun], locale: LocaleConfig) -> bool:
    return check_card(text, sources, locale=locale, units=_derived_units(sources)).ok


class B13NumberCheck:
    """NumberCheckStep. Numbers are parsed with the tenant locale of `ctx` (owner Q1, 19 Dec 2026)."""

    def check(self, ctx: LoadedContext, narrative: str | None, runs: list[QueryRun],
              shaped: Mapping[str, ShapedRun]) -> bool:
        if narrative is None:
            return True
        return _check_text(narrative, _sources(runs, shaped), _locale_of(ctx))


class B12Narrate:
    """NarrateStep. Headline and follow-ups are dropped here: Narration carries only text and usage."""
    def __init__(self, llm: Any, *, limits: Limits = LIMITS) -> None:
        self._llm = llm
        self._limits = limits

    async def narrate(self, ctx: LoadedContext, card: AnswerCard, runs: list[QueryRun],
                      shaped: Mapping[str, ShapedRun]) -> Narration:
        locale = _locale_of(ctx)
        kind = "empty" if card.status == "empty" else _KIND.get(card.route, card.route)
        like = SimpleNamespace(kind=kind, runs=_sources(runs, shaped),
                               visuals=list(card.kpi_cards) + list(card.charts), definitions={})
        llm = _CountingLLM(self._llm)
        res = await narrate_card(like, ctx, llm, lambda text, srcs: SimpleNamespace(
            ok=_check_text(text, list(srcs), locale)), limits=self._limits)
        return Narration(text=res.narrative, llm_calls=res.llm_calls, tokens_in=llm.tokens_in,
                         tokens_out=llm.tokens_out, cost_usd=0.0)
