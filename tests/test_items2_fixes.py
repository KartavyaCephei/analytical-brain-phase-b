"""Task 2: the faults of the second review (failed lookups, empty results, refused questions, the reasons of the gate, the
live version, the rights of the runtime role, other clones, limits, the split of the dates). Synthetic names only."""
from __future__ import annotations

import dataclasses
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.types.json import Jsonb

from phase_b import cli
from phase_b.contracts.ir import Compare, Filter
from phase_b.contracts.plan import CrossFactCombine
from phase_b.db import connect
from phase_b.engine.cube import engine as cube_engine
from phase_b.flow import b7_gates, dates
from phase_b.offline import candidate, confirmed, replay, verdict
from phase_b.offline.replay import Override, PlanRunRefused
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from tests.fixtures import helpers as h
from tests.fixtures.fake_embed import fake_embed
from tests.step3b_common import ref
from tests.test_step3c_crossview import EK_B, EK_C, SHARED
from tests.test_items2_confirmed import (Fake, _env, add, beta, blocked, check, cli_, files,  # noqa: F401
                                         live_v1_with_a_number, number, pass_replay, rows)
from tests.test_items2_runner import (AS_OF, CH, FLOWS, IN_2024, MD, MG, PAYLOAD, absolute, approved, beta_doc,
                                      changed_doc, cube_world, engine_runner, ir, load, plan, run, same)

CHAN_1 = Filter(member=CH, op="eq", values=["chan_1"])


@pytest.fixture(scope="module")
def world(pb_db, fixture_beta):
    with cube_world(fixture_beta, pb_db) as w:
        yield w


def replay_of(conn, tenant, runner, from_v=1, to_v=2, **kw):
    return replay.replay(conn, tenant, from_v, to_v, runner, default_as_of=AS_OF, profile="p", **kw)


def tenant_with(conn, *questions):
    """A client with approved questions; a question is (id, stored plan or None)."""
    tenant = f"t2f_{uuid.uuid4().hex[:10]}"
    for qid, stored in questions:
        approved(conn, tenant, stored, qid)
    return tenant


class ByPlan:
    """A runner: `answers[plan["id"]]` is the rows, or an exception, or a function of the version."""

    def __init__(self, **answers):
        self.answers = answers

    def run(self, *, tenant_id, model_version, payload, as_of_date):
        out = self.answers[payload["plan"]["id"]]
        out = out(model_version) if callable(out) else out
        if isinstance(out, Exception):
            raise out
        return {"columns": ["m"], "rows": out}


# ---------------------------------------------------------------- fault 1: a failed lookup is not "no value"
def _timeout():
    return ReadOnlyViolation("statement_timeout")


def _down():
    return LoaderRefusal("fabric_connect_failed")


@pytest.mark.parametrize("error, only_lookup, code", [
    (_timeout, True, "statement_timeout"), (_down, False, "fabric_connect_failed")], ids=["timeout", "no_connection"])
def test_prn6_a_failed_lookup_of_a_filter_value_blocks_the_replay(world, admin_conn, monkeypatch, error, only_lookup, code):
    """PRN-6: v2 calculates another number, and no lookup works: the replay may not pass with "nothing found" twice."""
    first = load(world)
    load(world, changed_doc(world.dsn), first.tenant)
    approved(admin_conn, first.tenant, plan(ir(filters=[CHAN_1])))
    real = world.wh.run

    def failing(sql, params=None, **kw):
        if only_lookup and "SUM(" in sql.upper():
            return real(sql, params, **kw)
        raise error()
    monkeypatch.setattr(world.wh, "run", failing)
    done = replay_of(admin_conn, first.tenant, engine_runner(world))
    assert (done.status, done.compared, done.refused) == ("blocked", 0, 1)
    assert done.regressions == [{"question_id": "q1", "code": code, "version": 1}]


def test_cnf6_a_number_whose_lookup_is_refused_could_not_run(world, admin_conn):
    """CNF-6, PUG-5: in the load window of the warehouse a number with a filter is not_run, not wrong."""
    doc = beta_doc(world.dsn)
    h.tenant(doc)["warehouse_policy"]["load_windows"] = ["00:00-23:59"]
    pub = load(world, doc)
    confirmed.store(admin_conn, pub.tenant, number(filters=[CHAN_1]))
    [got] = confirmed.check(admin_conn, pub.tenant, 1, engine_runner(world)).results
    assert (got.status, got.code) == ("not_run", "load_window")


