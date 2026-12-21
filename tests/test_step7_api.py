"""Step 7 tests (API part): signed-token auth only, /ask, /clarify, /verdict, span allowlist.
run_turn is a fake with the Step 4c signature. Throw-away RSA key; synthetic names only."""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api import spans
from phase_b.api.app import create_test_app
from phase_b.api.fake_turn import fake_run_turn
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import ClarifyOption
from phase_b.contracts.response import TurnResponse
from phase_b.db import connect
from phase_b.flow import b5_clarify as b5
from phase_b.flow.b0_auth import SENTINEL_TENANT, mint_test_token
from tests.fixtures import world4a as w4
from tests.fixtures import world4b_clarify as wc

AUD, ISS = "aud_placeholder", "iss_placeholder"
HMAC = "test-only-audit-hmac-key-placeholder"
UNAUTH = {"detail": "unauthorized"}
SECRET_QUESTION = "what is the zzqq_secret_phrase for segment_77"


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


@pytest.fixture
def exported():
    return []


@pytest.fixture
def client(pb_db, keys, exported):
    app = create_test_app(dbname=pb_db, public_key=keys.pub, run_turn=fake_run_turn,
                     span_exporter=exported.append)
    return TestClient(app)


def tok(keys, tenant="t7_x", user="user_1", **kw):
    return mint_test_token(private_key=keys.priv, tenant_id=tenant, user_id=user,
                           roles=["role_x"], audience=AUD, issuer=ISS, **kw)


def hdr(token):
    return {"Authorization": f"Bearer {token}"}


def _audit_count(pb_db, tenant=SENTINEL_TENANT):
    c = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(c, tenant):
            return c.execute("SELECT count(*) FROM phase_b.security_audit WHERE tenant_id=%s",
                             (tenant,)).fetchone()[0]
    finally:
        c.close()


# ---------- auth: refused + one security_audit row ----------
@pytest.mark.parametrize("endpoint,body", [
    ("/ask", {"question": "q", "session_id": "s1"}),
    ("/clarify", {"clarify_state_id": "x", "free_text": "y"}),
    ("/verdict", {"turn_id": "t", "verdict_target_id": "c", "verdict": "correct"})])
def test_no_token_is_refused_and_audited(client, pb_db, endpoint, body):
    before = _audit_count(pb_db)
    r = client.post(endpoint, json=body)
    assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}
    assert _audit_count(pb_db) == before + 1


def test_bad_and_expired_tokens_are_refused_and_audited(client, pb_db, keys):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode()
    bad_sig = mint_test_token(private_key=other, tenant_id="t7_x", user_id="u", roles=["r"],
                              audience=AUD, issuer=ISS)
    expired = tok(keys, ttl_seconds=-60)
    for t in (bad_sig, expired, "not.a.jwt"):
        before = _audit_count(pb_db)
        r = client.post("/ask", json={"question": SECRET_QUESTION}, headers=hdr(t))
        assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}   # no reason leaks
        assert _audit_count(pb_db) == before + 1


def test_only_bearer_signed_tokens_no_other_login_path(client):
    for h in ({}, {"X-User": "user_1"}, {"X-Tenant-Id": "t7_x"}, {"Authorization": "Basic YTpi"}):
        assert client.post("/ask", json={"question": "q"}, headers=h).status_code == 401
    paths = {r.path for r in client.app.routes}
    assert not {p for p in paths if "login" in p or "bypass" in p or "token" in p}


