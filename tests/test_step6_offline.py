"""Step 6 tests: verdicts (F1), candidates (F2/F3), replay (F4) and publish gate (F5).
Synthetic names only. A fake runner stands in for the engine (4c is not merged)."""
from __future__ import annotations

import uuid
from datetime import date

import pytest

from phase_b.db import connect
from phase_b.index import s2, s3
from phase_b.offline import candidate, replay, verdict
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed

AS_OF = date(2026, 3, 31)


def _tenant() -> str:
    return f"t6_{uuid.uuid4().hex[:10]}"


class FakeRunner:
    """run(...) -> fn(version, payload, as_of_date); records every call."""
    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def run(self, *, tenant_id, model_version, payload, as_of_date):
        self.calls.append((tenant_id, model_version, payload["view"], as_of_date))
        return self.fn(model_version, payload, as_of_date)


def _payload(view="view_x", members=("m.a",)):
    return {"view": view, "members": list(members), "filters": []}


def _seed(conn, tenant, qid, as_of=AS_OF, view="view_x"):
    candidate.create_candidate(conn, tenant, qid, f"question {qid}", _payload(view), fake_embed,
                               as_of_date=as_of)
    candidate.approve(conn, tenant, qid)


def _stage_versions(conn, tenant, *versions):
    """Store synthetic model versions (admin connection). Since step 7 the publish gate needs
    both versions of a pair to be loaded before the replay."""
    with connect.tenant_scope(conn, tenant):
        for v in versions:
            conn.execute("INSERT INTO phase_b.model_versions (tenant_id, version, manifest) "
                         "VALUES (%s, %s, '{}'::jsonb)", (tenant, v))


def _count(conn, tenant, table):
    with connect.tenant_scope(conn, tenant):
        return conn.execute(f"SELECT count(*) FROM phase_b.{table} WHERE tenant_id = %s",
                            (tenant,)).fetchone()[0]


# ---------- F1 verdicts ----------
def test_one_verdict_per_card_and_card_2_does_not_touch_card_1(app_conn):
    t = _tenant()
    verdict.record(app_conn, t, "u1", "turn_1", "card_1", "correct")
    verdict.record(app_conn, t, "u1", "turn_1", "card_2", "wrong_number")
    verdict.record(app_conn, t, "u1", "turn_1", "card_2", "wrong_time", note="dates")
    got = verdict.read_all(app_conn, t, "turn_1")
    assert got == {"card_1": "correct", "card_2": "wrong_time"}
    assert _count(app_conn, t, "verdicts") == 2


def test_unknown_verdict_is_refused_and_rating_is_optional(app_conn):
    t = _tenant()
    with pytest.raises(ValueError):
        verdict.record(app_conn, t, "u1", "turn_1", "card_1", "great")
    verdict.rate_turn(app_conn, t, "u1", "turn_1", 4)
    with pytest.raises(ValueError):
        verdict.rate_turn(app_conn, t, "u1", "turn_1", 9)


def test_verdicts_are_tenant_isolated(app_conn):
    a, b = _tenant(), _tenant()
    verdict.record(app_conn, a, "u1", "turn_1", "card_1", "correct")
    assert verdict.read_all(app_conn, b, "turn_1") == {}


# ---------- F2 / F3 candidates ----------
def test_candidate_needs_a_correct_verdict_then_approve_then_retire(app_conn):
    t = _tenant()
    verdict.record(app_conn, t, "u1", "turn_1", "card_1", "wrong_member")
    with pytest.raises(candidate.CandidateRefused):
        candidate.propose_from_verdict(app_conn, t, "card_1", "q text", _payload(), AS_OF, fake_embed)
    verdict.record(app_conn, t, "u1", "turn_1", "card_1", "correct")
    qid = candidate.propose_from_verdict(app_conn, t, "card_1", "q text", _payload(), AS_OF, fake_embed)
    with connect.tenant_scope(app_conn, t):
        status, payload, as_of = app_conn.execute(
            "SELECT status, payload, as_of_date FROM phase_b.approved_questions "
            "WHERE tenant_id=%s AND question_id=%s", (t, qid)).fetchone()
    assert (status, payload["approved"], as_of) == ("active", False, AS_OF)
    candidate.approve(app_conn, t, qid)
    candidate.retire(app_conn, t, qid)
    with pytest.raises(candidate.CandidateRefused):
        candidate.approve(app_conn, t, "no_such_question")
    with pytest.raises(candidate.CandidateRefused):
        candidate.retire(app_conn, t, "no_such_question")


