"""Step 6 tests: the thin admin CLI (approve, retire, replay, publish, override, delete-tenant)."""
from __future__ import annotations

import uuid
from datetime import date
from unittest.mock import Mock

import pytest

from phase_b import cli
from phase_b.db import connect
from phase_b.offline import candidate
from tests.fixtures.fake_embed import fake_embed
from tests.test_step6_offline import AS_OF, FakeRunner, _payload, _stage_versions

HMAC = "test-only-audit-hmac-key-placeholder"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", HMAC)


@pytest.fixture
def t(app_conn):
    tenant = f"t6c_{uuid.uuid4().hex[:10]}"
    candidate.create_candidate(app_conn, tenant, "q1", "question one", _payload(), fake_embed,
                               as_of_date=AS_OF)
    return tenant


def _status(conn, t, qid="q1"):
    with connect.tenant_scope(conn, t):
        return conn.execute("SELECT status, payload->>'approved' FROM phase_b.approved_questions "
                            "WHERE tenant_id=%s AND question_id=%s", (t, qid)).fetchone()


def run(pb_db, *argv, **kw):
    return cli.main(list(argv), dbname=pb_db, **kw)


def test_approve_then_retire(pb_db, app_conn, t):
    assert run(pb_db, "approve", "--tenant", t, "--question", "q1") == 0
    assert _status(app_conn, t) == ("active", "true")
    assert run(pb_db, "retire", "--tenant", t, "--question", "q1") == 0
    assert _status(app_conn, t)[0] == "retired"
    assert run(pb_db, "approve", "--tenant", t, "--question", "nope") == 2


def test_replay_then_publish_passes(pb_db, app_conn, admin_conn, t):
    _stage_versions(admin_conn, t, 1, 2)
    run(pb_db, "approve", "--tenant", t, "--question", "q1")
    r = FakeRunner(lambda v, p, d: 1)
    assert run(pb_db, "replay", "--tenant", t, "--from", "1", "--to", "2", "--profile", "p",
               "--as-of", "2026-03-31", runner=r) == 0
    assert run(pb_db, "publish", "--tenant", t, "--from", "1", "--to", "2") == 0


def test_publish_blocked_then_override_logged(pb_db, admin_conn, t):
    _stage_versions(admin_conn, t, 1, 2)
    run(pb_db, "approve", "--tenant", t, "--question", "q1")
    r = FakeRunner(lambda v, p, d: v)
    assert run(pb_db, "replay", "--tenant", t, "--from", "1", "--to", "2", "--profile", "p",
               "--as-of", "2026-03-31", runner=r) == 3          # regression: exit 3
    assert run(pb_db, "publish", "--tenant", t, "--from", "1", "--to", "2") == 3
    assert run(pb_db, "publish", "--tenant", t, "--from", "1", "--to", "2", "--override") == 2  # reason is required
    assert run(pb_db, "publish", "--tenant", t, "--from", "1", "--to", "2", "--override",
               "--reason", "expected") == 0
    with connect.tenant_scope(admin_conn, t):
        outcomes = [r[0] for r in admin_conn.execute(
            "SELECT outcome FROM phase_b.publish_log WHERE tenant_id=%s ORDER BY id", (t,))]
    assert outcomes == ["blocked", "overridden"]


def test_delete_tenant_needs_the_matching_confirm_and_uses_admin(pb_db, app_conn, t):
    lf = Mock()
    assert run(pb_db, "delete-tenant", "--tenant", t, "--confirm", "wrong", langfuse_delete=lf) == 2
    assert _status(app_conn, t) is not None
    assert run(pb_db, "delete-tenant", "--tenant", t, "--confirm", t, langfuse_delete=lf) == 0
    assert _status(app_conn, t) is None
    lf.assert_called_once_with(t)
    assert run(pb_db, "delete-tenant", "--tenant", "", "--confirm", "", langfuse_delete=lf) == 2
