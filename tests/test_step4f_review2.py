"""Step 4f, second review fixes: KPI visibility in the default view, hidden default filters, echo only words of the
question, notes of every side of a combine card, API span ids, wording, conservative duplicate note."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api.app import create_test_app
from phase_b.api.fake_turn import fake_run_turn
from phase_b.contracts.response import HowMade
from phase_b.flow import b14_answer, b4_extras, disclosures as D, notes
from phase_b.flow.b0_auth import mint_test_token
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4d_visuals as v4d
from tests.fixtures.world4f import build, card, make_ctx, run


def test_a_kpi_hidden_in_the_default_view_but_visible_elsewhere_is_not_offered(fx, pb_db, monkeypatch):
    def mutate(doc):
        h.views(doc)[0]["ext"]["default_kpis"] = [w4.measure_id(fx)]
    ctx = make_ctx(fx, pb_db, mutate=mutate)
    assert b4_extras.default_kpi_pack(ctx) is not None
    monkeypatch.setattr(b4_extras.policy, "member_views", lambda m, u: {w4.measure_id(fx): ["some_other_view"]})
    assert b4_extras.default_kpi_pack(ctx) is None


def test_a_default_filter_on_a_member_the_user_cannot_see_is_not_named(fx, pb_db, monkeypatch):
    from phase_b.contracts.ir import Filter
    from tests.fixtures.world4b_validate import W
    from tests.fixtures.world4f import ir
    ctx = make_ctx(fx, pb_db)
    secret = W[fx.name].dim
    shown = secret.split(".")[-1].replace("_", " ").capitalize()       # the business name must not leak either
    r = run(fx, ir=ir(fx, filters=[Filter(member=secret, op="neq", values=["internal_value"])]),
            labels={f"{D.NOTE}default_filters": secret})
    monkeypatch.setattr(b14_answer, "_visible_in_view", lambda ctx, view, member: False)
    how = build(b14_answer.AnswerBuilder(), ctx, [card()], {"sq_1": [r]}).answers[0].how_made
    text = " | ".join(D.shown(how) + how.filters_applied)
    assert secret not in text and shown.lower() not in text.lower() and "internal_value" not in text
    assert "A default filter set by your administrator was applied" in D.shown(how)
    monkeypatch.setattr(b14_answer, "_visible_in_view", lambda ctx, view, member: True)
    how = build(b14_answer.AnswerBuilder(), ctx, [card()], {"sq_1": [r]}).answers[0].how_made
    assert shown in " | ".join(D.shown(how)) and any(shown in f for f in how.filters_applied)


def test_only_words_of_the_question_are_echoed_in_the_dropped_note():
    n = notes.dropped_note(["Zone 9", "invented value"], "show  sales for zone 9 please")
    assert n == {f"{D.NOTE}filter_dropped": "Zone 9, A filter value"}
    assert notes.dropped_note(["only invented"], "q") == {f"{D.NOTE}filter_dropped": "A filter value"}


def test_all_time_wording_has_no_repeat():
    assert D.TEXTS["all_time_default"].format(v="all time") == "No date was given, so all time was used"


def test_every_side_of_a_combine_card_contributes_its_notes():
    plan_notes = {0: {f"{D.NOTE}filter_dropped": "A"}, 1: {f"{D.NOTE}filter_dropped": "B",
                                                           f"{D.NOTE}default_filters": "x.y"}, 2: {"z": "no"}}
    assert notes.merged(plan_notes, [0, 1]) == {f"{D.NOTE}filter_dropped": "A, B", f"{D.NOTE}default_filters": "x.y"}


def test_duplicate_note_needs_equal_filters(fx):
    from phase_b.contracts.ir import Filter
    from tests.fixtures.world4b_validate import W
    a = v4d.shaped(fx.name, "r1", "category_breakdown")
    b = v4d.shaped(fx.name, "r2", "category_breakdown")
    assert notes.duplicate_note([a, b]) == {f"{D.NOTE}duplicate_chart": "1"}
    f = Filter(member=W[fx.name].dim, op="eq", values=["x"])
    b2 = SimpleNamespace(**{**vars(b), "run": b.run.model_copy(update={"ir": b.run.ir.model_copy(update={"filters": [f]})})})
    assert notes.duplicate_note([a, b2]) == {}


# ---------- API span member ids
@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", "aud_placeholder")
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", "iss_placeholder")


def test_api_spans_list_members_not_disclosure_keys(pb_db):
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()
    pub = k.public_key().public_bytes(serialization.Encoding.PEM,
                                      serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def rt(token, q, sid):
        r = fake_run_turn(token, q, sid)
        how = HowMade(definitions={"ds_a.measure_a": "m", "disclosure:1": "x"}, filters_applied=[],
                      date_ranges=[], compare_mode=None, null_handling=[], share_scope=None, rank_mode=None,
                      grain_rollup=None, missing_key_policy=None, rls_applied=False, data_as_of={},
                      freshness_gap=None, stale=False, model_version=1, engine="cube")
        return r.model_copy(update={"answers": [r.answers[0].model_copy(update={"how_made": how})]})
    got = []
    c = TestClient(create_test_app(dbname=pb_db, public_key=pub, run_turn=rt, span_exporter=got.append))
    tok = mint_test_token(private_key=priv, tenant_id="t4f_api", user_id="u", roles=["r"],
                          audience="aud_placeholder", issuer="iss_placeholder")
    assert c.post("/ask", json={"question": "q"}, headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    ids = [m for s in got for m in s.get("member_ids", [])]
    assert "ds_a.measure_a" in ids and not any(m.startswith("disclosure") for m in ids)
