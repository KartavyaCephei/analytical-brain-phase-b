"""Step 7 publish gate (owner decision 19 Dec 2026, order b): a NEW model version becomes current
only after a passed replay of exactly that pair (or a logged override). Loading a version never
makes it current. Synthetic fixtures only."""
from __future__ import annotations

import uuid
from datetime import date

import pytest

from phase_b import cli
from phase_b import config
from phase_b.db import connect
from tests.conftest import admin_conn_to
from phase_b.flow import b1_load
from phase_b.offline import candidate, replay
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.test_step6_offline import AS_OF, FakeRunner, _payload

HMAC = "test-only-audit-hmac-key-placeholder"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", HMAC)


def _tenant() -> str:
    return f"t7g_{uuid.uuid4().hex[:10]}"


def _load_version(fx, pb_db, tenant):
    return w4.publish_doc(fx, pb_db, w4.doc_of(fx), tenant=tenant).version


def _current(fx, pb_db, tenant) -> int:
    conn = connect.connect_app(pb_db)
    try:
        return b1_load.load(conn, w4.user(tenant, w4.ALL_ROWS_ROLE[fx.name])).model_version
    finally:
        conn.close()


def _outcomes(admin_conn, tenant):
    with connect.tenant_scope(admin_conn, tenant):
        return [r[0] for r in admin_conn.execute(
            "SELECT outcome FROM phase_b.publish_log WHERE tenant_id=%s ORDER BY id", (tenant,))]


def _approve(admin_conn, tenant, qid="q1"):
    candidate.create_candidate(admin_conn, tenant, qid, "q", _payload(), fake_embed, as_of_date=AS_OF)
    candidate.approve(admin_conn, tenant, qid)


def _replay(admin_conn, tenant, fn=lambda v, p, d: 1, allow_empty=False):
    return replay.replay(admin_conn, tenant, 1, 2, FakeRunner(fn), default_as_of=AS_OF,
                         profile="p", allow_empty=allow_empty,
                         reason="role-only model change" if allow_empty else None,
                         actor="ops_user" if allow_empty else None)


# ---------- already true on main (step 6 follow-up); kept here as the step 7 contract ----------
def test_loaded_v2_is_not_current(fx, pb_db):
    t = _tenant()
    assert _load_version(fx, pb_db, t) == 1
    assert _load_version(fx, pb_db, t) == 2
    assert _current(fx, pb_db, t) == 1


def test_publish_without_a_replay_is_blocked(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 1, 2)
    assert _current(fx, pb_db, t) == 1 and _outcomes(admin_conn, t) == ["blocked"]


def test_publish_with_a_blocked_replay_is_blocked(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    _approve(admin_conn, t)
    assert _replay(admin_conn, t, lambda v, p, d: v).status == "blocked"
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 1, 2)
    assert _current(fx, pb_db, t) == 1


def test_publish_with_a_passed_replay_makes_v2_current(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    _approve(admin_conn, t)
    run = _replay(admin_conn, t)
    assert run.status == "passed" and run.compared == 1
    assert replay.publish(admin_conn, t, 1, 2) == "published"
    assert _current(fx, pb_db, t) == 2


def test_override_with_a_reason_makes_v2_current_and_is_logged(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    _approve(admin_conn, t)
    _replay(admin_conn, t, lambda v, p, d: v)
    out = replay.publish(admin_conn, t, 1, 2, override=replay.Override("someone", "known change"))
    assert out == "overridden" and _current(fx, pb_db, t) == 2
    with connect.tenant_scope(admin_conn, t):
        row = admin_conn.execute("SELECT actor, reason FROM phase_b.publish_log WHERE tenant_id=%s "
                                 "AND outcome='overridden'", (t,)).fetchone()
    assert row == ("someone", "known change")


def test_replay_with_zero_approved_questions_is_refused_by_default(fx, pb_db, admin_conn):
    """Item 7: a replay with no approved questions is refused by default (stable code)."""
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)

    def never(v, p, d):
        raise AssertionError("no question to run")
    run = replay.replay(admin_conn, t, 1, 2, never, default_as_of=AS_OF, profile="p")
    assert (run.status, run.compared, run.skipped) == ("blocked", 0, 0)
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 1, 2)
    assert _current(fx, pb_db, t) == 1


def test_replay_with_zero_approved_questions_allowed_with_owner_flag(fx, pb_db, admin_conn):
    """Item 7: an explicit owner flag plus a reason allows an empty replay; the run is stored
    as passed. Only publish() flips the gate (writes 'published' to publish_log)."""
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)

    def never(v, p, d):
        raise AssertionError("no question to run")
    run = replay.replay(admin_conn, t, 1, 2, never, default_as_of=AS_OF, profile="p",
                        allow_empty=True, reason="role-only model change", actor="ops_user")
    assert (run.status, run.compared, run.skipped) == ("passed", 0, 0)
    assert replay.publish(admin_conn, t, 1, 2) == "published"
    assert _current(fx, pb_db, t) == 2
    with connect.tenant_scope(admin_conn, t):
        row = admin_conn.execute(
            "SELECT outcome, actor, reason FROM phase_b.publish_log WHERE tenant_id=%s "
            "AND outcome='published'", (t,)).fetchone()
    assert row == ("published", None, None)


