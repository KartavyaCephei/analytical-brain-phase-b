"""Step 4f locale for the UI (spec 16 amendment 12, option A): TurnResponse.locale is config only (filled by B14),
ui_b/render.py formats `data` with it, the Streamlit page draws it. Synthetic names and sentinel values only."""
from __future__ import annotations

from pathlib import Path

import pytest

from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow import b14_answer
from phase_b.flow.turn import _without_values
from tests.fixtures.world4f import build, card, make_ctx, run

S_TXT, S_NUM = "SENTINEL_VAL_7", 987654.321
EN = LocaleConfig()
IN = LocaleConfig(babel_locale="en_IN", compact_scales=[(1e5, "L"), (1e7, "Cr")], null_display_label="n/a")


# ---------- contract and B14 ----------
def test_locale_is_optional_and_defaults_to_none():
    assert TurnResponse.model_fields["locale"].default is None


def test_b14_fills_locale_from_the_tenant_config(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    resp = build(b14_answer.AnswerBuilder(), ctx, [card()], {"sq_1": [run(fx)]})
    want = b14_answer.policy.get_model(ctx.manifest).tenant.locale
    assert isinstance(resp.locale, LocaleConfig) and resp.locale == want


def _resp(locale=None):
    spec = VisualSpec(kind="bar_h", run_ids=["r1"], title="t", subtitle="s", measure="m_a", dimension="dim_a",
                      priority=1, data=VisualData(columns=["dim_a", "m_a"], rows=[[S_TXT, S_NUM]]))
    c = AnswerCard(sub_question_id="sq_1", question_span="", route="data", status="ok", narrative="n",
                   narrative_notice=None, how_made=None, verdict_target_id="t:sq_1", charts=[spec])
    return TurnResponse(turn_id="t", trace_id="tr", turn_summary=None, answers=[c], locale=locale,
                        metrics=TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                                            warehouse_statements=0, cache_hits=0, latency_ms=0, per_step_ms={}))


def test_locale_carries_no_row_value():
    r = _resp(IN)
    blob = repr(r.locale) + r.locale.model_dump_json()
    assert S_TXT not in blob and "987654" not in blob
    assert set(LocaleConfig.model_fields) == {"babel_locale", "decimal_places", "null_display_label",
                                              "remainder_label", "currency_symbol", "currency_placement",
                                              "negative_format", "compact_scales"}   # config fields only


def test_s4_copy_still_has_no_data_and_keeps_locale_config_only():
    kept = _without_values(_resp(IN))
    assert kept.answers[0].charts[0].data is None
    assert kept.locale == IN      # _without_values keeps only config; s4_session.save_turn stores no locale at all
    assert S_TXT not in kept.model_dump_json() and "987654" not in kept.model_dump_json()


def test_spans_do_not_allow_locale():
    from phase_b.api import spans
    assert not any("locale" in f for f in spans.ALLOWED_FIELDS)


# ---------- ui_b/render.py ----------
def _data(rows, cols=("dim_a", "m_a"), truncated=False):
    return VisualData(columns=list(cols), rows=rows, truncated=truncated)


def test_value_text_en_us_and_indian_scales():
    from ui_b import render
    assert render.value_text(1500, EN, compact=True) == "1.5 K"
    assert render.value_text(2_500_000, EN, compact=True) == "2.5 M"
    assert render.value_text(150000, IN, compact=True) == "1.5 L"
    assert render.value_text(25_000_000, IN, compact=True) == "2.5 Cr"
    assert render.value_text(1234567.5, EN) == "1,234,567.5"
    assert render.value_text(1234567, IN) == "12,34,567"


def test_value_text_none_text_bool_and_missing_locale():
    from ui_b import render
    assert render.value_text(None, IN) == "n/a"
    assert render.value_text(None, None) == ""
    assert render.value_text("abc", IN) == "abc"
    assert render.value_text(True, IN) == "True"
    assert render.value_text(1234.5, None, compact=True) == "1234.5"      # no locale: plain str, no Babel guess


def test_decimal_places_limit_floats():
    from ui_b import render
    assert render.value_text(1.23456, LocaleConfig(decimal_places=2)) == "1.23"


def test_table_frame_is_formatted_text_and_reports_truncation():
    from ui_b import render
    df, caption = render.table_frame(_data([["a", 1500.0], ["b", None]], truncated=True), IN)
    assert list(df.columns) == ["dim_a", "m_a"]
    assert df["m_a"].tolist() == ["1,500", "n/a"] and df["dim_a"].tolist() == ["a", "b"]
    assert caption == "Only the first 2 rows are shown"
    assert render.table_frame(_data([["a", 1]]), IN)[1] is None


def test_table_frame_without_locale_is_plain_text():
    from ui_b import render
    df, _ = render.table_frame(_data([["a", 1500.5]]), None)
    assert df["m_a"].tolist() == ["1500.5"]


