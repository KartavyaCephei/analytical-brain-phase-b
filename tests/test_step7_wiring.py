"""Step 7 wiring: the API calls the real run_turn / resume_turn of 4c when given TurnDeps.
The 4c functions are replaced by spies here (the full flow needs Cube and is tested in the 4c tests)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api.app import create_app
from phase_b.api.fake_turn import fake_run_turn
from phase_b.contracts.response import TurnResponse
from phase_b.flow import turn
from phase_b.flow.b0_auth import mint_test_token

AUD, ISS = "aud_placeholder", "iss_placeholder"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)


@pytest.fixture(scope="module")
def keys():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return SimpleNamespace(
        priv=k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode(),
        pub=k.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode())


def _tok(keys):
    t = mint_test_token(private_key=keys.priv, tenant_id="t7_wire", user_id="u1", roles=["r"],
                        audience=AUD, issuer=ISS)
    return {"Authorization": f"Bearer {t}"}


DEPS = object()


def test_ask_calls_the_real_run_turn_with_the_deps(pb_db, keys, monkeypatch):
    seen, headers = {}, _tok(keys)          # one token: a second one can carry the next second

    async def spy(token, question, session_id, *, deps):
        seen.update(token=token, question=question, session_id=session_id, deps=deps)
        return fake_run_turn(token, question, session_id)
    monkeypatch.setattr(turn, "run_turn", spy)
    c = TestClient(create_app(dbname=pb_db, public_key=keys.pub, turn_deps=DEPS,
                              span_exporter=lambda s: None))
    r = c.post("/ask", json={"question": "hello", "session_id": "s1"}, headers=headers)
    assert r.status_code == 200 and TurnResponse.model_validate(r.json())
    assert seen["deps"] is DEPS and seen["question"] == "hello" and seen["session_id"] == "s1"
    assert seen["token"] == headers["Authorization"][7:]


def test_a_bad_token_never_reaches_run_turn(pb_db, keys, monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("run_turn must not be called")
    monkeypatch.setattr(turn, "run_turn", boom)
    c = TestClient(create_app(dbname=pb_db, public_key=keys.pub, turn_deps=DEPS,
                              span_exporter=lambda s: None))
    assert c.post("/ask", json={"question": "q"}, headers={"Authorization": "Bearer x"}).status_code == 401


def test_clarify_calls_resume_turn_and_maps_a_refusal_to_403(pb_db, keys, monkeypatch):
    seen = {}

    def resp_with(status):
        r = fake_run_turn("t", "q", None)
        r.answers[0].status = status
        return r

    async def spy(token, state_id, answer, *, deps, session_id=None):
        seen.update(state_id=state_id, answer=answer, deps=deps, session_id=session_id)
        return resp_with(seen["status"])
    monkeypatch.setattr(turn, "resume_turn", spy)
    c = TestClient(create_app(dbname=pb_db, public_key=keys.pub, turn_deps=DEPS,
                              span_exporter=lambda s: None))
    seen["status"] = "ok"
    ok = c.post("/clarify", json={"clarify_state_id": "s", "option_index": 1, "session_id": "sess"},
                headers=_tok(keys))
    assert ok.status_code == 200
    assert seen["deps"] is DEPS and seen["session_id"] == "sess"
    assert seen["answer"].option_index == 1 and seen["state_id"] == "s"
    seen["status"] = "policy_denied"                      # 4c's answer to a state that is not the user's
    denied = c.post("/clarify", json={"clarify_state_id": "s", "free_text": "x"}, headers=_tok(keys))
    assert denied.status_code == 403 and denied.json() == {"detail": "invalid_clarify_state"}
