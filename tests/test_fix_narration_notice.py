"""Live finding (19 Dec 2026): Q1/Q3 cards were `ok` with no narrative AND no notice (silent drop). B12 rejected both
attempts and returned a notice, but the 4e adapter copied only the text into Narration, and turn._narrate set a
notice only on an exception. Rules now:
- a card that ends ok / partial never has neither a narrative nor a notice;
- the B12 notice and the reason of an empty narration reach the card and the trace (b12 / b13 spans).
No database, no Cube, no LLM call here."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.response import AnswerCard
from phase_b.flow import b12_narrate, turn
from phase_b.flow.steps import Narration
from phase_b.llm.base import LLMResult

RUN = asyncio.run


def _card(status: str = "ok", **kw) -> AnswerCard:
    base = dict(sub_question_id="sq1", question_span="q", route="data", status=status, narrative=None,
                narrative_notice=None, how_made=None, verdict_target_id="t:sq1")
    return AnswerCard(**{**base, **kw})


class _T:
    """The parts of turn._Turn that _narrate and the card function use."""
    def __init__(self, narration=None, check=True, narrate_raises=False):
        self.spans: list[tuple[str, dict]] = []
        self.narrations: list = []
        self.ctx, self.question = SimpleNamespace(tenant_id="t"), ""
        self.planned = {}

        async def narrate(ctx, card, runs, shaped, question=""):
            if narrate_raises:
                raise RuntimeError("boom")
            return narration

        self.deps = SimpleNamespace(narrate=SimpleNamespace(narrate=narrate),
                                    number_check=SimpleNamespace(check=lambda ctx, text, runs, shaped, question="": check))

    async def span(self, step, **kw):
        self.spans.append((step, kw))


def _steps(t: _T) -> dict:
    return {s: kw for s, kw in t.spans}


# ---------------------------------------------------------------- notice whenever the narrative is empty
@pytest.mark.parametrize("text", [None, "", "   "])
def test_an_empty_narration_gives_a_notice_never_a_silent_drop(text):
    t = _T(Narration(text=text, llm_calls=2))
    card = RUN(turn._narrate(t, _card(), [], {}))
    assert card.narrative is None and card.narrative_notice


def test_the_b12_notice_reaches_the_card():
    t = _T(Narration(text=None, llm_calls=2, notice="B12 says why", reason="check_failed_narrative"))
    card = RUN(turn._narrate(t, _card(), [], {}))
    assert card.narrative_notice == "B12 says why"


@pytest.mark.parametrize("status", ["empty", "ok"])
def test_an_existing_card_notice_is_never_overwritten(status):
    """B12 makes no call for an empty card; its own notice ('No data in this time range.') must stay."""
    t = _T(Narration(text=None, llm_calls=0))
    card = RUN(turn._narrate(t, _card(status, narrative_notice="No data in this time range."), [], {}))
    assert card.narrative_notice == "No data in this time range."


def test_an_empty_card_without_a_notice_gets_none_added():
    t = _T(Narration(text=None, llm_calls=0))
    card = RUN(turn._narrate(t, _card("empty"), [], {}))
    assert card.narrative_notice is None


def test_a_narrative_that_passes_has_no_notice():
    t = _T(Narration(text="All fine.", llm_calls=1))
    card = RUN(turn._narrate(t, _card(), [], {}))
    assert card.narrative == "All fine." and card.narrative_notice is None


def test_a_failed_number_check_gives_the_number_check_notice():
    t = _T(Narration(text="Value 5.", llm_calls=1), check=False)
    card = RUN(turn._narrate(t, _card(), [], {}))
    assert card.narrative is None and card.narrative_notice == turn.NOTICE_NUMBER_CHECK


def test_the_card_function_never_returns_an_ok_card_without_narrative_or_notice(monkeypatch):
    """Safety net for every route: an ok / partial card that reaches the end with neither gets the notice."""
    async def pipeline(t, sq, **kw):
        return _card("ok"), []
    monkeypatch.setattr(turn, "_card_pipeline", pipeline)
    sq = PlannedSubQuestion(sub_question_id="sq1", question_span="q", route="acknowledge", query_plans=[],
                            purposes=[])
    t = _T()
    card, _ = RUN(turn._card_fn(t)(sq, 0))
    assert card.narrative_notice and card.narrative is None
    assert "narrative_missing" in _steps(t)


@pytest.mark.parametrize("status", ["empty", "error", "not_covered", "policy_denied"])
def test_the_safety_net_does_not_touch_cards_that_are_not_ok(monkeypatch, status):
    async def pipeline(t, sq, **kw):
        return _card(status), []
    monkeypatch.setattr(turn, "_card_pipeline", pipeline)
    sq = PlannedSubQuestion(sub_question_id="sq1", question_span="q", route="acknowledge", query_plans=[],
                            purposes=[])
    card, _ = RUN(turn._card_fn(_T())(sq, 0))
    assert card.narrative_notice is None


# ---------------------------------------------------------------- b12 / b13 spans
def test_b12_and_b13_spans_are_written_with_status_error_code_and_ms():
    t = _T(Narration(text=None, llm_calls=2, notice="n", reason="too_long"))
    RUN(turn._narrate(t, _card(), [], {}))
    s = _steps(t)
    assert s["b12"]["status"] == "no_text" and s["b12"]["error_code"] == "too_long"
    assert isinstance(s["b12"]["ms"], int) and s["b12"]["llm_calls"] == 2 and s["b12"]["sub_question_id"] == "sq1"
    assert s["b13"]["status"] == "skipped"


def test_b13_span_says_pass_or_fail():
    t = _T(Narration(text="x", llm_calls=1), check=False)
    RUN(turn._narrate(t, _card(), [], {}))
    assert _steps(t)["b13"]["status"] == "fail" and _steps(t)["b12"]["status"] == "ok"
    t = _T(Narration(text="x", llm_calls=1), check=True)
    RUN(turn._narrate(t, _card(), [], {}))
    assert _steps(t)["b13"]["status"] == "pass"


def test_a_raising_narrate_step_gives_an_error_span_and_the_notice():
    t = _T(narrate_raises=True)
    card = RUN(turn._narrate(t, _card(), [], {}))
    assert card.narrative_notice == turn.NOTICE_NARRATIVE_FAILED
    assert _steps(t)["b12"]["status"] == "error" and _steps(t)["b12"]["error"] == "RuntimeError"


# ---------------------------------------------------------------- B12 says why it gave no text
class _FakeLLM:
    def __init__(self, narrative, headline="h"):
        self.narrative, self.headline = narrative, headline

    async def run(self, **kw):
        return LLMResult(output=b12_narrate.NarrateOutput(narrative=self.narrative, headline=self.headline))


@pytest.fixture(autouse=True)
def _plain_prompt(monkeypatch):
    """B12's prompt builder needs real shaped runs; these tests are about the attempt loop only."""
    monkeypatch.setattr(b12_narrate, "_user_prompt", lambda card, ctx, runs, limits: "u")
    monkeypatch.setattr(b12_narrate, "_follow_ups", lambda ids, ctx: [])


