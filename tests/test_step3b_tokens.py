"""Step 3b: the Cube server accepts only tokens signed with its own per-process secret (HS256), and has no
default secret. T-SQL engine: no warehouse needed. Synthetic fixtures only."""
from __future__ import annotations

import json
import os
import subprocess
import time

import httpx
import pytest

from phase_b.engine import rls
from phase_b.engine.cube import translate
from phase_b.engine.cube.process import ENV_ALLOWLIST, SERVER_DIR, CubeProcess, _b64, jwt_hs256
from tests.step3b_common import doc, new_tenant, user

QUERY = {"measures": ["view_a.events_a__measure_b"]}


@pytest.fixture(scope="module")
def srv():
    p = CubeProcess(engine="mssql").start()
    d, tenant = doc("alpha"), new_tenant()
    p.register_model(tenant, 1, translate.to_cube_model(d, "tsql"))
    sc = rls.security_context(d, user(tenant, "role_all"), ["view_a"], tenant, 1)
    try:
        yield p, sc
    finally:
        p.stop()


def _post(p: CubeProcess, token: str | None):
    headers = {} if token is None else {"Authorization": token}
    return httpx.post(f"{p.base_url}/cubejs-api/v1/sql", json={"query": QUERY}, headers=headers, timeout=30)


def _assert_refused(r: httpx.Response):
    assert not (200 <= r.status_code < 300), (r.status_code, r.text[:200])
    assert '"sql"' not in r.text and "SELECT" not in r.text.upper()


def _parts(payload: dict, header: dict) -> tuple[str, str]:
    h = _b64(json.dumps(header, separators=(",", ":")).encode())
    b = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return h, b


def test_control_a_correctly_signed_token_is_accepted(srv):
    p, sc = srv
    r = _post(p, p.token(sc))
    assert r.status_code == 200 and "sql" in r.json()


def test_a_request_without_an_authorization_header_is_refused(srv):
    _assert_refused(_post(srv[0], None))


def test_an_unsigned_token_with_an_empty_signature_is_refused(srv):
    p, sc = srv
    now = int(time.time())
    h, b = _parts({**sc, "iat": now, "exp": now + 300}, {"alg": "HS256", "typ": "JWT"})
    _assert_refused(_post(p, f"{h}.{b}."))


def test_a_token_with_alg_none_is_refused(srv):
    p, sc = srv
    now = int(time.time())
    h, b = _parts({**sc, "iat": now, "exp": now + 300}, {"alg": "none", "typ": "JWT"})
    _assert_refused(_post(p, f"{h}.{b}."))
    _assert_refused(_post(p, f"{h}.{b}"))


def test_a_token_signed_with_a_different_secret_is_refused(srv):
    p, sc = srv
    now = int(time.time())
    _assert_refused(_post(p, jwt_hs256({**sc, "iat": now, "exp": now + 300}, "another-secret-value")))


def test_an_expired_token_is_refused(srv):
    p, sc = srv
    now = int(time.time())
    _assert_refused(_post(p, jwt_hs256({**sc, "iat": now - 600, "exp": now - 300}, p._secret)))


@pytest.mark.parametrize("secret", [None, ""])
def test_the_server_refuses_to_start_without_a_secret(tmp_path, secret):
    env = {k: os.environ[k] for k in ENV_ALLOWLIST if k in os.environ}
    env.update({"CEPHEI_ENGINE": "mssql", "CEPHEI_MODEL_DIR": str(tmp_path), "CEPHEI_CUBE_PORT": "0"})
    if secret is not None:
        env["CEPHEI_CUBE_SECRET"] = secret
    r = subprocess.run(["node", "server.js"], cwd=SERVER_DIR, env=env, capture_output=True, timeout=60)
    assert r.returncode != 0
    assert b"CEPHEI_CUBE_SECRET missing" in r.stdout + r.stderr
