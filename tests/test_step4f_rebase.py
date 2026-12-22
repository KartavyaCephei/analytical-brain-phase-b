"""Step 4f after the 4d interface change: Babel formatting, the shaped rows reaching B14 (for the summary check
only, never stored), the duplicate-chart note, and the default-KPI pack in the B4 prompt."""
from __future__ import annotations

import asyncio
from datetime import date

import pytest
from babel.dates import format_date
from babel.numbers import format_decimal

from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow import b14_answer, b4_plan, disclosures as D, fmt, notes
from phase_b.flow.steps import FakeAnswer, Narration
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4d_visuals as v4d
from tests.fixtures.world4f import build, card, make_ctx, run

EN = LocaleConfig(babel_locale="en_US")
IN = LocaleConfig(babel_locale="en_IN", compact_scales=[(1e5, "L"), (1e7, "Cr")])


def test_numbers_follow_the_tenant_locale():
    assert fmt.number(1234567, EN) == format_decimal(1234567, locale="en_US") == "1,234,567"
    assert fmt.number(1234567, IN) == "12,34,567"


def test_compact_uses_the_models_own_scales_lakh_and_crore():
    assert fmt.compact(150_000, IN) == "1.5 L"
    assert fmt.compact(25_000_000, IN) == "2.5 Cr"
    assert fmt.compact(999, IN) == "999"
    assert fmt.compact(-150_000, IN) == "-1.5 L"


def test_iso_dates_in_a_text_become_local_dates_and_other_text_is_kept():
    out = fmt.localize_dates("2026-01-01 to 2026-03-31, id 2026-13-45", EN)
    assert out == f"{format_date(date(2026, 1, 1), format='medium', locale='en_US')} to " \
                  f"{format_date(date(2026, 3, 31), format='medium', locale='en_US')}, id 2026-13-45"


def test_an_unknown_locale_falls_back_without_raising():
    assert fmt.number(1234, LocaleConfig(babel_locale="xx_NOPE")) == "1,234"


def test_disclosure_numbers_and_dates_are_localized(fx, pb_db, monkeypatch):
    ctx = make_ctx(fx, pb_db)
    loc = b14_answer.policy.get_model(ctx.manifest).tenant.locale
    monkeypatch.setattr(b14_answer, "_repeated_rows", lambda info, ds: 1234)
    r = run(fx, labels={f"{D.NOTE}default_time_range": "2026-01-01 to 2026-03-31"})
    how = build(b14_answer.AnswerBuilder(), ctx, [card()], {"sq_1": [r]}).answers[0].how_made
    shown = " | ".join(D.shown(how))
    assert fmt.number(1234, loc) in shown and fmt.localize_dates("2026-01-01", loc) in shown
    assert "2026-01-01" not in shown


# ---------- the shaped rows reach B14, in memory, for the summary check
def test_the_summary_check_gets_the_shaped_rows(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    seen = {}

    class Spy:
        def check(self, ctx, narrative, runs, shaped, question=""):
            seen["keys"] = sorted(shaped)
            return True

    async def summ(ctx, cards, runs_by_card, shaped):
        return "S", Narration(text="S")
    cs = [card("sq_1"), card("sq_2")]
    rb = {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]}
    sh = {"r1": object(), "r2": object()}
    resp = asyncio.run(b14_answer.AnswerBuilder(summarize=summ, number_check=Spy()).build(
        ctx=ctx, turn_id="t1", trace_id="tr", cards=cs, runs_by_card=rb, overflow_clauses=[],
        metrics=build.__globals__["METRICS"], shaped=sh))
    assert seen["keys"] == ["r1", "r2"] and resp.turn_summary == "S"


def test_fake_answer_accepts_the_shaped_argument():
    import inspect
    assert "shaped" in inspect.signature(FakeAnswer.build).parameters


# ---------- the duplicate chart note (producer)
def test_duplicate_runs_are_counted_from_the_shaped_runs(fx):
    a = v4d.shaped(fx.name, "r1", "category_breakdown")
    b = v4d.shaped(fx.name, "r2", "category_breakdown")           # same shape, measure, dimension, time range
    c = v4d.shaped(fx.name, "r3", "scalar")
    assert notes.duplicate_note([a, b, c]) == {f"{D.NOTE}duplicate_chart": "1"}
    assert notes.duplicate_note([a, c]) == {}


# ---------- default KPI pack in the B4 prompt
def test_the_b4_prompt_carries_the_default_kpi_pack_and_no_sql(fx, pb_db):
    def mutate(doc):
        h.views(doc)[0]["ext"]["default_kpis"] = [w4.measure_id(fx)]
    ctx = make_ctx(fx, pb_db, mutate=mutate)
    ctx.session_turns.append({"cards": [{"sub_question_id": "sq_1", "irs": [],
                                         "runs": [{"run_id": "r1", "sql": "SELECT secret_sql", "params": ["p"]}]}]})
    from phase_b.contracts.pack import ContextPack
    prompt = b4_plan._user_prompt("How are we doing?", ContextPack(), ctx)
    assert w4.measure_id(fx) in prompt and "default_kpis" in prompt
    assert "secret_sql" not in prompt


def test_a_shaped_run_never_prints_its_rows():
    sr = v4d.shaped("alpha", "r1", "category_breakdown", rows=[{"d": "ROWSECRET_123", "m": 987654.0}])
    assert "ROWSECRET_123" not in repr(sr) and "987654" not in repr(sr)