def test_replay_with_zero_approved_questions_refused_without_reason_and_actor(fx, pb_db,
                                                                             admin_conn):
    """Item 7: allow_empty without a non-empty reason AND actor is refused."""
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)

    def never(v, p, d):
        raise AssertionError("no question to run")
    run = replay.replay(admin_conn, t, 1, 2, never, default_as_of=AS_OF, profile="p",
                        allow_empty=True, reason="", actor="")
    assert run.status == "blocked"


# ---------- new in step 7: the gate is bound to the STORED version ----------
def test_publish_before_v2_is_loaded_is_blocked_and_a_later_load_is_not_current(
        fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t)
    assert _replay(admin_conn, t, allow_empty=True).status == "passed"         # nothing to compare: passes
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 1, 2)                   # v2 does not exist yet
    with pytest.raises(replay.PublishBlocked):                # an override cannot skip this
        replay.publish(admin_conn, t, 1, 2, override=replay.Override("someone", "why"))
    assert _outcomes(admin_conn, t) == ["blocked", "blocked"]
    _load_version(fx, pb_db, t)
    assert _current(fx, pb_db, t) == 1                        # load is not current


def test_a_replay_older_than_the_loaded_v2_does_not_count(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t)
    _replay(admin_conn, t, allow_empty=True)                                    # before v2 exists
    _load_version(fx, pb_db, t)
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 1, 2)
    assert _current(fx, pb_db, t) == 1
    _replay(admin_conn, t, allow_empty=True)                                    # a fresh replay of the stored v2
    assert replay.publish(admin_conn, t, 1, 2) == "published"
    assert _current(fx, pb_db, t) == 2


def test_publish_from_a_version_that_is_not_stored_is_blocked(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t)
    _load_version(fx, pb_db, t)
    replay.replay(admin_conn, t, 7, 2, FakeRunner(lambda v, p, d: 1), default_as_of=AS_OF,
                  profile="p")
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 7, 2)
    assert _current(fx, pb_db, t) == 1


# ---------- the refusing runner (only for a replay with 0 approved questions) ----------
def test_refusing_runner_raises_if_called():
    from phase_b.offline.refusing_runner import RUNNER
    with pytest.raises(RuntimeError):
        RUNNER.run(tenant_id="t", model_version=1, payload={}, as_of_date=date(2026, 1, 1))


def test_cli_replay_with_the_refusing_runner_and_zero_questions_is_refused(fx, pb_db, admin_conn):
    """Item 7: the CLI replay with no approved questions is refused by default."""
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    argv = ["replay", "--tenant", t, "--from", "1", "--to", "2", "--profile", "p",
            "--as-of", "2026-12-19", "--runner", "phase_b.offline.refusing_runner:RUNNER"]
    assert cli.main(argv, dbname=pb_db) == 3                        # blocked by the gate
    assert _current(fx, pb_db, t) == 1


def test_cli_replay_with_the_refusing_runner_and_one_question_is_blocked(fx, pb_db, admin_conn):
    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    _approve(admin_conn, t)
    argv = ["replay", "--tenant", t, "--from", "1", "--to", "2", "--profile", "p",
            "--as-of", "2026-12-19", "--runner", "phase_b.offline.refusing_runner:RUNNER"]
    with pytest.raises(RuntimeError):
        cli.main(argv, dbname=pb_db)
    assert cli.main(["publish", "--tenant", t, "--from", "1", "--to", "2"], dbname=pb_db) == 3
    assert _current(fx, pb_db, t) == 1


# ---------- item 6: publish gate race ----------
def test_two_concurrent_publishes_only_one_wins(fx, pb_db, admin_conn):
    """Two concurrent publishes of the same pair: the row lock serializes them, so only
    one valid publish wins. The other is blocked because the replay is no longer the
    latest after the stored version check, or because the version is already current."""
    import threading

    t = _tenant()
    _load_version(fx, pb_db, t), _load_version(fx, pb_db, t)
    _approve(admin_conn, t)
    _replay(admin_conn, t)  # passed replay

    conn_a = admin_conn_to(pb_db)
    conn_b = admin_conn_to(pb_db)
    try:
        results: list = []
        errors: list = []

        def publish_one(c):
            try:
                results.append(replay.publish(c, t, 1, 2))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        th_a = threading.Thread(target=publish_one, args=(conn_a,))
        th_b = threading.Thread(target=publish_one, args=(conn_b,))
        th_a.start()
        th_b.start()
        th_a.join()
        th_b.join()
    finally:
        conn_a.close()
        conn_b.close()

    published = [r for r in results if r == "published"]
    assert len(published) == 1, f"expected exactly one published, got results={results} errors={errors}"
    assert _current(fx, pb_db, t) == 2

    with connect.tenant_scope(admin_conn, t):
        outcomes = [r[0] for r in admin_conn.execute(
            "SELECT outcome FROM phase_b.publish_log WHERE tenant_id=%s AND outcome='published'",
            (t,)).fetchall()]
    assert len(outcomes) == 1, f"expected exactly one published log entry, got {outcomes}"