@pytest.mark.parametrize("empty", [[], [[None]], [[None, None]]], ids=["no_rows", "empty_total", "empty_sides"])
def test_prn7_empty_on_both_sides_is_not_a_comparison(admin_conn, empty):
    """Nothing on both sides proves nothing: counted apart; when nothing else was compared, the replay is blocked, and
    only the rule of an empty replay (reason and name) lets it pass."""
    tenant = tenant_with(admin_conn, ("q1", {"id": "a"}))
    done = replay_of(admin_conn, tenant, ByPlan(a=empty))
    assert (done.status, done.compared, done.empty) == ("blocked", 0, 1)
    assert done.regressions == [{"reason": "nothing_compared"}]
    assert replay_of(admin_conn, tenant, ByPlan(a=empty), allow_empty=True).status == "blocked"
    done = replay_of(admin_conn, tenant, ByPlan(a=empty), allow_empty=True, reason="why", actor="someone")
    assert (done.status, done.compared, done.empty) == ("passed", 0, 1)
    assert rows(admin_conn, "replay_runs", tenant, "status, compared, empty, actor, reason")[-1] == \
        ("passed", 0, 1, "someone", "why")


def test_prn7_an_empty_question_beside_a_compared_one_passes_and_is_counted(admin_conn):
    tenant = tenant_with(admin_conn, ("q1", {"id": "a"}), ("q2", {"id": "b"}))
    done = replay_of(admin_conn, tenant, ByPlan(a=[], b=[[5.0]]))
    assert (done.status, done.compared, done.empty) == ("passed", 1, 1)


def test_prn7_empty_on_one_side_only_is_a_regression(admin_conn):
    tenant = tenant_with(admin_conn, ("q1", {"id": "a"}))
    done = replay_of(admin_conn, tenant, ByPlan(a=lambda version: [] if version == 2 else [[5.0]]))
    assert (done.status, done.compared, done.empty) == ("blocked", 1, 0)


# ---------------------------------------------------------------- fault 5: one refused question
def test_prn6_a_refused_question_is_named_and_the_others_run(admin_conn):
    """The run keeps the question id and the code of each refusal, and is blocked, also with allow_empty."""
    tenant = tenant_with(admin_conn, ("q1", {"id": "a"}), ("q2", {"id": "b"}), ("q3", {"id": "c"}))
    runner = ByPlan(a=PlanRunRefused("no_stored_plan"), b=[[5.0]],
                    c=lambda version: PlanRunRefused("load_window") if version == 2 else [[1.0]])
    for kw in ({}, {"allow_empty": True, "reason": "why", "actor": "someone"}):
        done = replay_of(admin_conn, tenant, runner, **kw)
        assert (done.status, done.compared, done.refused) == ("blocked", 1, 2)
        assert done.regressions == [{"question_id": "q1", "code": "no_stored_plan", "version": 1},
                                    {"question_id": "q3", "code": "load_window", "version": 2}]
        assert rows(admin_conn, "replay_runs", tenant, "regressions")[-1][0] == done.regressions


# ---------------------------------------------------------------- fault 2: all reasons, all counts
def _wrong_everywhere(beta, conn):
    """v1 live, v2 loaded; the replay has a regression and a refusal; one number is wrong and two could not run."""
    beta.load()
    add(conn, beta)
    for _ in range(2):
        add(conn, beta, measure="flows_b.no_such_measure")
    beta.load()
    for qid in ("q1", "q2"):
        approved(conn, beta.id, {"id": qid}, qid)
    replay_of(conn, beta.id, ByPlan(q1=lambda version: [[float(version)]], q2=PlanRunRefused("load_window")))
    check(conn, beta, 2, Fake(1.0))


PARTS = ("1 question gives another result", "1 question could not run (load_window: 1)", "1 number is wrong",
         "2 numbers could not run (member_not_found: 2)")