def test_anonymous_bad_body_gets_401_and_an_audit_row_not_a_schema_hint(client, pb_db):
    before = _audit_count(pb_db)
    for raw in (b"{}", b"not json", b'{"question": 5}'):
        r = client.post("/ask", content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 401 and r.json() == UNAUTH
    assert _audit_count(pb_db) == before + 3


# ---------- /ask ----------
def test_ask_returns_a_valid_turn_response(client, keys):
    r = client.post("/ask", json={"question": "hello", "session_id": "s1"}, headers=hdr(tok(keys)))
    assert r.status_code == 200
    resp = TurnResponse.model_validate(r.json())
    assert resp.answers and all(a.verdict_target_id for a in resp.answers)


def test_ask_passes_token_question_and_session_to_run_turn(pb_db, keys):
    seen = {}

    def spy(token, question, session_id):
        seen.update(token=token, question=question, session_id=session_id)
        return fake_run_turn(token, question, session_id)
    c = TestClient(create_test_app(dbname=pb_db, public_key=keys.pub, run_turn=spy,
                              span_exporter=lambda s: None))
    t = tok(keys)
    c.post("/ask", json={"question": "hello", "session_id": "s9"}, headers=hdr(t))
    assert seen == {"token": t, "question": "hello", "session_id": "s9"}


def test_ask_rejects_bad_body_and_hides_internal_errors(pb_db, keys, caplog):
    def boom(token, question, session_id):
        raise RuntimeError("secret dsn postgresql://u:p@h/db")
    c = TestClient(create_test_app(dbname=pb_db, public_key=keys.pub, run_turn=boom,
                              span_exporter=lambda s: None), raise_server_exceptions=False)
    assert c.post("/ask", json={}, headers=hdr(tok(keys))).status_code == 422
    r = c.post("/ask", json={"question": "q"}, headers=hdr(tok(keys)))
    assert r.status_code == 500 and "postgresql" not in r.text and "secret" not in r.text
    assert "postgresql" not in caplog.text and "secret dsn" not in caplog.text   # operator log too


# ---------- /verdict ----------
def test_verdict_on_card_2_changes_only_card_2(client, pb_db, keys):
    t = tok(keys, tenant="t7_verd")
    for card, v in (("card_1", "correct"), ("card_2", "wrong_number")):
        assert client.post("/verdict", json={"turn_id": "turn_1", "verdict_target_id": card,
                                             "verdict": v}, headers=hdr(t)).status_code == 200
    assert client.post("/verdict", json={"turn_id": "turn_1", "verdict_target_id": "card_2",
                                         "verdict": "wrong_time"}, headers=hdr(t)).status_code == 200
    from phase_b.offline import verdict
    c = connect.connect_app(pb_db)
    try:
        assert verdict.read_all(c, "t7_verd", "turn_1") == {"card_1": "correct",
                                                            "card_2": "wrong_time"}
    finally:
        c.close()
    bad = client.post("/verdict", json={"turn_id": "turn_1", "verdict_target_id": "card_1",
                                        "verdict": "great"}, headers=hdr(t))
    assert bad.status_code == 422


def test_verdict_tenant_comes_from_the_token_only(client, pb_db, keys):
    ok = client.post("/verdict", json={"turn_id": "t", "verdict_target_id": "c_tok",
                                       "verdict": "correct"}, headers=hdr(tok(keys, tenant="t7_a")))
    assert ok.status_code == 200
    extra = client.post("/verdict", json={"turn_id": "t", "verdict_target_id": "c_x",
                                          "verdict": "correct", "tenant_id": "t7_other"},
                        headers=hdr(tok(keys, tenant="t7_a")))
    assert extra.status_code == 422
    from phase_b.offline import verdict
    c = connect.connect_app(pb_db)
    try:
        assert verdict.get(c, "t7_a", "c_tok") == "correct"
        assert verdict.get(c, "t7_other", "c_tok") is None and verdict.get(c, "t7_other", "c_x") is None
    finally:
        c.close()


def test_another_user_cannot_overwrite_a_verdict_or_move_it_to_another_turn(client, pb_db, keys):
    a, b = tok(keys, tenant="t7_own", user="user_a"), tok(keys, tenant="t7_own", user="user_b")
    body = {"turn_id": "turn_1", "verdict_target_id": "card_1", "verdict": "correct"}
    assert client.post("/verdict", json=body, headers=hdr(a)).status_code == 200
    r = client.post("/verdict", json={**body, "verdict": "policy_leak"}, headers=hdr(b))
    assert r.status_code == 403
    moved = client.post("/verdict", json={**body, "turn_id": "turn_9"}, headers=hdr(a))
    assert moved.status_code == 403
    from phase_b.offline import verdict
    c = connect.connect_app(pb_db)
    try:
        assert verdict.read_all(c, "t7_own", "turn_1") == {"card_1": "correct"}
        assert verdict.read_all(c, "t7_own", "turn_9") == {}
    finally:
        c.close()


# ---------- /clarify ----------
@pytest.fixture
def clarify_world(fx, pb_db):
    pub = w4.publish_doc(fx, pb_db, w4.doc_of(fx))
    ctx = wc.load_ctx(pb_db, wc.user(pub.tenant, fx, "user_owner"))
    conn = connect.connect_app(pb_db)
    try:
        ir = IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)],
                  time=TimeRange(kind="relative", unit="month", n=1, anchor="to_date"))
        sid = b5.write_state(conn, ctx, turn_id="turn_c", sub_question_id="sq_1", paused_ir=ir,
                             options=[ClarifyOption(label="opt_a", ir_patch={})],
                             now=datetime.now(UTC))
    finally:
        conn.close()
    return SimpleNamespace(tenant=pub.tenant, sid=sid, role=w4.ALL_ROWS_ROLE[fx.name])


def _ctok(keys, w, user):
    return mint_test_token(private_key=keys.priv, tenant_id=w.tenant, user_id=user,
                           roles=[w.role], audience=AUD, issuer=ISS)


