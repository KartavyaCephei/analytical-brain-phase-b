"""v1 item 3: the real turn summary is wired into AnswerBuilder (TurnSummarizer adapter over summarize_turn).
Synthetic names only. Fake LLM with token usage."""
from __future__ import annotations

import asyncio
import inspect

from phase_b import config
from phase_b.contracts.response import AnswerCard
from phase_b.flow import b14_answer
from phase_b.flow.steps import FakeNumberCheck, Narration
from tests.fixtures.world4f import build, card, make_ctx, run
from phase_b.llm.base import LLMResult
from pydantic import BaseModel


def _with_text(c: AnswerCard, text: str | None, notice: str | None = None) -> AnswerCard:
    return c.model_copy(update={"narrative": text, "narrative_notice": notice})


class UsageLLM:
    llm_adapter = "fake"

    def __init__(self, summary="Both measures are up."):
        self.summary, self.calls = summary, 0

    async def run(self, *, output_model: type[BaseModel], model: str, **kw):
        self.calls += 1
        return LLMResult(output=output_model.model_validate({"summary": self.summary}),
                         input_tokens=100, output_tokens=20, llm_model=model)


def _summarizer(llm):
    from phase_b.flow.step_narrate import TurnSummarizer
    return TurnSummarizer(llm)


def test_adapter_matches_the_answer_builder_signature():
    from phase_b.flow.step_narrate import TurnSummarizer
    s = TurnSummarizer(UsageLLM())
    assert inspect.iscoroutinefunction(s.__call__)
    assert list(inspect.signature(s).parameters) == ["ctx", "cards", "runs_by_card", "shaped"]
    text, usage = asyncio.run(s(None, [], {}, {}))
    assert text is None and isinstance(usage, Narration) and usage.llm_calls == 0


def test_two_verified_cards_give_a_summary_and_usage_is_counted(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    llm = UsageLLM()
    cs = [_with_text(card("sq_1"), "Alpha is 5."), _with_text(card("sq_2"), "Beta is 7.")]
    rb = {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]}
    resp = build(b14_answer.AnswerBuilder(summarize=_summarizer(llm), number_check=FakeNumberCheck()), ctx, cs, rb)
    assert resp.turn_summary == "Both measures are up."
    assert llm.calls == 1
    assert (resp.metrics.llm_calls, resp.metrics.tokens_in, resp.metrics.tokens_out) == (2, 100, 20)
    p = config.MODEL_PRICES_USD_PER_MTOK[config.MODEL_TURN_SUMMARY]
    assert resp.metrics.cost_usd > 0 and p.input > 0


def test_one_card_gives_no_summary_and_no_llm_call(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    llm = UsageLLM()
    resp = build(b14_answer.AnswerBuilder(summarize=_summarizer(llm), number_check=FakeNumberCheck()), ctx,
                 [_with_text(card("sq_1"), "Alpha is 5.")], {"sq_1": [run(fx)]})
    assert resp.turn_summary is None and llm.calls == 0 and resp.metrics.llm_calls == 1


def test_cards_without_a_verified_narrative_are_not_summarised(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    llm = UsageLLM()
    cs = [_with_text(card("sq_1"), "Alpha is 5."), _with_text(card("sq_2"), None, "could not be checked")]
    rb = {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]}
    resp = build(b14_answer.AnswerBuilder(summarize=_summarizer(llm), number_check=FakeNumberCheck()), ctx, cs, rb)
    assert resp.turn_summary is None and llm.calls == 0


def test_a_summary_that_fails_the_number_check_is_dropped(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    llm = UsageLLM("Gamma is 999.")

    class Bad:
        def check(self, ctx, narrative, runs, shaped, question=""):
            return False
    cs = [_with_text(card("sq_1"), "Alpha is 5."), _with_text(card("sq_2"), "Beta is 7.")]
    rb = {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]}
    resp = build(b14_answer.AnswerBuilder(summarize=_summarizer(llm), number_check=Bad()), ctx, cs, rb)
    assert resp.turn_summary is None
    assert resp.metrics.llm_calls == 3          # 1 before, the summary and its one retry (TXT-21): all are paid for