def test_pug5_the_blocked_text_and_the_override_show_every_reason(beta, admin_conn, capsys):
    """PUG-5: who overrides the replay also accepts the numbers, so both are shown, before and after."""
    _wrong_everywhere(beta, admin_conn)
    argv = ("publish", "--tenant", beta.id, "--from", "1", "--to", "2")
    assert cli_(beta, *argv) == 3
    err = capsys.readouterr().err
    assert all(part in err for part in PARTS), err
    assert cli_(beta, *argv, "--override", "--reason", "known") == 0
    out = capsys.readouterr().out
    assert "overridden" in out and all(part in out for part in PARTS), out


def test_pug4_missing_runs_are_shown_together(beta, admin_conn):
    beta.load()
    add(admin_conn, beta)
    beta.load()
    with pytest.raises(replay.PublishBlocked) as e:
        replay.publish(admin_conn, beta.id, 1, 2, override=Override("someone", "why"))
    assert "no replay" in str(e.value) and "no check of the confirmed numbers" in str(e.value)


def test_cnf9_allow_empty_on_the_command_line(beta, admin_conn, capsys):
    """Decision 5: without approved questions the replay needs --allow-empty with a reason; the name is the login user."""
    import getpass
    beta.load(), beta.load()
    argv = ("replay", "--tenant", beta.id, "--from", "1", "--to", "2", "--profile", "p", "--as-of", "2025-03-31")
    assert cli_(beta, *argv, runner=ByPlan()) == 3
    assert "no_approved_questions" in capsys.readouterr().out
    assert cli_(beta, *argv, "--allow-empty", runner=ByPlan()) == 2
    assert cli_(beta, *argv, "--allow-empty", "--reason", "only roles changed", runner=ByPlan()) == 0
    assert rows(admin_conn, "replay_runs", beta.id, "status, actor, reason")[-1] == \
        ("passed", getpass.getuser(), "only roles changed")
    assert cli_(beta, "publish", "--tenant", beta.id, "--from", "1", "--to", "2") == 0 and beta.served() == 2


def test_cnf9_the_replay_prints_what_was_not_compared(beta, admin_conn, capsys):
    beta.load(), beta.load()
    for qid in ("q1", "q2", "q3"):
        approved(admin_conn, beta.id, {"id": qid}, qid)
    argv = ("replay", "--tenant", beta.id, "--from", "1", "--to", "2", "--profile", "p", "--as-of", "2025-03-31")
    assert cli_(beta, *argv, runner=ByPlan(q1=[], q2=PlanRunRefused("load_window"), q3=[[1.0]])) == 3
    out = capsys.readouterr().out
    assert "compared 1" in out and "empty on both sides 1" in out and "could not run 1" in out
    assert "q2 load_window" in out


# ---------------------------------------------------------------- the plan of a card that a person marked as correct
def _saved_turn(beta, conn, *, user="user_1", with_base=True):
    """A saved turn with one data card, as S4 stores it."""
    turn_id = uuid.uuid4().hex
    base = ir(filters=[CHAN_1]).model_dump(mode="json") if with_base else None
    payload = {"turn_id": turn_id, "cards": [{"sub_question_id": "sq_1", "route": "data", "status": "ok",
                                              "label": "the words", "base": base, "irs": [], "runs": []}]}
    with connect.tenant_scope(conn, beta.id):
        conn.execute("INSERT INTO phase_b.session_turns (tenant_id, turn_id, session_id, user_id, payload) "
                     "VALUES (%s, %s, 's1', %s, %s)", (beta.id, turn_id, user, Jsonb(payload)))
    return turn_id


@pytest.mark.parametrize("saved, has_plan", [({}, True), ({"with_base": False}, False), ({"user": "other"}, False)],
                         ids=["one_plan", "card_without_base", "turn_of_another_user"])
def test_prn8_a_correct_card_brings_its_plan(beta, app_conn, admin_conn, saved, has_plan):
    """PRN-8: the saved turn of the user holds the plan of a card with one query: the candidate gets it."""
    beta.load()
    turn_id = _saved_turn(beta, app_conn, **saved)
    verdict.record(app_conn, beta.id, "user_1", turn_id, f"{turn_id}:sq_1", "correct")
    qid = candidate.propose_from_verdict(app_conn, beta.id, f"{turn_id}:sq_1", "text", PAYLOAD, AS_OF, fake_embed)
    [(stored, payload)] = rows(admin_conn, "approved_questions", beta.id, "plan, payload")
    assert "plan" not in payload and qid
    if not has_plan:
        assert stored is None
        return
    assert (stored["route"], len(stored["query_plans"])) == ("data", 1)
    assert stored["query_plans"][0] == ir(filters=[CHAN_1]).model_dump(mode="json")


