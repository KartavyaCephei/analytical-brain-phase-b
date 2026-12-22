"""Step 4b tests, B5 clarify (plan "Step 4b detailed plan" section 4; spec 3.1 B5, 7.3, 7.5,
12.4, SEC-8). Clarify state write / resume (tenant + user match, expiry, one-time use,
model_version / policy_hash restart, option patch, free text) and the three pure detectors.
Data tests run on F-alpha and F-beta. No LLM call."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

import pytest

from phase_b.index import policy
from tests.fixtures import helpers as h

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.plan import ClarifyOption
from phase_b.db import connect
from phase_b.flow import b5_clarify as b5
from phase_b.flow.b5_clarify import ClarifyAnswer
from phase_b.index import s2
from tests.fixtures import world4a as w4
from tests.fixtures import world4b_clarify as wc

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
TTL = timedelta(minutes=LIMITS.clarify_ttl_minutes)

_PUBLISHED: dict[tuple[str, str], object] = {}


def _published(fx, pb_db, key: str = "base"):
    """One published tenant per (fixture, key) for this module (the loader runs once)."""
    k = (fx.name, key)
    if k not in _PUBLISHED:
        _PUBLISHED[k] = w4.publish_doc(fx, pb_db, w4.doc_of(fx))
    return _PUBLISHED[k]


def _ctx(fx, pb_db, key="base", user_id="user_1", attributes=None):
    pub = _published(fx, pb_db, key)
    return wc.load_ctx(pb_db, wc.user(pub.tenant, fx, user_id, attributes))


def _ir(fx) -> IRv1:
    return IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)],
                time=TimeRange(kind="relative", unit="month", n=1, anchor="to_date"))


def _options(fx) -> list[ClarifyOption]:
    return [
        ClarifyOption(label="opt_a", ir_patch={"dimensions": [w4.text_dim_id(fx)]}),
        ClarifyOption(label="opt_b", ir_patch={"time": {"anchor": "completed"}}),
    ]


def _write(app_conn, ctx, fx, sub="sq_1", options=None, paused=True, now=NOW) -> str:
    return b5.write_state(app_conn, ctx, turn_id="turn_1", sub_question_id=sub,
                          paused_ir=_ir(fx) if paused else None,
                          options=_options(fx) if options is None else options,
                          question_span="span_placeholder", now=now)


def _audit(app_conn, tenant) -> list[tuple]:
    with connect.tenant_scope(app_conn, tenant):
        return app_conn.execute(
            "SELECT event, user_id, payload FROM phase_b.security_audit "
            "WHERE event = 'clarify_mismatch' ORDER BY id").fetchall()


def _row(app_conn, tenant, state_id):
    with connect.tenant_scope(app_conn, tenant):
        return app_conn.execute(
            "SELECT user_id, payload, expires_at FROM phase_b.clarify_state "
            "WHERE tenant_id = %s AND clarify_state_id = %s", (tenant, state_id)).fetchone()


# ---------- write ----------
def test_write_state_row_and_id(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    a, b = _write(app_conn, ctx, fx), _write(app_conn, ctx, fx)
    assert a != b and len(a) >= 32                       # random, unguessable
    user_id, payload, expires_at = _row(app_conn, ctx.tenant_id, a)
    assert user_id == "user_1"
    assert expires_at == NOW + TTL
    state = b5.ClarifyState.model_validate(payload)
    assert state.user_id == "user_1" and state.model_version == ctx.model_version
    assert state.policy_hash == ctx.user.policy_hash and state.paused_ir == _ir(fx)
    assert state.turn_id == "turn_1" and state.sub_question_id == "sq_1"
    assert [o.label for o in state.options] == ["opt_a", "opt_b"]


def test_write_state_needs_aware_now(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    with pytest.raises(ValueError):
        _write(app_conn, ctx, fx, now=datetime(2026, 12, 19, 10, 0))


def test_write_state_refuses_duplicate_labels(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    dup = [ClarifyOption(label="same", ir_patch={}), ClarifyOption(label="same", ir_patch={})]
    with pytest.raises(ValueError):
        _write(app_conn, ctx, fx, options=dup)


# ---------- resume: happy paths ----------
def test_resume_option_by_index_runs_patched_ir(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "run_option"
    assert r.ir == _ir(fx).model_copy(update={"dimensions": [w4.text_dim_id(fx)]})
    assert r.sub_question_id == "sq_1" and r.turn_id == "turn_1"
    # one-time use: the state content is gone in the same transaction
    row = _row(app_conn, ctx.tenant_id, sid)
    assert row is None or "paused_ir" not in (row[1] or {})


def test_resume_option_by_label_merges_nested(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_label="opt_b"), now=NOW)
    assert r.outcome == "run_option"
    assert r.ir.time == TimeRange(kind="relative", unit="month", n=1, anchor="completed")


def test_resume_option_without_paused_ir_takes_full_patch(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    full = _ir(fx).model_dump(mode="json")
    sid = _write(app_conn, ctx, fx, paused=False,
                 options=[ClarifyOption(label="full", ir_patch=full)])
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "run_option" and r.ir == _ir(fx)


def test_resume_free_text_keeps_paused_context(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    before = _audit(app_conn, ctx.tenant_id)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(free_text="free_text_placeholder"), now=NOW)
    assert r.outcome == "free_text"
    assert r.free_text == "free_text_placeholder"
    assert r.paused_ir == _ir(fx) and r.question_span == "span_placeholder"
    assert r.ir is None
    assert _audit(app_conn, ctx.tenant_id) == before
    assert b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW).code \
        == "already_used"


def test_answer_needs_exactly_one_field():
    with pytest.raises(ValueError):
        ClarifyAnswer()
    with pytest.raises(ValueError):
        ClarifyAnswer(option_index=0, free_text="x")


# ---------- resume: (1) mismatch -> refused + one audit row ----------
def test_hijack_other_user_refused_with_one_audit_row(fx, pb_db, app_conn):
    owner = _ctx(fx, pb_db, user_id="user_2")
    sid = _write(app_conn, owner, fx)
    attacker = _ctx(fx, pb_db, user_id="user_1")
    before = _audit(app_conn, owner.tenant_id)
    r = b5.resume(app_conn, attacker, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "refused" and r.code == "invalid_clarify_state"
    assert r.ir is None and r.paused_ir is None and r.turn_id is None
    new = _audit(app_conn, owner.tenant_id)[len(before):]
    assert len(new) == 1
    event, user_id, payload = new[0]
    assert event == "clarify_mismatch" and user_id == "user_1"
    assert sid not in json.dumps(payload)                 # ids hashed, no free text
    assert payload["state_id_sha256"] == hashlib.sha256(sid.encode()).hexdigest()
    # the owner's state is untouched and still works
    r2 = b5.resume(app_conn, owner, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r2.outcome == "run_option"


def test_missing_and_foreign_state_are_indistinguishable(fx, pb_db, app_conn):
    owner = _ctx(fx, pb_db, user_id="user_2")
    sid = _write(app_conn, owner, fx)
    attacker = _ctx(fx, pb_db, user_id="user_1")
    foreign = b5.resume(app_conn, attacker, sid, ClarifyAnswer(option_index=0), now=NOW)
    missing = b5.resume(app_conn, attacker, "no_such_state_id", ClarifyAnswer(option_index=0),
                        now=NOW)
    assert foreign.model_dump() == missing.model_dump()


def test_other_tenant_refused_with_audit(fx, pb_db, app_conn):
    owner = _ctx(fx, pb_db)
    sid = _write(app_conn, owner, fx)
    other = _ctx(fx, pb_db, key="other_tenant")
    assert other.tenant_id != owner.tenant_id
    owner_before = _audit(app_conn, owner.tenant_id)
    before = _audit(app_conn, other.tenant_id)
    r = b5.resume(app_conn, other, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "refused" and r.code == "invalid_clarify_state"
    assert len(_audit(app_conn, other.tenant_id)) == len(before) + 1
    assert _audit(app_conn, owner.tenant_id) == owner_before
    assert _row(app_conn, owner.tenant_id, sid) is not None


def test_null_user_id_row_refused_with_audit(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    with connect.tenant_scope(app_conn, ctx.tenant_id):
        app_conn.execute("UPDATE phase_b.clarify_state SET user_id = NULL "
                         "WHERE tenant_id = %s AND clarify_state_id = %s", (ctx.tenant_id, sid))
    before = _audit(app_conn, ctx.tenant_id)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "refused" and r.code == "invalid_clarify_state"
    assert len(_audit(app_conn, ctx.tenant_id)) == len(before) + 1


def test_rls_other_tenant_cannot_see_row(fx, pb_db, app_conn):
    owner = _ctx(fx, pb_db)
    sid = _write(app_conn, owner, fx)
    other = _ctx(fx, pb_db, key="other_tenant")
    with connect.tenant_scope(app_conn, other.tenant_id):
        n = app_conn.execute("SELECT count(*) FROM phase_b.clarify_state "
                             "WHERE clarify_state_id = %s", (sid,)).fetchone()[0]
    assert n == 0
    with connect.tenant_scope(app_conn, owner.tenant_id):
        n = app_conn.execute("SELECT count(*) FROM phase_b.clarify_state "
                             "WHERE clarify_state_id = %s", (sid,)).fetchone()[0]
    assert n == 1


# ---------- resume: (2) expired, (3) used ----------
def test_expired_refused_without_audit(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    before = _audit(app_conn, ctx.tenant_id)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW + TTL)
    assert r.outcome == "refused" and r.code == "expired"
    assert _audit(app_conn, ctx.tenant_id) == before


def test_replay_of_used_state_refused_without_audit(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    assert b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW).outcome \
        == "run_option"
    before = _audit(app_conn, ctx.tenant_id)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=1), now=NOW)
    assert r.outcome == "refused" and r.code == "already_used"
    assert r.ir is None
    assert _audit(app_conn, ctx.tenant_id) == before


def test_replay_by_other_user_after_use_is_still_a_mismatch(fx, pb_db, app_conn):
    owner = _ctx(fx, pb_db, user_id="user_2")
    sid = _write(app_conn, owner, fx)
    b5.resume(app_conn, owner, sid, ClarifyAnswer(option_index=0), now=NOW)
    attacker = _ctx(fx, pb_db, user_id="user_1")
    before = _audit(app_conn, owner.tenant_id)
    r = b5.resume(app_conn, attacker, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.code == "invalid_clarify_state"
    assert len(_audit(app_conn, owner.tenant_id)) == len(before) + 1


def test_concurrent_double_resume_is_used_not_mismatch(fx, pb_db, app_conn):
    """A second resume that waits on the row lock of the first sees 'already_used' (no audit),
    never 'not found' (which would write a false clarify_mismatch row)."""
    import threading

    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    before = _audit(app_conn, ctx.tenant_id)
    other = connect.connect_app(pb_db)
    out: dict = {}
    try:
        with connect.tenant_scope(app_conn, ctx.tenant_id):
            row = app_conn.execute(
                "SELECT user_id, expires_at FROM phase_b.clarify_state WHERE tenant_id = %s "
                "AND clarify_state_id = %s FOR UPDATE", (ctx.tenant_id, sid)).fetchone()
            b5._consume(app_conn, ctx.tenant_id, sid, row[0], row[1])
            t = threading.Thread(target=lambda: out.setdefault(
                "r", b5.resume(other, ctx, sid, ClarifyAnswer(option_index=0), now=NOW)))
            t.start()
            t.join(timeout=1.0)
            assert t.is_alive()                           # blocked on the row lock
        t.join(timeout=10.0)
        assert not t.is_alive()
    finally:
        other.close()
    assert out["r"].code == "already_used"
    assert _audit(app_conn, ctx.tenant_id) == before


# ---------- resume: (4) restart ----------
def test_model_version_change_restarts_only_that_card(fx, pb_db, app_conn):
    pub = _published(fx, pb_db, key="republish")
    old = wc.load_ctx(pb_db, wc.user(pub.tenant, fx))
    s1 = _write(app_conn, old, fx, sub="sq_1")
    s2_id = _write(app_conn, old, fx, sub="sq_2")
    sibling_before = _row(app_conn, old.tenant_id, s2_id)
    w4.publish_doc(fx, pb_db, w4.doc_of(fx), tenant=pub.tenant)       # next model version
    w4.release_version(pb_db, pub.tenant, old.model_version, old.model_version + 1)
    new = wc.load_ctx(pb_db, wc.user(pub.tenant, fx))
    assert new.model_version == old.model_version + 1
    r = b5.resume(app_conn, new, s1, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "restart" and r.code == "model_version_changed"
    assert r.sub_question_id == "sq_1" and r.ir is None
    assert r.paused_ir == _ir(fx) and r.question_span == "span_placeholder"
    assert _row(app_conn, old.tenant_id, s2_id) == sibling_before      # sibling not affected
    assert b5.resume(app_conn, new, s1, ClarifyAnswer(option_index=0), now=NOW).code \
        == "already_used"


def test_policy_hash_change_restarts(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    s1 = _write(app_conn, ctx, fx, sub="sq_1")
    s2_id = _write(app_conn, ctx, fx, sub="sq_2")
    changed = _ctx(fx, pb_db, attributes={"attr_placeholder": ["v_1"]})
    assert changed.user.policy_hash != ctx.user.policy_hash
    r = b5.resume(app_conn, changed, s1, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "restart" and r.code == "policy_hash_changed"
    r2 = b5.resume(app_conn, ctx, s2_id, ClarifyAnswer(option_index=0), now=NOW)
    assert r2.outcome == "run_option" and r2.sub_question_id == "sq_2"


# ---------- resume: (5) option errors ----------
def test_invalid_patch_is_an_error(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    bad = [ClarifyOption(label="bad", ir_patch={"measures": []}),
           ClarifyOption(label="unknown_key", ir_patch={"not_a_field": 1})]
    sid = _write(app_conn, ctx, fx, options=bad)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=0), now=NOW)
    assert r.outcome == "error" and r.code == "invalid_option_patch" and r.ir is None
    sid2 = _write(app_conn, ctx, fx, options=bad)
    r2 = b5.resume(app_conn, ctx, sid2, ClarifyAnswer(option_label="unknown_key"), now=NOW)
    assert r2.outcome == "error" and r2.code == "invalid_option_patch"


def test_unknown_option_refused_and_state_kept(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=7), now=NOW)
    assert r.outcome == "refused" and r.code == "unknown_option"
    r = b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_label="no_such_label"), now=NOW)
    assert r.code == "unknown_option"
    assert b5.resume(app_conn, ctx, sid, ClarifyAnswer(option_index=1), now=NOW).outcome \
        == "run_option"


def test_consume_zero_rows_fails_closed(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    _, _, expires_at = _row(app_conn, ctx.tenant_id, sid)
    with pytest.raises(b5.ConsumeFailed):
        with connect.tenant_scope(app_conn, ctx.tenant_id):
            b5._consume(app_conn, ctx.tenant_id, sid, "user_1",
                        expires_at + timedelta(seconds=1))           # matches 0 rows
    assert "paused_ir" in _row(app_conn, ctx.tenant_id, sid)[1]


@pytest.mark.parametrize("answer", [ClarifyAnswer(option_index=0),
                                    ClarifyAnswer(free_text="free_text_placeholder")])
def test_resume_zero_row_consume_is_an_error_without_partial_state(fx, pb_db, app_conn,
                                                                    monkeypatch, answer):
    ctx = _ctx(fx, pb_db)
    sid = _write(app_conn, ctx, fx)
    before_row = _row(app_conn, ctx.tenant_id, sid)
    before_audit = _audit(app_conn, ctx.tenant_id)
    real = b5._consume
    monkeypatch.setattr(b5, "_consume", lambda conn, t, s, u, e: real(
        conn, t, s, u, e + timedelta(seconds=1)))                    # forced 0-row update
    r = b5.resume(app_conn, ctx, sid, answer, now=NOW)
    assert r.outcome == "error" and r.code == "consume_failed"
    assert r.ir is None and r.paused_ir is None and r.free_text is None and r.turn_id is None
    assert _row(app_conn, ctx.tenant_id, sid) == before_row          # state not changed
    assert _audit(app_conn, ctx.tenant_id) == before_audit


def test_merge_patch_rfc7396():
    assert b5.merge_patch({"a": 1, "b": {"c": 2, "d": 3}}, {"b": {"c": None, "e": 4}, "f": [1]}) \
        == {"a": 1, "b": {"d": 3, "e": 4}, "f": [1]}
    assert b5.merge_patch({"a": [1, 2]}, {"a": [3]}) == {"a": [3]}


# ---------- detector: role-playing tie ----------
def _tie_setup(fx, pb_db, app_conn, primary_role: int | None):
    first, second = wc.role_pair(fx)
    primary = None if primary_role is None else (first, second)[primary_role]
    pub = w4.publish_doc(fx, pb_db, wc.role_pair_doc(fx, primary=primary), index=True)
    u = wc.user(pub.tenant, fx)
    value = w4.distinct_values(fx)[0]
    matches = {d: s2.lookup_values(d, value, pub.manifest, u, None, conn=app_conn,
                                   tenant_id=pub.tenant, version=pub.version)
               for d in (first, second)}
    assert all(value in v for v in matches.values())      # the value is in both roles (S2)
    ir = IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)],
              filters=[Filter(member=first, op="eq", values=[value])])
    return pub, ir, matches, first, second, value, u


def _blocked_setup(fx, pb_db, *, n: int, primary: int | None, blocked: int, filter_on: int):
    """Role group of n roles; the user's extra role blocks role `blocked`. `matches` is NOT
    policy-filtered (the value is reported for every role): the detector must apply policy."""
    ids = wc.role_ids(fx, n)
    doc = wc.role_pair_doc(fx, n=n, primary=None if primary is None else ids[primary],
                           blocked=ids[blocked])
    value = w4.distinct_values(fx)[0]
    # Independent constant dimensions isolate the role-selection policy.
    # Copies of one physical column are all blocked by lineage.
    literal = "'" + value.replace("'", "''") + "'"
    for mid in ids:
        ds, name = mid.split(".", 1)
        h.field(doc, ds, name)["expression"]["sql"] = literal
    pub = w4.publish_doc(fx, pb_db, doc)
    u = wc.user(pub.tenant, fx, extra_roles=(wc.ROLE_BLOCK,))
    matches = {d: [value] for d in ids}
    ir = IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)],
              filters=[Filter(member=ids[filter_on], op="eq", values=[value])])
    return pub, ir, matches, ids, value, u


def _shown(member_id: str) -> str:
    """The business name that a user sees for an id without a synonym (v1.1 NAM)."""
    return member_id.split(":")[-1].split(".")[-1].replace("_", " ").capitalize()


def test_role_playing_tie_without_primary_clarifies(fx, pb_db, app_conn):
    pub, ir, matches, first, second, value, u = _tie_setup(fx, pb_db, app_conn, None)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "clarify"
    assert sorted(tie.members) == sorted([first, second])
    assert [o.label for o in tie.options] == [_shown(m) for m in sorted([first, second])]
    for o, member in zip(tie.options, sorted([first, second])):
        patched = IRv1.model_validate(b5.merge_patch(ir.model_dump(mode="json"), o.ir_patch))
        assert patched.filters == [Filter(member=member, op="eq", values=[value])]


def test_role_playing_with_primary_does_not_clarify(fx, pb_db, app_conn):
    pub, ir, matches, first, second, value, u = _tie_setup(fx, pb_db, app_conn, 1)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "primary" and tie.options == [] and tie.primary == second
    patched = IRv1.model_validate(b5.merge_patch(ir.model_dump(mode="json"), tie.ir_patch))
    assert patched.filters == [Filter(member=second, op="eq", values=[value])]


def test_role_playing_value_in_one_role_only_does_not_clarify(fx, pb_db, app_conn):
    pub, ir, matches, first, second, value, u = _tie_setup(fx, pb_db, app_conn, None)
    matches[second] = []
    assert b5.role_playing_tie(pub.manifest, ir, matches, u).kind == "none"


def test_no_role_playing_pair_in_base_model(fx, pb_db, app_conn):
    pub = _published(fx, pb_db)
    value = w4.distinct_values(fx)[0]
    ir = IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)],
              filters=[Filter(member=w4.text_dim_id(fx), op="eq", values=[value])])
    tie = b5.role_playing_tie(pub.manifest, ir, {w4.text_dim_id(fx): [value]},
                              wc.user(pub.tenant, fx))
    assert tie.kind == "none"


def _patched_member(ir: IRv1, patch: dict) -> str:
    return IRv1.model_validate(b5.merge_patch(ir.model_dump(mode="json"), patch)).filters[0].member


def test_role_tie_blocked_role_excluded_uses_the_allowed_role(fx, pb_db):
    # 2 roles, no primary, second blocked; the filter names the blocked role
    pub, ir, matches, ids, value, u = _blocked_setup(fx, pb_db, n=2, primary=None, blocked=1,
                                                     filter_on=1)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "only_allowed" and tie.options == []
    assert tie.chosen == ids[0] and tie.primary is None
    assert ids[1] not in tie.members
    assert _patched_member(ir, tie.ir_patch) == ids[0]


def test_role_tie_blocked_primary_is_ignored(fx, pb_db):
    # 2 roles, the primary (second) is blocked -> the allowed first role, not the primary
    pub, ir, matches, ids, value, u = _blocked_setup(fx, pb_db, n=2, primary=1, blocked=1,
                                                     filter_on=0)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "only_allowed" and tie.chosen == ids[0] and tie.primary is None
    assert _patched_member(ir, tie.ir_patch) == ids[0]


def test_role_tie_blocked_primary_of_three_clarifies_among_allowed(fx, pb_db):
    pub, ir, matches, ids, value, u = _blocked_setup(fx, pb_db, n=3, primary=2, blocked=2,
                                                     filter_on=2)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "clarify" and tie.primary is None
    assert [o.label for o in tie.options] == [_shown(m) for m in sorted(ids[:2])]
    assert ids[2] not in tie.members
    assert [_patched_member(ir, o.ir_patch) for o in tie.options] == sorted(ids[:2])


def test_role_tie_options_never_list_a_blocked_role(fx, pb_db):
    pub, ir, matches, ids, value, u = _blocked_setup(fx, pb_db, n=3, primary=None, blocked=1,
                                                     filter_on=0)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "clarify"
    assert [o.label for o in tie.options] == [_shown(m) for m in sorted([ids[0], ids[2]])]
    assert ids[1] not in tie.members
    assert all(ids[1] not in json.dumps(o.ir_patch) for o in tie.options)


def test_role_tie_allowed_primary_still_wins_with_a_blocked_role(fx, pb_db):
    pub, ir, matches, ids, value, u = _blocked_setup(fx, pb_db, n=3, primary=2, blocked=1,
                                                     filter_on=0)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, u)
    assert tie.kind == "primary" and tie.primary == ids[2] and tie.chosen == ids[2]
    assert ids[1] not in tie.members


def test_role_tie_same_model_without_block_still_clarifies(fx, pb_db):
    # control: the same 2-role model and matches, user without the blocking role
    pub, ir, matches, ids, value, _ = _blocked_setup(fx, pb_db, n=2, primary=None, blocked=1,
                                                     filter_on=0)
    tie = b5.role_playing_tie(pub.manifest, ir, matches, wc.user(pub.tenant, fx))
    assert tie.kind == "clarify" and [o.label for o in tie.options] == [_shown(m) for m in sorted(ids)]


# ---------- detector: open current period (owner Q4) ----------
_OPEN = TimeRange(kind="relative", unit="month", n=1, anchor="to_date")


def test_open_period_day_3_without_year_asks():
    start = date(2026, 3, 1)
    opts = b5.open_period_ambiguity(date(2026, 3, 3), _OPEN, start, names_year=False)
    assert opts is not None and len(opts) == 2
    current, previous = opts
    assert current.ir_patch == {}
    assert previous.ir_patch["time"]["anchor"] == "completed"
    assert TimeRange.model_validate(
        b5.merge_patch(_OPEN.model_dump(mode="json"), previous.ir_patch["time"])).anchor \
        == "completed"


def test_open_period_day_3_with_year_does_not_ask():
    assert b5.open_period_ambiguity(date(2026, 3, 3), _OPEN, date(2026, 3, 1),
                                    names_year=True) is None


def test_open_period_day_10_does_not_ask():
    assert b5.open_period_ambiguity(date(2026, 3, 10), _OPEN, date(2026, 3, 1),
                                    names_year=False) is None


def test_open_period_boundary_is_config():
    n = LIMITS.open_period_clarify_days
    start = date(2026, 1, 1)
    assert b5.open_period_ambiguity(start + timedelta(days=n - 1), _OPEN, start,
                                    names_year=False) is not None
    assert b5.open_period_ambiguity(start + timedelta(days=n), _OPEN, start,
                                    names_year=False) is None


def test_open_period_only_for_open_to_date_periods():
    completed = TimeRange(kind="relative", unit="month", n=1, anchor="completed")
    week = TimeRange(kind="relative", unit="week", n=1, anchor="to_date")
    absolute = TimeRange(kind="absolute", start=date(2026, 3, 1), end=date(2026, 4, 1))
    for tr in (completed, week, absolute, None):
        assert b5.open_period_ambiguity(date(2026, 3, 3), tr, date(2026, 3, 1),
                                        names_year=False) is None


# ---------- detector: which active card (spec 7.5, owner Q12) ----------
def test_which_card():
    assert b5.which_card([]).kind == "none"
    one = b5.which_card([("sq_1", "label_1")])
    assert one.kind == "single" and one.card_id == "sq_1" and one.options == []
    two = b5.which_card([("sq_1", "label_1"), ("sq_2", "label_2")])
    assert two.kind == "clarify" and two.card_ids == ["sq_1", "sq_2"]
    assert [o.label for o in two.options] == ["label_1", "label_2"]



def test_role_tie_shared_physical_column_blocks_all_roles(fx, pb_db):
    ids = wc.role_ids(fx, 2)
    doc = wc.role_pair_doc(fx, blocked=ids[1])
    pub = w4.publish_doc(fx, pb_db, doc)
    user = wc.user(pub.tenant, fx, extra_roles=(wc.ROLE_BLOCK,))
    value = w4.distinct_values(fx)[0]
    ir = IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)],
              filters=[Filter(member=ids[0], op="eq", values=[value])])
    assert b5.role_playing_tie(pub.manifest, ir, {d: [value] for d in ids}, user).kind == "none"
    assert not set(ids).intersection(policy.member_views(pub.manifest, user))
