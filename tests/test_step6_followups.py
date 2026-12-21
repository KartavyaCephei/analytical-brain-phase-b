"""Step 6 follow-ups (manager review): keyed Langfuse tag, B1 loads the latest GATED version,
override actor = OS login user."""
from __future__ import annotations

import getpass
import hashlib
import hmac
import uuid

import httpx
import pytest

from phase_b import cli, config
from phase_b.db import connect
from phase_b.flow import b1_load
from phase_b.offline import candidate, replay
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.test_step6_offline import AS_OF, FakeRunner, _payload, _stage_versions

KEY = "test-only-audit-hmac-key-placeholder"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", KEY)


# ---------- 2. Langfuse tag = keyed hash, never the plain tenant id ----------
def test_tenant_tag_is_the_keyed_hash_of_the_tenant():
    from phase_b.tenant_tag import tenant_tag
    expect = hmac.new(KEY.encode(), b"t_plain_name", hashlib.sha256).hexdigest()
    assert tenant_tag("t_plain_name") == f"tenant:{expect}"
    assert "plain_name" not in tenant_tag("t_plain_name")


def test_langfuse_delete_uses_the_hashed_tag_and_only_exact_matches(monkeypatch):
    from phase_b.admin import delete_tenant as dt
    from phase_b.tenant_tag import tenant_tag
    tag = tenant_tag("t_lf")
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.params.get("tags"), req.content))
        if req.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "mine", "tags": [tag]}, {"id": "other", "tags": ["tenant:zzz"]}]}
            ) if len([c for c in calls if c[0] == "GET"]) == 1 else httpx.Response(
                200, json={"data": []})
        return httpx.Response(200, json={})
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(config, "LANGFUSE_ENABLED", True)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    dt.langfuse_delete_by_tenant_tag("t_lf")
    gets = [c for c in calls if c[0] == "GET"]
    assert gets[0][1] == tag and "t_lf" not in gets[0][1]
    deletes = [c for c in calls if c[0] == "DELETE"]
    assert len(deletes) == 1 and b"mine" in deletes[0][2] and b"other" not in deletes[0][2]


# ---------- 3. B1 loads the latest version that passed the gate ----------
def _two_versions(fx, pb_db):
    tenant = f"t6g_{uuid.uuid4().hex[:10]}"
    w4.publish_doc(fx, pb_db, w4.doc_of(fx), tenant=tenant)
    w4.publish_doc(fx, pb_db, w4.doc_of(fx), tenant=tenant)
    return tenant


def _loaded_version(pb_db, fx, tenant):
    conn = connect.connect_app(pb_db)
    try:
        return b1_load.load(conn, w4.user(tenant, w4.ALL_ROWS_ROLE[fx.name])).model_version
    finally:
        conn.close()


def test_b1_serves_the_first_version_and_ignores_an_ungated_newer_one(fx, pb_db):
    tenant = _two_versions(fx, pb_db)
    assert _loaded_version(pb_db, fx, tenant) == 1


def test_b1_moves_to_the_new_version_after_a_passed_gate(fx, pb_db, admin_conn):
    tenant = _two_versions(fx, pb_db)
    replay.replay(admin_conn, tenant, 1, 2, FakeRunner(lambda v, p, d: 1), default_as_of=AS_OF,
                  profile="p", allow_empty=True, reason="two versions, no questions yet",
                  actor="ops_user")
    assert replay.publish(admin_conn, tenant, 1, 2) == "published"
    assert _loaded_version(pb_db, fx, tenant) == 2


def test_b1_stays_on_the_old_version_when_blocked_and_moves_on_override(fx, pb_db, admin_conn):
    tenant = _two_versions(fx, pb_db)
    candidate.create_candidate(admin_conn, tenant, "q1", "q", _payload(), fake_embed, as_of_date=AS_OF)
    candidate.approve(admin_conn, tenant, "q1")
    run = replay.replay(admin_conn, tenant, 1, 2, FakeRunner(lambda v, p, d: v),
                        default_as_of=AS_OF, profile="p")
    assert run.status == "blocked"
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, tenant, 1, 2)
    assert _loaded_version(pb_db, fx, tenant) == 1            # a blocked attempt changes nothing
    replay.publish(admin_conn, tenant, 1, 2, override=replay.Override("someone", "expected change"))
    assert _loaded_version(pb_db, fx, tenant) == 2


def test_app_role_can_read_but_not_write_the_publish_log(app_conn):
    import psycopg
    t = "t6g_perm"
    with connect.tenant_scope(app_conn, t):
        app_conn.execute("SELECT count(*) FROM phase_b.publish_log WHERE tenant_id = %s", (t,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with connect.tenant_scope(app_conn, t):
            app_conn.execute("INSERT INTO phase_b.publish_log (tenant_id, from_version, to_version, "
                             "outcome) VALUES (%s, 1, 2, 'published')", (t,))


# ---------- 5. override actor = the OS login user; a reason is required ----------
def test_cli_override_takes_the_os_user_and_needs_a_reason(pb_db, admin_conn):
    from tests.test_step6_cli import run
    tenant = f"t6a_{uuid.uuid4().hex[:10]}"
    _stage_versions(admin_conn, tenant, 1, 2)
    candidate.create_candidate(admin_conn, tenant, "q1", "q", _payload(), fake_embed, as_of_date=AS_OF)
    candidate.approve(admin_conn, tenant, "q1")
    r = FakeRunner(lambda v, p, d: v)
    assert run(pb_db, "replay", "--tenant", tenant, "--from", "1", "--to", "2", "--profile", "p",
               "--as-of", "2026-03-31", runner=r) == 3
    assert run(pb_db, "publish", "--tenant", tenant, "--from", "1", "--to", "2", "--override") == 2
    assert run(pb_db, "publish", "--tenant", tenant, "--from", "1", "--to", "2", "--override",
               "--actor", "someone_else", "--reason", "x") == 2          # no free-text actor
    assert run(pb_db, "publish", "--tenant", tenant, "--from", "1", "--to", "2", "--override",
               "--reason", "expected change") == 0
    with connect.tenant_scope(admin_conn, tenant):
        actor, reason = admin_conn.execute(
            "SELECT actor, reason FROM phase_b.publish_log WHERE tenant_id=%s AND outcome="
            "'overridden'", (tenant,)).fetchone()
    assert actor == getpass.getuser() and reason == "expected change"
