"""Step 4f values wiring (spec 16 amendment 12): `data` survives B14, is in the API JSON, and never reaches
spans, logs or error bodies. Sentinel values only; synthetic names."""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api.app import create_test_app
from phase_b.api.fake_turn import fake_run_turn
from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.flow.b14_answer import _cap_charts
from phase_b.flow.b0_auth import mint_test_token

from tests.test_step7_api import clarify_world  # noqa: F401  (fixture reuse)

AUD, ISS = "aud_placeholder", "iss_placeholder"
HMAC = "test-only-audit-hmac-key-placeholder"
S_TXT, S_NUM = "SENTINEL_VAL_7", 987654.321


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", HMAC)
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)


@pytest.fixture(scope="module")
def keys():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()
    pub = k.public_key().public_bytes(serialization.Encoding.PEM,
                                      serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return SimpleNamespace(priv=priv, pub=pub)


def _hdr(keys):
    t = mint_test_token(private_key=keys.priv, tenant_id="t7_vals", user_id="user_1", roles=["role_x"],
                        audience=AUD, issuer=ISS)
    return {"Authorization": f"Bearer {t}"}


def _data(cols=("dim_a", "m_a")):
    return VisualData(columns=list(cols), rows=[[S_TXT, S_NUM]], truncated=False)


def _spec(kind="bar_h", priority=1, run_ids=("r1",), data=True, **kw):
    return VisualSpec(kind=kind, run_ids=list(run_ids), title="t", subtitle="s", measure="m_a",
                      dimension="dim_a", priority=priority, data=_data() if data else None, **kw)


def _table(data=True):
    return TableSpec(run_id="r1", title="tb", columns=["dim_a", "m_a"], truncated=False, grand_total=None,
                     data=_data() if data else None)


def _card(**kw):
    base = dict(sub_question_id="sq_1", question_span="", route="data", status="ok", narrative="n",
                narrative_notice=None, how_made=None, verdict_target_id="t:sq_1")
    base.update(kw)
    return AnswerCard(**base)


def _resp():
    card = _card(kpi_cards=[_spec("kpi_card")], charts=[_spec()], tables=[_table()],
                 overflow_tables=[_table()])
    return TurnResponse(turn_id="turn_v", trace_id="trace_v", turn_summary=None, answers=[card],
                        metrics=TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                                            warehouse_statements=0, cache_hits=0, latency_ms=0, per_step_ms={}))


# ---------- B14 ----------
def test_demoted_chart_keeps_its_data_in_the_overflow_table():
    cards = [_card(charts=[_spec(priority=1, run_ids=("r1",)), _spec(priority=2, run_ids=("r2",))])]
    out = _cap_charts(cards, 1)
    assert len(out[0].charts) == 1 and out[0].charts[0].data == _data()      # kept chart untouched
    (over,) = out[0].overflow_tables
    assert over.data == _data()
    assert over.columns == over.data.columns


def test_overflow_columns_follow_the_data_columns():
    spec = _spec(priority=2).model_copy(update={"data": _data(("dim_a", "m_b", "m_a"))})
    out = _cap_charts([_card(charts=[_spec(priority=1), spec])], 1)
    (over,) = out[0].overflow_tables
    assert over.columns == ["dim_a", "m_b", "m_a"] == over.data.columns


def test_demoted_chart_without_data_stays_without_data():
    out = _cap_charts([_card(charts=[_spec(priority=1), _spec(priority=2, data=False)])], 1)
    assert out[0].overflow_tables[0].data is None


def test_multi_run_chart_gives_the_data_to_one_table_only():
    out = _cap_charts([_card(charts=[_spec(priority=1), _spec(priority=2, run_ids=("r2", "r3"))])], 1)
    over = out[0].overflow_tables
    assert [t.run_id for t in over] == ["r2", "r3"]
    assert sum(t.data is not None for t in over) == 1 and over[0].data is not None