def test_prn8_the_plan_of_a_saved_turn_runs(world, app_conn, admin_conn):
    """PRN-8, PRN-1: the stored plan of a candidate gives the number of the reference SQL."""
    pub = load(world)
    client = SimpleNamespace(id=pub.tenant)
    turn_id = _saved_turn(client, app_conn)
    verdict.record(app_conn, pub.tenant, "user_1", turn_id, f"{turn_id}:sq_1", "correct")
    candidate.propose_from_verdict(app_conn, pub.tenant, f"{turn_id}:sq_1", "text", PAYLOAD, AS_OF, fake_embed)
    [(stored,)] = rows(admin_conn, "approved_questions", pub.tenant, "plan")
    same(run(world, pub, stored)["rows"],
         ref(world.dsn, f"SELECT SUM(amount_b) {FLOWS} AND {IN_2024} AND channel_b = 'chan_1'"))


# ---------------------------------------------------------------- answer 1: from the live version, to a newer one
def test_pug3_publish_starts_from_the_live_version_only(beta, admin_conn):
    beta.load(), beta.load(), beta.load()
    pass_replay(admin_conn, beta, 2, 2)
    blocked(admin_conn, beta, 2, 2, Override("someone", "why"))
    pass_replay(admin_conn, beta, 2, 3)
    blocked(admin_conn, beta, 2, 3, Override("someone", "why"))
    assert beta.served() == 1


def test_pug3_an_older_version_cannot_go_live(beta, admin_conn):
    """Version 3 is live: publishing 2 would be logged as published while 3 keeps serving."""
    beta.load(), beta.load(), beta.load()
    pass_replay(admin_conn, beta, 1, 3)
    assert replay.publish(admin_conn, beta.id, 1, 3) == "published"
    pass_replay(admin_conn, beta, 3, 2)
    blocked(admin_conn, beta, 3, 2, Override("someone", "why"))
    assert beta.served() == 3


# ---------------------------------------------------------------- answer 2 and fault 6: the rights of the runtime role
@pytest.mark.parametrize("columns, values, error", [
    ("version, manifest", "0, '{}'", psycopg.errors.CheckViolation),
    ("version, manifest, created_at", "7, '{}', '1970-01-01'", psycopg.errors.InsufficientPrivilege),
    ("version, manifest, published_at", "7, '{}', '1970-01-01'", psycopg.errors.InsufficientPrivilege)])
def test_pug1_the_runtime_role_cannot_go_around_the_first_version(beta, app_conn, columns, values, error):
    """PUG-1: no version below 1, and no time of its own choice."""
    beta.load()
    with pytest.raises(error), connect.tenant_scope(app_conn, beta.id):
        app_conn.execute(f"INSERT INTO phase_b.model_versions (tenant_id, {columns}) VALUES (%s, {values})", (beta.id,))
    assert beta.served() == 1


