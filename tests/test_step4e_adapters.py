"""Step 4e adapters (phase_b/flow/step_narrate.py): B12Narrate and B13NumberCheck implement the NarrateStep and
NumberCheckStep Protocols over narrate_card and check_card. Fake LLM, no database, no network. Synthetic names only."""
from __future__ import annotations

import asyncio
import logging

from phase_b import config
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.flow.steps import Narration, NarrateStep, NumberCheckStep, ShapedRun
from types import SimpleNamespace

import pytest

from phase_b.contracts.s1_ext import LocaleConfig
from tests.fixtures import world4e_narrate as f


@pytest.fixture
def ctx_of(monkeypatch):
    """Q1 (owner 19 Dec 2026): check() takes the turn's ctx and uses the tenant locale of its manifest."""
    locales = {}
    real = _mod().policy.get_model

    def get_model(manifest):
        if isinstance(manifest, str) and manifest in locales:
            return SimpleNamespace(tenant=SimpleNamespace(locale=locales[manifest]))
        return real(manifest)

    monkeypatch.setattr(_mod().policy, "get_model", get_model)

    def make(babel_locale="en_US"):
        key = f"manifest_{babel_locale}"
        locales[key] = LocaleConfig(babel_locale=babel_locale)
        return SimpleNamespace(manifest=key)
    return make


def _mod():
    from phase_b.flow import step_narrate
    return step_narrate


