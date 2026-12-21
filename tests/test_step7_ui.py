"""Step 7 tests (UI part): test role table and the API client helper used by the Streamlit page."""
from __future__ import annotations

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api.app import create_test_app
from phase_b.api.fake_turn import fake_run_turn
from ui_b import client as uc
from ui_b import roles

AUD, ISS = "aud_placeholder", "iss_placeholder"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)


@pytest.fixture(scope="module")
def pair():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode(),
            k.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode())


def test_role_table_is_client_neutral_and_has_users():
    table = roles.load_roles()
    assert table and all({"label", "tenant_id", "user_id", "roles"} <= set(r) for r in table)
    assert all(r["tenant_id"].startswith("test_") for r in table)


def test_ui_client_asks_and_gives_a_verdict_through_the_api(pb_db, pair):
    priv, pub = pair
    api = TestClient(create_test_app(dbname=pb_db, public_key=pub, run_turn=fake_run_turn,
                                span_exporter=lambda s: None))
    role = roles.load_roles()[0]
    token = uc.mint(priv, role, audience=AUD, issuer=ISS)
    c = uc.ApiClient("http://testserver", token, http=api)
    resp = c.ask("hello", "s1")
    assert resp.answers
    assert c.verdict(resp.turn_id, resp.answers[0].verdict_target_id, "correct") is True


def test_ui_client_shows_a_refusal_without_a_token(pb_db, pair):
    _, pub = pair
    api = TestClient(create_test_app(dbname=pb_db, public_key=pub, run_turn=fake_run_turn,
                                span_exporter=lambda s: None))
    c = uc.ApiClient("http://testserver", "bad", http=api)
    with pytest.raises(uc.ApiRefused):
        c.ask("hello", "s1")


def test_streamlit_page_loads_without_error(pair, tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.delenv("PHASE_B_TEST_PRIVATE_KEY_FILE", raising=False)
    from streamlit.testing.v1 import AppTest
    page = str(Path(__file__).resolve().parent.parent / "ui_b" / "app.py")
    at = AppTest.from_file(page).run(timeout=30)           # no settings: a hint, no crash
    assert not at.exception and at.warning
    key = tmp_path / "test_private.pem"
    key.write_text(pair[0])
    monkeypatch.setenv("PHASE_B_TEST_PRIVATE_KEY_FILE", str(key))
    at = AppTest.from_file(page).run(timeout=30)           # configured: Ask and Logs tabs render
    assert not at.exception and len(at.tabs) == 2


def _clarify_turn():
    from phase_b.contracts.plan import ClarifyOption
    from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
    card = AnswerCard(sub_question_id="sq_1", question_span="", route="clarify", status="clarify",
                      narrative=None, narrative_notice=None, how_made=None,
                      verdict_target_id="turn_c:sq_1", clarify_state_id="state_abc",
                      clarify_question="Which period?",
                      clarify_options=[ClarifyOption(label="opt_a", ir_patch={}),
                                       ClarifyOption(label="opt_b", ir_patch={})])
    return TurnResponse(turn_id="turn_c", trace_id="tr", turn_summary=None, answers=[card],
                        metrics=TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0,
                                            cost_usd=0.0, warehouse_statements=0, cache_hits=0,
                                            latency_ms=0, per_step_ms={}))


def _configured_page(pair, tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    key = tmp_path / "test_private.pem"
    key.write_text(pair[0])
    monkeypatch.setenv("PHASE_B_TEST_PRIVATE_KEY_FILE", str(key))
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "ui_b" / "app.py"))
    at.session_state["turn"] = _clarify_turn()
    return at


def test_clarify_screen_sends_the_chosen_option(pair, tmp_path, monkeypatch):
    seen = {}

    def fake_clarify(self, state_id, *, option_index=None, free_text=None, session_id=None):
        seen.update(state_id=state_id, option_index=option_index, free_text=free_text, session_id=session_id)
        from phase_b.api.fake_turn import fake_run_turn
        return fake_run_turn("t", "q", None)
    monkeypatch.setattr(uc.ApiClient, "clarify", fake_clarify)
    at = _configured_page(pair, tmp_path, monkeypatch).run(timeout=30)
    assert not at.exception and any("Which period?" in i.value for i in at.info)
    at.radio(key="clr_state_abc").set_value("opt_b")
    at.button(key="clrb_state_abc").click().run(timeout=30)
    assert not at.exception
    assert seen.pop("session_id", "").startswith("ui_")          # the page's session goes with the reply
    assert seen == {"state_id": "state_abc", "option_index": 1, "free_text": None}


def test_clarify_screen_sends_free_text(pair, tmp_path, monkeypatch):
    seen = {}

    def fake_clarify(self, state_id, *, option_index=None, free_text=None, session_id=None):
        seen.update(option_index=option_index, free_text=free_text, session_id=session_id)
        from phase_b.api.fake_turn import fake_run_turn
        return fake_run_turn("t", "q", None)
    monkeypatch.setattr(uc.ApiClient, "clarify", fake_clarify)
    at = _configured_page(pair, tmp_path, monkeypatch).run(timeout=30)
    at.text_input(key="clrt_state_abc").set_value("last quarter")
    at.button(key="clrb_state_abc").click().run(timeout=30)
    assert seen.pop("session_id", "").startswith("ui_")
    assert seen == {"option_index": None, "free_text": "last quarter"}


def test_how_made_page_shows_notes_as_sentences_and_never_the_disclosure_key(pair, tmp_path, monkeypatch):
    from phase_b.contracts.response import HowMade
    t = _clarify_turn()
    how = HowMade(definitions={"m.a": "A measure", "disclosure:1": "Zone 9 was not found and was left out"},
                  filters_applied=[], date_ranges=[], compare_mode=None, null_handling=["n"], share_scope=None,
                  rank_mode=None, grain_rollup=None, missing_key_policy=None, rls_applied=False, data_as_of={},
                  freshness_gap=None, stale=False, model_version=1, engine="cube")
    card = t.answers[0].model_copy(update={"route": "data", "status": "ok", "how_made": how,
                                           "clarify_state_id": None, "clarify_options": []})
    at = _configured_page(pair, tmp_path, monkeypatch)
    at.session_state["turn"] = t.model_copy(update={"answers": [card]})
    at = at.run(timeout=30)
    assert not at.exception
    shown = " ".join([m.value for m in at.markdown] + [str(j.value) for j in at.json])
    assert "Zone 9 was not found and was left out" in shown and "disclosure:" not in shown


def test_roles_file_path_comes_from_env(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    f.write_text('[{"label": "L", "tenant_id": "t", "user_id": "u", "roles": ["x"]}]', encoding="utf-8")
    monkeypatch.setenv("PHASE_B_TEST_ROLES_FILE", str(f))
    assert roles.load_roles()[0]["user_id"] == "u"
    monkeypatch.delenv("PHASE_B_TEST_ROLES_FILE")
    assert roles.load_roles()[0]["tenant_id"].startswith("test_")