def test_cap_leaves_other_cards_and_existing_tables_with_data():
    c1 = _card(tables=[_table()], kpi_cards=[_spec("kpi_card")])
    out = _cap_charts([c1, _card(sub_question_id="sq_2", charts=[_spec(priority=1), _spec(priority=2)])], 1)
    assert out[0].tables[0].data == _data() and out[0].kpi_cards[0].data == _data()


# ---------- API ----------
def _app(pb_db, keys, run_turn, exported, **kw):
    return TestClient(create_test_app(dbname=pb_db, public_key=keys.pub, run_turn=run_turn,
                                 span_exporter=exported.append, **kw), raise_server_exceptions=False)


def test_ask_response_carries_data_on_every_visual(pb_db, keys):
    c = _app(pb_db, keys, lambda t, q, s: _resp(), [])
    r = c.post("/ask", json={"question": "q"}, headers=_hdr(keys))
    assert r.status_code == 200
    a = r.json()["answers"][0]
    want = {"columns": ["dim_a", "m_a"], "rows": [[S_TXT, S_NUM]], "truncated": False,
            "column_labels": None, "value_labels": None,                       # additive optional fields (commit 05cbea0)
            "text": None, "tone": None, "share_text": None, "series_total_text": None}      # spec block EF 4.2
    assert a["kpi_cards"][0]["data"] == want and a["charts"][0]["data"] == want
    assert a["tables"][0]["data"] == want and a["overflow_tables"][0]["data"] == want
    assert TurnResponse.model_validate(r.json()).answers[0].charts[0].data == _data()


def test_clarify_response_carries_data(pb_db, keys, clarify_world):
    c = _app(pb_db, keys, fake_run_turn, [], continue_clarify=lambda token, result: _resp())
    r = c.post("/clarify", json={"clarify_state_id": clarify_world.sid, "option_index": 0},
               headers={"Authorization": "Bearer " + mint_test_token(
                   private_key=keys.priv, tenant_id=clarify_world.tenant, user_id="user_owner",
                   roles=[clarify_world.role], audience=AUD, issuer=ISS)})
    assert r.status_code == 200
    assert r.json()["answers"][0]["charts"][0]["data"]["rows"] == [[S_TXT, S_NUM]]


def test_spans_and_logs_never_hold_a_row_value(pb_db, keys, caplog):
    exported = []
    caplog.set_level(logging.DEBUG)
    c = _app(pb_db, keys, lambda t, q, s: _resp(), exported)
    assert c.post("/ask", json={"question": "q"}, headers=_hdr(keys)).status_code == 200
    assert exported
    for s in exported:
        assert S_TXT not in repr(s) and "987654" not in repr(s) and "data" not in s
    for rec in caplog.records:
        blob = repr(rec.__dict__) + rec.getMessage()
        assert S_TXT not in blob and "987654" not in blob


def test_error_after_data_built_leaks_nothing(pb_db, keys, caplog):
    exported = []
    caplog.set_level(logging.DEBUG)

    def boom(token, question, session_id):
        _resp()                                           # data is built, then the turn fails
        raise RuntimeError(f"bad row {S_TXT} {S_NUM}")
    c = _app(pb_db, keys, boom, exported)
    r = c.post("/ask", json={"question": "q"}, headers=_hdr(keys))
    assert r.status_code == 500 and r.json() == {"detail": "internal_error"}
    assert S_TXT not in r.text and "987654" not in r.text
    for s in exported:
        assert S_TXT not in repr(s) and "987654" not in repr(s)
    for rec in caplog.records:
        blob = repr(rec.__dict__) + rec.getMessage()
        assert S_TXT not in blob and "987654" not in blob


def test_b14_emits_no_log_with_values(caplog):
    caplog.set_level(logging.DEBUG)
    _cap_charts([_card(charts=[_spec(priority=1), _spec(priority=2)])], 1)
    assert all(S_TXT not in r.getMessage() and S_TXT not in repr(r.__dict__) for r in caplog.records)