def _like():
    return SimpleNamespace(kind="data", runs=[SimpleNamespace(narrate=True)], visuals=[], definitions={})


def test_b12_reports_too_long():
    res = RUN(b12_narrate.narrate_card(_like(), SimpleNamespace(), _FakeLLM("word " * 2000),
                                       lambda text, srcs: SimpleNamespace(ok=True)))
    assert res.narrative is None and res.narrative_notice and res.reason == "too_long"


def test_b12_reports_a_failed_number_check_on_the_narrative_and_on_the_headline():
    res = RUN(b12_narrate.narrate_card(_like(), SimpleNamespace(), _FakeLLM("short"),
                                       lambda text, srcs: SimpleNamespace(ok=False)))
    assert res.reason == "check_failed_narrative"
    res = RUN(b12_narrate.narrate_card(_like(), SimpleNamespace(), _FakeLLM("short", "head"),
                                       lambda text, srcs: SimpleNamespace(ok=text != "head")))
    assert res.reason == "check_failed_headline"


def test_b12_reason_is_none_when_it_succeeds():
    res = RUN(b12_narrate.narrate_card(_like(), SimpleNamespace(), _FakeLLM("short"),
                                       lambda text, srcs: SimpleNamespace(ok=True)))
    assert res.narrative == "short" and res.reason is None