def _card(route="data", status="ok", **kw):
    return AnswerCard(sub_question_id="card1", question_span="q", route=route, status=status, narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r1", **kw)


def _shaped(value, run_id="r1", unit=None):
    qr = QueryRun(run_id=run_id, sub_question_id="card1", purpose="headline_kpi", ir=None, sql=None, params=None,
                  statements=1, rows_meta=RowsMeta(row_count=1, truncated=False, grand_total=None),
                  shape="scalar", status="ok")
    return qr, ShapedRun(qr, [{"measure": value}], "", "Measure", unit, None)


class UsageLLM(f.SeqLLM):
    """SeqLLM that also reports token usage per call."""
    async def run(self, **kw):
        res = await super().run(**kw)
        res.input_tokens, res.output_tokens = 100, 20
        return res


def _narrate(step, w, card, runs, shaped):
    return asyncio.run(step.narrate(w.ctx, card, runs, shaped, ""))


def test_protocol_isinstance():
    m = _mod()
    assert isinstance(m.B12Narrate(f.SeqLLM([])), NarrateStep)
    assert isinstance(m.B13NumberCheck(), NumberCheckStep)


def test_no_llm_call_for_empty_card():
    w = f.world("alpha")
    llm = UsageLLM([f.out()])
    qr, sr = _shaped(1234.0)
    n = _narrate(_mod().B12Narrate(llm), w, _card(status="empty"), [qr], {"r1": sr})
    assert llm.calls == [] and n == Narration(text=None)


def test_data_card_reports_usage_and_text():
    w = f.world("alpha")
    llm = UsageLLM([f.out("Total is 1,234.", "Total is 1,234.")])
    qr, sr = _shaped(1234.0)
    n = _narrate(_mod().B12Narrate(llm), w, _card(), [qr], {"r1": sr})
    assert n.text == "Total is 1,234." and n.llm_calls == 1 and (n.tokens_in, n.tokens_out) == (100, 20)
    price = config.MODEL_PRICES_USD_PER_MTOK[config.MODEL_B12_NARRATE]   # Q6: computed, not 0.0
    assert n.cost_usd == pytest.approx((100 * price.input + 20 * price.output) / 1_000_000)


def test_retry_usage_is_counted():
    w = f.world("alpha")
    llm = UsageLLM([f.out("Total is 999.", "Total is 999."), f.out("Total is 1,234.", "Total is 1,234.")])
    qr, sr = _shaped(1234.0)
    n = _narrate(_mod().B12Narrate(llm), w, _card(), [qr], {"r1": sr})
    assert len(llm.calls) == 2
    assert n.text == "Total is 1,234." and n.llm_calls == 2 and (n.tokens_in, n.tokens_out) == (200, 40)


def test_failed_narrative_gives_none_text_but_usage():
    w = f.world("alpha")
    llm = UsageLLM([f.out("Total is 999.", "Total is 999.")])
    qr, sr = _shaped(1234.0)
    n = _narrate(_mod().B12Narrate(llm), w, _card(), [qr], {"r1": sr})
    assert n.text is None and n.llm_calls == 2 and n.tokens_in == 200


def test_check_true_for_none(ctx_of):
    qr, sr = _shaped(5.0)
    assert _mod().B13NumberCheck().check(ctx_of(), None, [qr], {"r1": sr}) is True


def test_check_backed_and_unbacked_number(ctx_of):
    qr, sr = _shaped(1234.0)
    chk = _mod().B13NumberCheck()
    assert chk.check(ctx_of(), "The value is 1,234.", [qr], {"r1": sr}) is True
    assert chk.check(ctx_of(), "The value is 4,321.", [qr], {"r1": sr}) is False


def test_check_ignores_runs_without_shaped_rows(ctx_of):
    qr, sr = _shaped(1234.0)
    other = qr.model_copy(update={"run_id": "r9"})
    assert _mod().B13NumberCheck().check(ctx_of(), "The value is 1,234.", [qr, other], {"r1": sr}) is True


def test_rows_never_in_log_records(caplog, ctx_of):
    w = f.world("alpha")
    llm = UsageLLM([f.out("Total is 987654.", "Total is 987654."), f.out("Total is 987654.", "Total is 987654.")])
    qr, sr = _shaped(1234.5678)
    with caplog.at_level(logging.DEBUG):
        _narrate(_mod().B12Narrate(llm), w, _card(), [qr], {"r1": sr})
        _mod().B13NumberCheck().check(ctx_of(), "Total is 987654.", [qr], {"r1": sr})
    assert "1234.5678" not in caplog.text and "987654" not in caplog.text


def _derived_shaped(value, unit="m"):
    qr = QueryRun(run_id="r1", sub_question_id="card1", purpose="headline_kpi", ir=None, sql=None, params=None,
                  statements=1, rows_meta=RowsMeta(row_count=1, truncated=False, grand_total=None),
                  shape="scalar", status="ok", derived_metrics={"pct_diff:measure": value},
                  derived_labels={})
    return qr, ShapedRun(qr, [{"measure": 200.0}], "", "Measure", unit, None)


def test_check_derived_pct_gets_pct_unit_and_row_unit_kept(ctx_of):
    qr, sr = _derived_shaped(0.05)
    chk = _mod().B13NumberCheck()
    assert chk.check(ctx_of(), "Up 5%.", [qr], {"r1": sr}) is True
    assert chk.check(ctx_of(), "Up 7%.", [qr], {"r1": sr}) is False
    assert chk.check(ctx_of(), "The value is 200 m.", [qr], {"r1": sr}) is True


def test_q1_check_uses_the_tenant_locale_from_ctx(ctx_of):
    """en_IN groups by lakh: "1,25,000" is 125000 there; the default locale would read it wrongly."""
    qr, sr = _shaped(125000.0)
    chk = _mod().B13NumberCheck()
    assert chk.check(ctx_of("en_IN"), "The value is 1,25,000.", [qr], {"r1": sr}) is True
    assert chk.check(ctx_of("en_IN"), "The value is 1,26,000.", [qr], {"r1": sr}) is False


def test_q1_de_tenant_decimal_comma_passes_the_final_check(ctx_of):
    qr, sr = _shaped(1234.5)
    chk = _mod().B13NumberCheck()
    assert chk.check(ctx_of("de_DE"), "Der Wert ist 1.234,5.", [qr], {"r1": sr}) is True
    assert chk.check(ctx_of("en_US"), "Der Wert ist 1.234,5.", [qr], {"r1": sr}) is False
