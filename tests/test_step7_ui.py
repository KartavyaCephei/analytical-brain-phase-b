"""Step 7 tests (UI part): test role table and the API client helper used by the Streamlit page."""
from __future__ import annotations

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api.app import create_app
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
    api = TestClient(create_app(dbname=pb_db, public_key=pub, run_turn=fake_run_turn,
                                span_exporter=lambda s: None))
    role = roles.load_roles()[0]
    token = uc.mint(priv, role, audience=AUD, issuer=ISS)
    c = uc.ApiClient("http://testserver", token, http=api)
    resp = c.ask("hello", "s1")
    assert resp.answers
    assert c.verdict(resp.turn_id, resp.answers[0].verdict_target_id, "correct") is True


def test_ui_client_shows_a_refusal_without_a_token(pb_db, pair):
    _, pub = pair
    api = TestClient(create_app(dbname=pb_db, public_key=pub, run_turn=fake_run_turn,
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