# ---------- F4 replay ----------
def test_replay_runs_at_the_stored_as_of_date_and_has_no_false_regression(admin_conn):
    t = _tenant()
    _seed(admin_conn, t, "q1", as_of=date(2026, 3, 31))
    _seed(admin_conn, t, "q2", as_of=date(2026, 6, 30))
    # the answer depends only on as_of_date; today's date is never an input
    runner = FakeRunner(lambda v, p, d: {"period_end": d.isoformat(), "value": 10.0})
    run = replay.replay(admin_conn, t, 1, 2, runner, default_as_of=date(2099, 1, 1), profile="p1")
    assert run.status == "passed" and run.regressions == [] and run.compared == 2
    assert {c[3] for c in runner.calls} == {date(2026, 3, 31), date(2026, 6, 30)}
    assert {c[1] for c in runner.calls} == {1, 2}          # N and N+1
    assert _count(admin_conn, t, "replay_runs") == 1


def test_question_without_as_of_date_uses_the_run_date(admin_conn):
    t = _tenant()
    _seed(admin_conn, t, "q1", as_of=None)
    runner = FakeRunner(lambda v, p, d: d.isoformat())
    replay.replay(admin_conn, t, 1, 2, runner, default_as_of=AS_OF, profile="p1")
    assert {c[3] for c in runner.calls} == {AS_OF}


def test_float_noise_is_not_a_regression_but_a_changed_number_is(admin_conn):
    t = _tenant()
    _seed(admin_conn, t, "q1")
    ok = replay.replay(admin_conn, t, 1, 2, FakeRunner(
        lambda v, p, d: {"value": 1.0 if v == 1 else 1.0 + 1e-12}), default_as_of=AS_OF, profile="p")
    assert ok.status == "passed"
    bad = replay.replay(admin_conn, t, 1, 3, FakeRunner(
        lambda v, p, d: {"value": 1.0 if v == 1 else 2.0}), default_as_of=AS_OF, profile="p")
    assert bad.status == "blocked" and [r["question_id"] for r in bad.regressions] == ["q1"]


def test_retired_and_unapproved_entries_are_skipped(admin_conn):
    t = _tenant()
    _seed(admin_conn, t, "q_live")
    _seed(admin_conn, t, "q_old")
    candidate.retire(admin_conn, t, "q_old")
    candidate.create_candidate(admin_conn, t, "q_cand", "x", _payload(view="view_cand"), fake_embed,
                               as_of_date=AS_OF)                       # never approved
    runner = FakeRunner(lambda v, p, d: 1)
    run = replay.replay(admin_conn, t, 1, 2, runner, default_as_of=AS_OF, profile="p")
    assert run.compared == 1 and run.skipped == 2
    assert {c[2] for c in runner.calls} == {"view_x"} and len(runner.calls) == 2


# ---------- F5 publish gate ----------
def _blocked_run(conn, t):
    _stage_versions(conn, t, 1, 2)
    _seed(conn, t, "q1")
    return replay.replay(conn, t, 1, 2, FakeRunner(lambda v, p, d: {"value": v}),
                         default_as_of=AS_OF, profile="p")