def test_table_frame_none_data_gives_nothing():
    from ui_b import render
    assert render.table_frame(None, IN) is None
    assert render.chart_plan(VisualSpec(kind="line", run_ids=[], title="t", subtitle="", measure="m",
                                        priority=1, data=None), IN) is None


def _spec(kind, rows, cols=("dim_a", "m_a"), series=()):
    return VisualSpec(kind=kind, run_ids=["r1"], title="t", subtitle="s", measure="m_a", dimension=cols[0],
                      series=list(series), priority=1, data=_data(rows, cols))


def test_time_series_chart_uses_the_time_bucket_as_x():
    # review finding 1: time-series specs have dimension=None and data columns [TIME_KEY, measure...]
    from phase_b.flow.b10_shape import TIME_KEY
    from ui_b import render
    spec = VisualSpec(kind="line", run_ids=["r1"], title="t", subtitle="s", measure="m_a", dimension=None,
                      priority=1, data=_data([["2025-01-01", 1.0], ["2025-02-01", 2.0]], (TIME_KEY, "m_a")))
    p = render.chart_plan(spec, IN)
    assert p.x == TIME_KEY and p.y == ["m_a"]


def test_chart_with_no_value_column_is_not_drawn():
    # review finding 2: hidden measures removed, only the dimension left -> nothing to draw
    from ui_b import render
    assert render.chart_plan(_spec("bar_h", [["a"], ["b"]], ("dim_a",)), IN) is None


def test_chart_plan_keeps_raw_numbers_and_maps_columns():
    from ui_b import render
    p = render.chart_plan(_spec("bar_h", [["a", 150000.0], ["b", 250000.0]]), IN)
    assert p.kind == "bar_h" and p.x == "dim_a" and p.y == ["m_a"]
    assert p.frame["m_a"].tolist() == [150000.0, 250000.0]            # raw for the axis
    assert p.caption is None
    p2 = render.chart_plan(_spec("stacked_bar", [["a", 1, 2]], ("dim_a", "s1", "s2"), ("s1", "s2")), IN)
    assert p2.y == ["s1", "s2"]


def test_chart_plan_none_value_stays_none_and_truncation_caption():
    from ui_b import render
    s = _spec("line", [["a", 1.0], ["b", None]])
    s = s.model_copy(update={"data": s.data.model_copy(update={"truncated": True})})
    p = render.chart_plan(s, IN)
    assert p.frame["m_a"].isna().tolist() == [False, True]
    assert p.caption == "Only the first 2 rows are shown"


def test_kpi_text_is_compact_and_titled():
    from ui_b import render
    s = _spec("kpi_card", [[150000.0]], ("m_a",))
    assert render.kpi_text(s, IN) == ("t", "1.5 L")
    assert render.kpi_text(s.model_copy(update={"data": None}), IN) is None
    assert render.kpi_text(s, None) == ("t", "150000.0")
    empty = s.model_copy(update={"data": _data([[None]], ("m_a",))})
    assert render.kpi_text(empty, IN) == ("t", "n/a")


# ---------- Streamlit page ----------
def _turn_with_data():
    kpi = _spec("kpi_card", [[150000.0]], ("m_a",))
    line = _spec("line", [["2024-01", 100000.0], ["2024-02", 250000.0]])
    bar = _spec("bar_h", [["a", 1.0], ["b", 2.0]])
    donut = _spec("donut", [["a", 1.0], ["b", 2.0]])
    tab = TableSpec(run_id="r1", title="tb", columns=["dim_a", "m_a"], truncated=True, grand_total=None,
                    data=_data([["a", 1500.0]], truncated=True))
    c = AnswerCard(sub_question_id="sq_1", question_span="", route="data", status="ok", narrative="n",
                   narrative_notice=None, how_made=None, verdict_target_id="t:sq_1",
                   kpi_cards=[kpi], charts=[line, bar, donut], tables=[tab], overflow_tables=[tab])
    return TurnResponse(turn_id="t", trace_id="tr", turn_summary=None, answers=[c], locale=IN,
                        metrics=TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                                            warehouse_statements=0, cache_hits=0, latency_ms=0, per_step_ms={}))


@pytest.mark.parametrize("with_locale", [True, False])
def test_streamlit_page_draws_a_turn_with_data(tmp_path, monkeypatch, with_locale):
    from streamlit.testing.v1 import AppTest
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = tmp_path / "k.pem"
    key.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setenv("PHASE_B_TEST_PRIVATE_KEY_FILE", str(key))
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", "aud_placeholder")
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", "iss_placeholder")
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "ui_b" / "app.py"))
    t = _turn_with_data()
    at.session_state["turn"] = t if with_locale else t.model_copy(update={"locale": None})
    at = at.run(timeout=30)
    assert not at.exception
    assert len(at.metric) == 1 and at.metric[0].value == ("1.5 L" if with_locale else "150000.0")
    assert len(at.dataframe) == 2                                         # table + overflow table
    assert any("Only the first 1 rows are shown" in c.value for c in at.caption)
