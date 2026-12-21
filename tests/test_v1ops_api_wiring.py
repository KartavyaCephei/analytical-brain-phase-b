"""v1.0 ops item 1: the served API runs the real 4c run_turn / resume_turn.

- `create_app` needs `turn_deps` (a TurnDeps): no default, no fake keywords. Without it, it fails loudly.
- The fakes are reachable only through the explicit test factory `create_test_app`.
- `phase_b.api.serve.build_turn_deps` / `build_app` assemble the real TurnDeps (real 4d/4e steps, S4 session
  store, DB trace sink, B14 answer builder) from the given engine and LLM, and config names for the rest.
The 4c functions are spies here (the full flow is tested in tests/test_v1ops_clarify_api.py and the 4c tests)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api import app as api_app
from phase_b.api.fake_turn import fake_continue_clarify, fake_run_turn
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


def _hdr(keys):
    t = mint_test_token(private_key=keys.priv, tenant_id="t_v1ops_wire", user_id="u1", roles=["r"],
                        audience=AUD, issuer=ISS)
    return {"Authorization": f"Bearer {t}"}


# ---------- create_app: the served factory ----------
def test_create_app_without_turn_deps_fails_loudly(pb_db, keys):
    with pytest.raises(TypeError):
        api_app.create_app(dbname=pb_db, public_key=keys.pub)


def test_create_app_with_turn_deps_none_fails_loudly(pb_db, keys):
    with pytest.raises(ValueError, match="turn_deps"):
        api_app.create_app(dbname=pb_db, public_key=keys.pub, turn_deps=None)


@pytest.mark.parametrize("kw", [{"run_turn": fake_run_turn}, {"continue_clarify": fake_continue_clarify}])
def test_create_app_takes_no_fake_keyword(pb_db, keys, kw):
    with pytest.raises(TypeError):
        api_app.create_app(dbname=pb_db, public_key=keys.pub, turn_deps=object(), **kw)


def test_the_served_ask_never_calls_the_fake(pb_db, keys, monkeypatch):
    seen = []

    async def real(token, question, session_id, *, deps):
        seen.append(deps)
        return fake_run_turn(token, question, session_id)

    def fake(*a, **k):
        raise AssertionError("the fake must not be served")
    monkeypatch.setattr(turn, "run_turn", real)
    monkeypatch.setattr(api_app, "fake_run_turn", fake, raising=False)
    deps = object()
    c = TestClient(api_app.create_app(dbname=pb_db, public_key=keys.pub, turn_deps=deps,
                                      span_exporter=lambda s: None))
    assert c.post("/ask", json={"question": "q"}, headers=_hdr(keys)).status_code == 200
    assert seen == [deps]


# ---------- create_test_app: the explicit opt-in to the fakes ----------
def test_create_test_app_serves_the_fakes_only_on_request(pb_db, keys):
    c = TestClient(api_app.create_test_app(dbname=pb_db, public_key=keys.pub, span_exporter=lambda s: None))
    r = c.post("/ask", json={"question": "q"}, headers=_hdr(keys))
    assert r.status_code == 200 and "Fake answer" in TurnResponse.model_validate(r.json()).answers[0].narrative


def test_create_test_app_takes_a_stand_in_run_turn(pb_db, keys):
    got = []

    def rt(token, q, sid):
        got.append(q)
        return fake_run_turn(token, q, sid)
    c = TestClient(api_app.create_test_app(dbname=pb_db, public_key=keys.pub, run_turn=rt,
                                           span_exporter=lambda s: None))
    assert c.post("/ask", json={"question": "hello"}, headers=_hdr(keys)).status_code == 200
    assert got == ["hello"]


# ---------- serve.py: the real TurnDeps ----------
class _Engine:
    """Stands for a registered CubeEngine: build_turn_deps only hands it to the steps."""
    dialect = "postgres"


class _LLM:
    pass


def test_build_turn_deps_uses_the_real_steps(pb_db, keys):
    from phase_b.api import serve
    from phase_b.flow.b14_answer import AnswerBuilder
    from phase_b.flow.s4_session import SessionStoreImpl
    from phase_b.flow.step_narrate import B12Narrate, B13NumberCheck
    from phase_b.flow.step_shape import B10ShapeStep
    from phase_b.flow.step_visuals import DefaultCardVisualsStep
    from phase_b.trace.spans import DbTraceSink

    eng, llm = _Engine(), _LLM()
    deps = serve.build_turn_deps(dbname=pb_db, public_key=keys.pub, engine=eng, llm=llm, embed_fn=lambda t: [])
    assert isinstance(deps, turn.TurnDeps)
    assert deps.engine is eng and deps.llm is llm and deps.public_key == keys.pub
    assert isinstance(deps.shape, B10ShapeStep) and isinstance(deps.card_visuals, DefaultCardVisualsStep)
    assert isinstance(deps.narrate, B12Narrate) and isinstance(deps.number_check, B13NumberCheck)
    assert isinstance(deps.answer, AnswerBuilder) and isinstance(deps.session, SessionStoreImpl)
    assert isinstance(deps.trace, DbTraceSink)
    conn = deps.store_connect()                      # the store of THIS app (the throw-away test DB)
    try:
        assert conn.execute("SELECT current_database()").fetchone()[0] == pb_db
    finally:
        conn.close()


def test_build_turn_deps_takes_the_given_distinct_source(pb_db, keys):
    from phase_b.api import serve
    marker = object()
    deps = serve.build_turn_deps(dbname=pb_db, public_key=keys.pub, engine=_Engine(), llm=_LLM(),
                                 embed_fn=lambda t: [], distinct_for=lambda ctx, gctx: marker)
    assert deps.distinct_for(None, None) is marker


def test_build_app_serves_the_real_run_turn_with_the_built_deps(pb_db, keys, monkeypatch):
    from phase_b.api import serve
    seen = []

    async def real(token, question, session_id, *, deps):
        seen.append(deps)
        return fake_run_turn(token, question, session_id)
    monkeypatch.setattr(turn, "run_turn", real)
    app = serve.build_app(engine=_Engine(), llm=_LLM(), embed_fn=lambda t: [], dbname=pb_db,
                          public_key=keys.pub, span_exporter=lambda s: None)
    c = TestClient(app)
    assert c.post("/ask", json={"question": "q"}, headers=_hdr(keys)).status_code == 200
    assert len(seen) == 1 and isinstance(seen[0], turn.TurnDeps) and seen[0] is app.state.turn_deps


def test_build_app_without_a_public_key_names_the_variable_only(pb_db, monkeypatch):
    from phase_b.api import serve
    monkeypatch.delenv("PHASE_B_JWT_PUBLIC_KEY", raising=False)
    monkeypatch.setattr(serve.config, "JWT_PUBLIC_KEY", None)
    with pytest.raises(RuntimeError, match="PHASE_B_JWT_PUBLIC_KEY"):
        serve.build_app(engine=_Engine(), llm=_LLM(), embed_fn=lambda t: [], dbname=pb_db)


def test_without_a_distinct_gateway_the_source_refuses_loudly(pb_db, keys):
    from phase_b.api import serve
    deps = serve.build_turn_deps(dbname=pb_db, public_key=keys.pub, engine=_Engine(), llm=_LLM(),
                                 embed_fn=lambda t: [])
    with pytest.raises(serve.DistinctSourceNotWired):
        deps.distinct_for(None, None).fetch(user=None, view="v", dimension="d", filters=[], predicates=None,
                                            limit=5)


def test_the_distinct_hook_builds_the_item4_source_per_turn_on_the_turns_model(pb_db, keys, monkeypatch):
    from phase_b.api import serve
    from phase_b.index import distinct
    seen, gw, made = [], object(), object()

    def spy(gateway, model, *, dialect="postgres"):
        seen.append((gateway, model, dialect))
        return lambda ctx, gctx: made
    monkeypatch.setattr(distinct, "distinct_for", spy)
    deps = serve.build_turn_deps(dbname=pb_db, public_key=keys.pub, engine=_Engine(), llm=_LLM(),
                                 embed_fn=lambda t: [], distinct_gateway=gw)
    ctx = SimpleNamespace(manifest={"m": 1})
    assert deps.distinct_for(ctx, None) is made
    assert seen == [(gw, ctx.manifest, _Engine.dialect)]