def test_a_regression_blocks_publish_and_an_override_is_logged(admin_conn):
    t = _tenant()
    run = _blocked_run(admin_conn, t)
    assert run.status == "blocked"
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, t, 1, 2)
    for bad in ({"actor": "", "reason": "why"}, {"actor": "boss", "reason": "  "}):
        with pytest.raises(ValueError):
            replay.publish(admin_conn, t, 1, 2, override=replay.Override(**bad))
    out = replay.publish(admin_conn, t, 1, 2, override=replay.Override("boss", "known change"))
    assert out == "overridden"
    with connect.tenant_scope(admin_conn, t):
        rows = admin_conn.execute(
            "SELECT outcome, actor, reason, created_at FROM phase_b.publish_log "
            "WHERE tenant_id=%s ORDER BY id", (t,)).fetchall()
    assert [r[0] for r in rows] == ["blocked", "overridden"]
    assert rows[1][1:3] == ("boss", "known change") and rows[1][3] is not None


def test_publish_needs_a_passed_replay_of_the_same_pair(admin_conn):
    t = _tenant()
    _stage_versions(admin_conn, t, 1, 2, 3)
    with pytest.raises(replay.PublishBlocked):                 # no replay yet
        replay.publish(admin_conn, t, 1, 2)
    _seed(admin_conn, t, "q1")
    replay.replay(admin_conn, t, 1, 2, FakeRunner(lambda v, p, d: 1), default_as_of=AS_OF, profile="p")
    assert replay.publish(admin_conn, t, 1, 2) == "published"
    with pytest.raises(replay.PublishBlocked):                 # a different pair was not replayed
        replay.publish(admin_conn, t, 1, 3)


def test_app_role_cannot_write_the_publish_gate_tables(app_conn):
    import psycopg
    t = _tenant()
    for stmt in ("INSERT INTO phase_b.replay_runs (tenant_id, run_id, from_version, to_version, "
                 "status) VALUES (%s, 'r', 1, 2, 'passed')",
                 "INSERT INTO phase_b.publish_log (tenant_id, from_version, to_version, outcome) "
                 "VALUES (%s, 1, 2, 'published')"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(app_conn, t):
                app_conn.execute(stmt, (t,))


def test_a_failing_runner_records_a_blocked_run(admin_conn):
    t = _tenant()
    _stage_versions(admin_conn, t, 1, 2)
    _seed(admin_conn, t, "q1")
    replay.replay(admin_conn, t, 1, 2, FakeRunner(lambda v, p, d: 1), default_as_of=AS_OF, profile="p")

    def boom(v, p, d):
        raise RuntimeError("engine down")
    with pytest.raises(RuntimeError):
        replay.replay(admin_conn, t, 1, 2, FakeRunner(boom), default_as_of=AS_OF, profile="p")
    with pytest.raises(replay.PublishBlocked):          # the older passed run no longer counts
        replay.publish(admin_conn, t, 1, 2)


# ---------- SEC-10: S3 example with a restricted value ----------
def test_s3_example_with_a_restricted_value_is_not_given_to_b4(fx, admin_conn):
    doc = h.clone(h.read_doc(fx.model))
    w4.m_role_g(doc, fx)
    t = _tenant()
    with ReadOnlyRunner(fx.dsn, budget=300) as runner:
        s2.build_value_index(admin_conn, t, 1, doc, runner)
    dim = w4.text_dim_id(fx)
    first, second = w4.distinct_values(fx)[:2]
    for qid, val in (("q_ok", first), ("q_bad", second)):
        candidate.create_candidate(
            admin_conn, t, qid, "measure_a for segment_1",
            {"view": fx.meta["view"], "members": [w4.measure_id(fx)],
             "filters": [{"member": dim, "values": [val]}]}, fake_embed, as_of_date=AS_OF)
        candidate.approve(admin_conn, t, qid)
    q = fake_embed(["measure_a for segment_1"])[0]
    got = s3.search(admin_conn, t, 1, q, doc, w4.user(t, w4.ROLE_G))
    assert [g["question_id"] for g in got] == ["q_ok"]