def test_clarify_with_another_users_state_is_refused_and_audited(client, clarify_world, pb_db,
                                                                 keys):
    w = clarify_world
    before = _audit_count(pb_db, w.tenant)
    r = client.post("/clarify", json={"clarify_state_id": w.sid, "option_index": 0},
                    headers=hdr(_ctok(keys, w, "user_intruder")))
    assert r.status_code == 403 and r.json() == {"detail": "invalid_clarify_state"}
    assert _audit_count(pb_db, w.tenant) == before + 1
    c = connect.connect_app(pb_db)                    # the owner's state is still usable
    try:
        with connect.tenant_scope(c, w.tenant):
            ev = c.execute("SELECT event, user_id FROM phase_b.security_audit WHERE tenant_id=%s "
                           "ORDER BY id DESC LIMIT 1", (w.tenant,)).fetchone()
    finally:
        c.close()
    assert ev == ("clarify_mismatch", "user_intruder")
    ok = client.post("/clarify", json={"clarify_state_id": w.sid, "option_index": 0},
                     headers=hdr(_ctok(keys, w, "user_owner")))
    assert ok.status_code == 200 and TurnResponse.model_validate(ok.json())


def test_clarify_unknown_state_looks_the_same_as_another_users(client, clarify_world, keys):
    r = client.post("/clarify", json={"clarify_state_id": "nope", "option_index": 0},
                    headers=hdr(_ctok(keys, clarify_world, "user_owner")))
    assert r.status_code == 403 and r.json() == {"detail": "invalid_clarify_state"}


def test_clarify_needs_exactly_one_answer(client, clarify_world, keys):
    r = client.post("/clarify", json={"clarify_state_id": clarify_world.sid},
                    headers=hdr(_ctok(keys, clarify_world, "user_owner")))
    assert r.status_code == 422


# ---------- exported span: allowlisted fields only (SEC-7) ----------
def test_export_span_drops_everything_not_on_the_allowlist():
    raw = {"step": "api.ask", "latency_ms": 12, "status": "ok", "route": "data",
           "member_ids": ["m.a"], "tokens_in": 1, "tokens_out": 2, "cost_usd": 0.1,
           "error_code": None, "question": SECRET_QUESTION, "sql": "SELECT 1 WHERE x='v'",
           "rows": [[1]], "token": "eyJ...", "authorization": "Bearer x", "filter_values": ["v"],
           "tags": ["tenant:t7_x"]}
    out = spans.export_span(raw)
    assert set(out) <= spans.ALLOWED_FIELDS
    assert "question" not in out and "sql" not in out and "rows" not in out
    assert out["member_ids"] == ["m.a"]
    assert "zzqq" not in json.dumps(out)


def _rich_turn(token, question, session_id):
    from phase_b.contracts.response import HowMade
    r = fake_run_turn(token, question, session_id)
    hm = HowMade(definitions={"view_x.measure_a": "def text"}, filters_applied=[SECRET_QUESTION],
                 date_ranges=[], compare_mode=None, null_handling=[], share_scope=None,
                 rank_mode=None, grain_rollup=None, missing_key_policy=None, rls_applied=True,
                 data_as_of={}, freshness_gap=None, stale=False, model_version=1, engine="e",
                 sql=["SELECT 1 WHERE x = 'segment_77'"])
    r.answers[0].how_made = hm
    r.answers[0].narrative = question
    r.metrics.tokens_in, r.metrics.tokens_out, r.metrics.cost_usd = 11, 22, 0.5
    return r


def test_api_exports_one_clean_span_per_call(pb_db, keys):
    exported = []
    c = TestClient(create_test_app(dbname=pb_db, public_key=keys.pub, run_turn=_rich_turn,
                              span_exporter=exported.append))
    t = tok(keys, tenant="t7_span")
    c.post("/ask", json={"question": SECRET_QUESTION, "session_id": "s1"}, headers=hdr(t))
    c.post("/ask", json={"question": "x"}, headers=hdr("garbage"))
    assert len(exported) == 2
    for s in exported:
        assert set(s) <= spans.ALLOWED_FIELDS
        blob = json.dumps(s)
        assert "zzqq" not in blob and "segment_77" not in blob and "SELECT" not in blob
        assert t not in blob and "BEGIN" not in blob and "Bearer" not in blob
    from phase_b.tenant_tag import tenant_tag
    ok = exported[0]
    assert ok["tags"] == [tenant_tag("t7_span")] and "t7_span" not in json.dumps(ok)   # keyed hash
    assert (ok["status"], ok["step"]) == ("ok", "api.ask")
    assert ok["member_ids"] == ["view_x.measure_a"] and ok["tokens_in"] == 11
    assert ok["tokens_out"] == 22 and ok["cost_usd"] == 0.5 and ok["route"] == "acknowledge"
    assert exported[1]["status"] == "refused" and exported[1]["error_code"] == "unauthorized"


def test_span_values_must_look_like_ids_not_text():
    out = spans.export_span({"route": "free text with spaces", "member_ids": ["ok.id", "bad id"],
                             "tags": ["tenant:t_1"], "step": "api.ask", "status": "ok"})
    assert "route" not in out and "member_ids" not in out and out["tags"] == ["tenant:t_1"]