def test_prn8_the_runtime_role_cannot_change_a_stored_plan(admin_conn, app_conn):
    tenant = tenant_with(admin_conn, ("q1", {"id": "a"}))
    for change in ("plan = NULL", "question_text = 'x'", "as_of_date = '1970-01-01'"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connect.tenant_scope(app_conn, tenant):
            app_conn.execute(f"UPDATE phase_b.approved_questions SET {change} WHERE tenant_id = %s", (tenant,))
    candidate.create_candidate(app_conn, tenant, "q2", "text", PAYLOAD, fake_embed, as_of_date=AS_OF, plan={"id": "b"})
    candidate.approve(app_conn, tenant, "q2")               # the work of the app role still runs
    candidate.retire(app_conn, tenant, "q2")
    assert {r[0] for r in rows(admin_conn, "approved_questions", tenant, "plan->>'id'")} == {"a", "b"}


# ---------------------------------------------------------------- answer 3: other clones and worktrees
def _repository(root, *, kind, ours):
    root.mkdir()
    if kind == "clone":
        (root / ".git").mkdir()
    else:
        (root / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    if ours:
        (root / "phase_b").mkdir()
        (root / "phase_b" / "cli.py").write_text("", encoding="utf-8")
    for folder in ("logs", "docs"):
        (root / folder).mkdir()


@pytest.mark.parametrize("kind", ["clone", "worktree"])
@pytest.mark.parametrize("ours, place, allowed", [
    (True, "logs", True), (True, "docs", False), (True, "", False), (False, "logs", False), (False, "", False)])
def test_cnf9_another_clone_or_worktree_is_a_repository_too(tmp_path, kind, ours, place, allowed):
    """CNF-9: a clone of this project has the same three folders; in another repository nobody knows what is ignored."""
    root = tmp_path / "other"
    _repository(root, kind=kind, ours=ours)
    path = root / place / "report.json"
    if allowed:
        assert cli._client_path(str(path)).name == "report.json"
    else:
        with pytest.raises(confirmed.ConfirmedRefused, match="path_not_in_a_client_folder"):
            cli._client_path(str(path))


# ---------------------------------------------------------------- answer 5 and fault 7: a limit of the question
def test_prn6_a_comparison_with_a_limit_compares_all_rows(world):
    """A comparison of each channel with a limit of 1: every channel is in the result."""
    pub = load(world)
    stored = plan(ir(dimensions=[CH], limit=1, time=absolute("2024-04-01", "2024-07-01"),
                     compare=Compare(kind="previous_period", ops=["diff"])))
    channels = ref(world.dsn, f"SELECT DISTINCT channel_b {FLOWS} AND date_b >= '2024-01-01' AND date_b < '2024-07-01' "
                              "ORDER BY 1")
    got = run(world, pub, stored)["rows"]
    assert len(got) > 1 and [r[0] for r in got] == [c[0] for c in channels]


def test_prn6_several_areas_with_a_limit_compare_all_rows(world):
    pub = load(world)
    sides = (ir(dimensions=[EK_B]), ir("view_c", MG, dimensions=[EK_C]))
    how = {"combine": CrossFactCombine(side_indices=[0, 1], shared_dimensions=SHARED)}
    everything = run(world, pub, plan(*sides, **how))
    limited = run(world, pub, plan(*(s.model_copy(update={"limit": 1}) for s in sides), **how))
    assert len(limited["rows"]) > 1 and limited == everything


def test_prn6_only_the_row_limit_of_the_engine_refuses(world, monkeypatch):
    """More groups than the engine gives: refused with result_truncated, with or without a limit of the question."""
    pub = load(world)
    monkeypatch.setattr(cube_engine, "LIMITS", dataclasses.replace(cube_engine.LIMITS, gateway_row_limit=2))
    for limit in (None, 1):
        with pytest.raises(PlanRunRefused) as e:
            run(world, pub, plan(ir(dimensions=[CH], limit=limit)))
        assert e.value.code == "result_truncated"


# ---------------------------------------------------------------- fault 8: the split of the dates
def test_prn2_the_dates_of_the_measures_are_split_before_b6(world, monkeypatch):
    """PRN-2: the runner calls dates.split as a question does: a changed plan runs, a refusal keeps its code, several
    plans are refused for now."""
    pub = load(world)
    other = absolute("2024-01-01", "2024-04-01")

    def one(info, user, sq):
        assert pub.manifest and info.views
        return sq.model_copy(update={"query_plans": [sq.query_plans[0].model_copy(update={"time": other})]})
    monkeypatch.setattr(dates, "split", one)
    same(run(world, pub, plan(ir()))["rows"],
         ref(world.dsn, f"SELECT SUM(amount_b) {FLOWS} AND date_b >= '2024-01-01' AND date_b < '2024-04-01'"))
    for split, code in (
            (lambda info, user, sq: b7_gates.Refused("synthetic_date_refusal", "text"), "synthetic_date_refusal"),
            (lambda info, user, sq: sq.model_copy(update={"query_plans": sq.query_plans * 2,
                                                    "purposes": sq.purposes * 2}), "date_split_not_supported")):
        monkeypatch.setattr(dates, "split", split)
        with pytest.raises(PlanRunRefused) as e:
            run(world, pub, plan(ir()))
        assert e.value.code == code
