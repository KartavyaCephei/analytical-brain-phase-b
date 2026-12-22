"""4e adapters: B12Narrate (NarrateStep) and B13NumberCheck (NumberCheckStep) over narrate_card and check_card.
Thin glue only. Rows stay in memory: nothing here logs rows or narrative text. Synthetic names only (spec 0.1)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from phase_b.config import LIMITS, Limits
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow.b12_narrate import narrate_card, summarize_turn
from phase_b.llm.cost import CountingLLM
from phase_b.flow.b10_shape import split_derived_key
from phase_b.flow.b13_check import CheckResult, check_card, check_text
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.facts import build_facts
from phase_b.flow.name_guard import protected_names, raw_names
from phase_b.flow.steps import Narration, ShapedRun
from phase_b.index import policy

# AnswerCard.route -> the kind word narrate_card knows (spec 7.6)
_KIND = {"acknowledge": "acknowledgment"}


def _sources(runs: Iterable[QueryRun], shaped: Mapping[str, ShapedRun]) -> list[ShapedRun]:
    return [shaped[r.run_id] for r in runs if r.run_id in shaped]


_PCT_OPS = {"pct_diff", "ratio"}            # calc.py: pct_diff is "pct"; ratio of equal units is "pct"
_MEASURE_UNIT_OPS = {"diff", "abs_diff", "sum"}  # calc.py: these keep the unit of side a


def _derived_units(sources: list[ShapedRun]) -> dict[str, str]:
    """Unit symbol per derived key, so a backed '5%' is not rejected for a missing unit (spec 9.3)."""
    units: dict[str, str] = {}
    for s in sources:
        for key in [*s.run.derived_metrics, *(s.rows[0] if s.rows else ())]:     # a breakdown: a column per op
            op, _ = split_derived_key(key)
            if op in _PCT_OPS:
                units[key] = "pct"
            elif op in _MEASURE_UNIT_OPS and s.unit:
                units[key] = s.unit
    return units


def _locale_of(ctx: LoadedContext) -> LocaleConfig:
    """The tenant locale of the turn (S1 manifest). No default: a missing context is an error, never en_US."""
    return policy.get_model(ctx.manifest).tenant.locale


_NUMBER_REASONS = {"number_not_in_facts", "number_of_another_fact"}


def _check_result(text: str, sources: list[ShapedRun], ctx: LoadedContext) -> CheckResult:
    """The full B13 result (ok + failures): B12 logs the failure codes of a rejected attempt.

    A result with described columns is checked against its typed facts, also when it has none: then no number is right
    (for example two currencies). Results without columns (the steps of a "why" card) keep the check of v1.0. A text over
    both kinds (the turn summary) needs each sentence to pass one of the two."""
    locale = _locale_of(ctx)
    described = [s for s in sources if s.columns]
    if not described:
        return check_card(text, sources, locale=locale, units=_derived_units(sources))
    others = [s for s in sources if not s.columns and (s.rows or s.run.derived_metrics)]
    info = policy.get_model(ctx.manifest)
    facts, subjects = [], set()
    for card in dict.fromkeys(s.run.sub_question_id for s in described):        # the limit is per card
        facts += build_facts(info, [s for s in described if s.run.sub_question_id == card], limit=LIMITS.max_facts_per_card)
    for s in described:
        subjects |= {(c.name, str(row[c.key])) for c in s.columns if c.kind == "dimension" for row in s.rows
                     if row.get(c.key) is not None}
    # until the question itself reaches this step (Task 11), its Top N is read from the query plan
    top_n = {s.run.ir.rank.n for s in described if s.run.ir is not None and s.run.ir.rank is not None}
    result = check_text(text, facts, locale=locale, names=protected_names(info, described, "", ctx.user),
                        top_n=top_n, raw_names=raw_names(info), subjects=subjects)
    if not others or result.ok:
        return result
    units = _derived_units(others)
    # only a sentence whose number is not in the facts can be about the other kind
    right = {i for i in {f.sentence for f in result.failures if f.reason in _NUMBER_REASONS}
             if check_card(text[slice(*result.sentences[i])], others, locale=locale, units=units).ok}
    left = [f for f in result.failures if f.reason == "raw_name" or f.sentence not in right]
    return CheckResult(not left, left, result.sentences)


class B13NumberCheck:
    """NumberCheckStep. Numbers are parsed with the tenant locale of `ctx` (owner Q1, 19 Dec 2026)."""

    def check(self, ctx: LoadedContext, narrative: str | None, runs: list[QueryRun],
              shaped: Mapping[str, ShapedRun]) -> bool:
        if narrative is None:
            return True
        return _check_result(narrative, _sources(runs, shaped), ctx).ok


class TurnSummarizer:
    """AnswerBuilder(summarize=...): `(ctx, cards) -> (text, Narration)` over `summarize_turn`.

    The verified headlines are the cards' narratives: a card has a narrative only after B12 wrote it and B13
    passed it (otherwise it has a notice and no text). The summary is checked here only for length; the number
    check against the turn's runs is done by AnswerBuilder (it holds the runs and the shaped rows), which drops
    a failed summary. The call is counted in the returned Narration either way."""

    def __init__(self, llm: Any, *, limits: Limits = LIMITS) -> None:
        self._llm = llm
        self._limits = limits

    async def __call__(self, ctx: LoadedContext, cards: list[AnswerCard]) -> tuple[str | None, Narration]:
        heads = [SimpleNamespace(verified=True, text=c.narrative, runs=[]) for c in cards
                 if c.narrative and not c.narrative_notice]
        llm = CountingLLM(self._llm)
        res = await summarize_turn(heads, ctx, llm, lambda text, runs: SimpleNamespace(ok=True),
                                   limits=self._limits)
        return res.text, Narration(text=res.text, llm_calls=res.llm_calls, tokens_in=res.tokens_in,
                                   tokens_out=res.tokens_out, cost_usd=res.cost_usd)


class B12Narrate:
    """NarrateStep. Headline and follow-ups are dropped here: Narration carries only text and usage."""
    def __init__(self, llm: Any, *, limits: Limits = LIMITS) -> None:
        self._llm = llm
        self._limits = limits

    async def narrate(self, ctx: LoadedContext, card: AnswerCard, runs: list[QueryRun],
                      shaped: Mapping[str, ShapedRun]) -> Narration:
        kind = "empty" if card.status == "empty" else _KIND.get(card.route, card.route)
        like = SimpleNamespace(kind=kind, runs=_sources(runs, shaped),
                               visuals=list(card.kpi_cards) + list(card.charts), definitions={})
        llm = CountingLLM(self._llm)
        res = await narrate_card(like, ctx, llm, lambda text, srcs: _check_result(text, list(srcs), ctx),
                                 limits=self._limits)
        return Narration(text=res.narrative, llm_calls=res.llm_calls, tokens_in=llm.tokens_in,
                         tokens_out=llm.tokens_out, cost_usd=llm.cost_usd,
                         notice=res.narrative_notice, reason=res.reason)
