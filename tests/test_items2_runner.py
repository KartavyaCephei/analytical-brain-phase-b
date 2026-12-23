"""Task 2, the plan runner (spec 4b.1, PRN-1 to PRN-9, with PRN-7b): real Cube and gateway on F-beta. Every expected number comes
from hand-written SQL on the fixture database. view_b has an overridable default filter (channel_b is not null), so the
reference SQL of view_b has it too. Synthetic names only."""
from __future__ import annotations

import contextlib
import json
import os
import re
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from phase_b import cli
from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion
from phase_b.db import connect
from phase_b.engine.cube.process import CubeProcess
from phase_b.index import s3
from phase_b.offline import candidate, replay
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.meta import META
from tests.step3b_common import engine_for, ref

AS_OF = date(2025, 3, 31)
MD, ME, MG, MH = "flows_b.measure_d", "flows_b.measure_e", "ledger_b.measure_g", "snap_b.measure_h"
CH = "flows_b.channel_b"
FLOWS = "FROM wh_b.flows_b WHERE channel_b IS NOT NULL"


# ---------------------------------------------------------------- shared by the items-2 test files
def absolute(start: str, end: str, dim: str | None = None) -> TimeRange:
    return TimeRange(kind="absolute", start=date.fromisoformat(start), end=date.fromisoformat(end), time_dim=dim)


Y2024 = absolute("2024-01-01", "2025-01-01")
IN_2024 = "date_b >= '2024-01-01' AND date_b < '2025-01-01'"


def ir(view="view_b", measure=MD, **kw) -> IRv1:
    return IRv1(**{"view": view, "measures": [measure], "time": Y2024, **kw})


def plan(*irs: IRv1, span="synthetic question", **kw) -> dict:
    """A stored plan: a PlannedSubQuestion of route data, as JSON."""
    return PlannedSubQuestion(sub_question_id="sq_1", question_span=span, route="data", query_plans=list(irs),
                              purposes=["headline_kpi"] * len(irs), **kw).model_dump(mode="json")


def beta_fx(dsn: str):
    return SimpleNamespace(name="beta", dsn=dsn, model=FIXTURES / "beta" / "model.yaml", meta=META["beta"])


def beta_doc(dsn: str) -> dict:
    return w4.doc_of(beta_fx(dsn))


def changed_doc(dsn: str) -> dict:
    """measure_d is calculated in another way: it gives another number."""
    doc = beta_doc(dsn)
    h.metric(doc, "flows_b", "measure_d")["expression"] = {"sql": "SUM(units_b)"}
    return doc


def load(world, doc: dict | None = None, tenant: str | None = None):
    """Store one more model version (never published). The engine does not know it: the runner must load it."""
    return w4.publish_doc(beta_fx(world.dsn), world.pb_db, doc or beta_doc(world.dsn), tenant=tenant)


@contextlib.contextmanager
def cube_world(dsn: str, pb_db: str):
    proc = CubeProcess(dsn).start()
    eng, runner = engine_for(proc, dsn, pb_db)
    try:
        yield SimpleNamespace(dsn=dsn, pb_db=pb_db, eng=eng, wh=runner)
    finally:
        runner.close()
        proc.stop()


def engine_runner(world, **kw):
    from phase_b.offline.engine_runner import EngineRunner
    return EngineRunner(world.eng, lambda: connect.connect_app(world.pb_db), **kw)


def run(world, pub, stored, *, version=None, as_of=AS_OF, **kw) -> dict:
    return engine_runner(world, **kw).run(tenant_id=pub.tenant, model_version=version or pub.version,
                                          payload={"plan": stored}, as_of_date=as_of)


def numbers(rows) -> list[list]:
    return [[float(x) if isinstance(x, (int, float, Decimal)) else x for x in r] for r in rows]


def same(got, expected) -> None:
    got, expected = numbers(got), numbers(expected)
    assert len(got) == len(expected), (got, expected)
    for g, e in zip(got, expected):
        assert len(g) == len(e) and all(a == (pytest.approx(b) if isinstance(b, float) else b)
                                        for a, b in zip(g, e)), (got, expected)


def total(world, column="amount_b", where=IN_2024) -> float:
    return float(ref(world.dsn, f"SELECT SUM({column}) {FLOWS} AND {where}")[0][0])


# ---------------------------------------------------------------- fixtures
@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")


@pytest.fixture(scope="module")
def world(pb_db, fixture_beta):
    with cube_world(fixture_beta, pb_db) as w:
        yield w


@pytest.fixture(scope="module")
def pub(world):
    return load(world)


# ---------------------------------------------------------------- PRN-1
def test_prn1_each_stored_version_gives_its_own_number(world):
    """PRN-1: exactly the asked stored version runs, also when it is not live; the result is columns and rows."""
    first = load(world)
    second = load(world, changed_doc(world.dsn), first.tenant)
    assert second.version == 2
    amount, units = total(world), total(world, "units_b")
    assert amount != pytest.approx(units)
    for version, expected in ((2, units), (1, amount), (2, units)):
        got = run(world, first, plan(ir()), version=version)
        assert set(got) == {"columns", "rows"} and len(got["columns"]) == 1
        same(got["rows"], [[expected]])


# ---------------------------------------------------------------- PRN-2
def test_prn2_one_query_with_a_breakdown_equals_the_reference(world, pub):
    """PRN-2, PRN-1: one query plan with a split and a filter."""
    stored = plan(ir(dimensions=[CH], filters=[Filter(member=CH, op="in", values=["chan_1", "chan_2"])]))
    got = run(world, pub, stored)
    assert len(got["columns"]) == 2
    same(got["rows"], ref(world.dsn, f"SELECT channel_b, SUM(amount_b) {FLOWS} AND {IN_2024} "
                                     "AND channel_b IN ('chan_1', 'chan_2') GROUP BY 1 ORDER BY 1"))


def test_prn2_a_comparison_gives_the_current_value_the_value_before_and_the_difference(world, pub):
    """PRN-2, PRN-7b: a plan with `compare` gives the values of the question flow (current, baseline, diff)."""
    stored = plan(ir(time=absolute("2024-04-01", "2024-07-01"),
                     compare=Compare(kind="previous_period", ops=["diff"])))
    now = total(world, where="date_b >= '2024-04-01' AND date_b < '2024-07-01'")
    before = total(world, where="date_b >= '2024-01-01' AND date_b < '2024-04-01'")
    same(run(world, pub, stored)["rows"], [[now, before, now - before]])


def test_prn2_several_sides_give_the_value_of_each_side(world, pub):
    """PRN-2, PRN-7b: a plan with `combine` over two areas gives both side totals."""
    stored = plan(ir(), ir("view_c", MG), combine=CrossFactCombine(side_indices=[0, 1]))
    ledger = float(ref(world.dsn, "SELECT SUM(value_c) FROM wh_b.ledger_b WHERE date_c >= '2024-01-01' "
                                  "AND date_c < '2025-01-01'")[0][0])
    same(run(world, pub, stored)["rows"], [[total(world), ledger]])


# ---------------------------------------------------------------- PRN-3
LAST_MONTH = TimeRange(kind="relative", unit="month", n=1, anchor="completed")


@pytest.mark.parametrize("zone, as_of, month, next_month", [
    ("Pacific/Kiritimati", date(2024, 6, 30), "2024-05-01", "2024-06-01"),      # UTC+14: noon UTC is already July
    ("Pacific/Pago_Pago", date(2024, 7, 1), "2024-06-01", "2024-07-01")])       # UTC-11: midnight UTC is still June
def test_prn3_as_of_is_today_in_the_time_zone_of_the_area(world, zone, as_of, month, next_month):
    """PRN-3: "last completed month" counts from as_of_date as a local day, far east and far west of UTC."""
    doc = beta_doc(world.dsn)
    h.tenant(doc)["calendar"]["timezone"] = zone
    got = run(world, load(world, doc), plan(ir(time=LAST_MONTH)), as_of=as_of)
    same(got["rows"], [[total(world, where=f"date_b >= '{month}' AND date_b < '{next_month}'")]])


def test_prn3_the_default_period_follows_as_of_date_not_the_clock(world, pub):
    """PRN-3: without a time range the default of view_b (last completed fiscal quarter, April year) counts from
    as_of_date; two dates give two quarters. With the clock of the computer both would be another period."""
    for as_of, start, end in ((date(2024, 8, 15), "2024-04-01", "2024-07-01"),
                              (date(2024, 2, 15), "2023-10-01", "2024-01-01")):
        got = run(world, pub, plan(ir(time=None)), as_of=as_of)
        same(got["rows"], [[total(world, where=f"date_b >= '{start}' AND date_b < '{end}'")]])


# ---------------------------------------------------------------- PRN-4
def test_prn4_every_run_is_audited_with_its_own_turn_id_and_nothing_is_cached(world, admin_conn):
    """PRN-4: every warehouse statement passes the gateway: an audit row, a turn id of its own, no result cache."""
    own = load(world)
    query = "SELECT turn_id, status FROM phase_b.gateway_audit WHERE tenant_id = %s ORDER BY id"
    turns = []
    for n in (1, 2):
        run(world, own, plan(ir()))
        rows = admin_conn.execute(query, (own.tenant,)).fetchall()
        assert len(rows) == n and rows[-1][1] == "ok"
        turns.append(rows[-1][0])
    assert turns[0] != turns[1] and all(turns)
    cached = admin_conn.execute("SELECT count(*) FROM phase_b.result_cache WHERE tenant_id = %s", (own.tenant,))
    assert cached.fetchone()[0] == 0


# ---------------------------------------------------------------- PRN-5
LEDGER_ALL = "SELECT SUM(value_c) FROM wh_b.ledger_b"
ALL_TIME = TimeRange(kind="all_time")


@pytest.mark.parametrize("role", [None, "role_b2"])
def test_prn5_the_check_user_sees_all_rows(world, pub, role):
    """PRN-5: without a name the first role that sees all rows is used (role_b has a deny rule and comes first by
    name: its number would miss zone_3)."""
    everything, denied = (float(ref(world.dsn, q)[0][0]) for q in
                          (LEDGER_ALL, f"{LEDGER_ALL} WHERE zone_b IS DISTINCT FROM 'zone_3'"))
    assert everything != pytest.approx(denied)
    same(run(world, pub, plan(ir("view_c", MG, time=ALL_TIME)), role=role)["rows"], [[everything]])


@pytest.mark.parametrize("role", ["role_b", "no_such_role"])
def test_prn5_a_named_role_that_does_not_see_all_rows_is_refused(world, pub, role):
    """PRN-5: `role` must name a role that sees all rows."""
    from phase_b.offline.engine_runner import PlanRunRefused
    with pytest.raises(PlanRunRefused) as e:
        run(world, pub, plan(ir()), role=role)
    assert e.value.code == "no_full_access_role"


DENY = {"role": "role_x", "dataset": {"parts": ["wh_b", "flows_b"]}, "column": "channel_b", "op": "eq",
        "value_source": "literal", "values": ["chan_1"]}


@pytest.mark.parametrize("role_x", [
    None, {"access_scope": "grants"}, {"access_scope": "all_rows", "column_blocks": [MD]},
    {"access_scope": "all_rows", "deny_rules": [DENY]}, {"access_scope": "all_rows", "allowed_views": ["view_b"]}],
    ids=["only_role_b", "grants", "column_block", "deny_rule", "not_all_areas"])
def test_prn5_a_model_without_a_full_role_is_refused(world, role_x):
    """PRN-5: no role with all rows, all areas, no deny rule and no blocked column: refused."""
    from phase_b.offline.engine_runner import PlanRunRefused
    doc = beta_doc(world.dsn)
    roles = h.tenant(doc)["roles"]
    roles[:] = [r for r in roles if r["name"] != "role_b2"]
    if role_x is not None:
        roles.append({"name": "role_x", **role_x})
    stored = load(world, doc)
    with pytest.raises(PlanRunRefused) as e:
        run(world, stored, plan(ir()))
    assert e.value.code == "no_full_access_role"


# ---------------------------------------------------------------- PRN-6
def _refused(world, stored_pub, stored, code, **kw):
    from phase_b.offline.engine_runner import PlanRunRefused
    with pytest.raises(PlanRunRefused) as e:
        run(world, stored_pub, stored, **kw)
    assert e.value.code == code
    assert not re.search(r"\d+\.\d+|chan_", str(e.value))       # a code, never a value


@pytest.mark.parametrize("payload", [{}, {"plan": None}], ids=["no_key", "null"])
def test_prn6_no_stored_plan(world, pub, payload):
    """PRN-6: a payload without a plan."""
    from phase_b.offline.engine_runner import PlanRunRefused
    runner = engine_runner(world)
    with pytest.raises(PlanRunRefused) as e:
        runner.run(tenant_id=pub.tenant, model_version=pub.version, payload=payload, as_of_date=AS_OF)
    assert e.value.code == "no_stored_plan"


@pytest.mark.parametrize("code, stored", [
    ("compare_needs_time_range", lambda: plan(ir("view_c", MG, time=ALL_TIME,
                                                 compare=Compare(kind="previous_period")))),       # B6
    ("cannot_prorate_grain", lambda: plan(ir("view_d", MH, time_grain="day"))),                    # B7
    ("deferred_feature:having_derived", lambda: plan(ir(having=[Having(measure="diff", op="gt", values=[0])])))],  # B7
    ids=["b6", "b7_grain", "b7_deferred"])
def test_prn6_a_b6_or_b7_refusal_keeps_its_code(world, pub, code, stored):
    """PRN-6, PRN-2: the runner uses the checks of a question and gives their code."""
    _refused(world, pub, stored(), code)


def test_prn6_a_version_that_is_not_stored(world, pub):
    """PRN-6: version_not_loaded."""
    _refused(world, pub, plan(ir()), "version_not_loaded", version=99)


def test_prn6_an_engine_refusal_keeps_its_code(world):
    """PRN-6: an engine status that is not ok or empty (here: the load window of the warehouse)."""
    doc = beta_doc(world.dsn)
    h.tenant(doc)["warehouse_policy"]["load_windows"] = ["00:00-23:59"]
    _refused(world, load(world, doc), plan(ir()), "load_window")


def test_prn6_b7_gets_no_question_text(world, pub, monkeypatch):
    """PRN-6: B7 sees the plan without the words of the question: not in the plan, not as an argument."""
    from phase_b.flow import b7_validate
    real, seen = b7_validate.validate, []

    def spy(*args, **kw):
        seen.append((repr(args[2:]) + repr(kw), set(kw)))
        return real(*args, **kw)
    monkeypatch.setattr(b7_validate, "validate", spy)
    run(world, pub, plan(ir(), span="words_of_the_question"))
    assert seen and all("words_of_the_question" not in text and "question" not in names for text, names in seen)


def test_prn6_a_b7_refusal_that_is_new_keeps_its_code(world, pub, monkeypatch):
    """PRN-6: B7 refuses a declared date, rule, value meaning or benchmark that is not built yet: the runner has no
    list of codes, it gives the code of B7, and no statement runs."""
    from phase_b.flow import b7_validate

    def refuse(*args, **kw):
        return b7_validate.ValidateResult("not_covered", code="deferred_feature:synthetic")
    monkeypatch.setattr(b7_validate, "validate", refuse)
    monkeypatch.setattr(world.wh, "run", lambda *a, **kw: pytest.fail("a statement ran"))
    _refused(world, pub, plan(ir()), "deferred_feature:synthetic")


@pytest.mark.parametrize("op, values, code", [
    ("in", ["chan_1", "no_such_value"], "value_no_match"), ("neq", ["no_such_value"], "value_no_match")])
def test_prn6_a_filter_value_that_does_not_exist_is_never_dropped_in_silence(world, pub, op, values, code):
    """PRN-6: a question drops such a value and says so; a check has nobody to tell, so it is refused."""
    _refused(world, pub, plan(ir(filters=[Filter(member=CH, op=op, values=values)])), code)


def test_prn6_a_filter_without_any_value_that_exists_gives_no_rows(world, pub):
    """PRN-6, PRN-7: as in a question, nothing matches: the result is empty."""
    got = run(world, pub, plan(ir(filters=[Filter(member=CH, op="eq", values=["no_such_value"])])))
    assert got["rows"] == []


def test_prn6_a_plan_of_another_route_is_refused(world, pub):
    """PRN-1: only route data."""
    _refused(world, pub, {**plan(ir()), "route": "why"}, "route_not_data")


def test_prn2_a_top_n_plan_gives_the_n_largest(world, pub):
    """PRN-2: the ranking of a question is applied; the rows are then sorted by the split value (PRN-7)."""
    stored = plan(ir(dimensions=[CH], rank=Rank(by=MD, n=2)))
    top = ref(world.dsn, f"SELECT channel_b, SUM(amount_b) {FLOWS} AND {IN_2024} GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
    everything = ref(world.dsn, f"SELECT COUNT(DISTINCT channel_b) {FLOWS} AND {IN_2024}")[0][0]
    assert everything > 2
    same(run(world, pub, stored)["rows"], sorted(top))


def test_prn6_a_limit_of_the_question_is_removed_and_all_rows_are_compared(world, pub):
    """PRN-6: with a limit the rows at the cut are not fixed (equal values): the runner gives every row."""
    same(run(world, pub, plan(ir(dimensions=[CH], limit=1)))["rows"],
         ref(world.dsn, f"SELECT channel_b, SUM(amount_b) {FLOWS} AND {IN_2024} GROUP BY 1 ORDER BY 1"))


def test_prn1_the_runner_works_inside_a_running_event_loop(world, pub):
    """PRN-1: the caller may have an event loop of its own."""
    import asyncio

    async def caller():
        return run(world, pub, plan(ir()))
    same(asyncio.run(caller())["rows"], [[total(world)]])


def test_prn6_a_cut_result_is_refused(world, pub, monkeypatch):
    """PRN-6: a result that the engine cut is never compared."""
    import dataclasses
    real = world.eng.run

    async def cut(*args, **kw):
        return dataclasses.replace(await real(*args, **kw), truncated=True)
    monkeypatch.setattr(world.eng, "run", cut)
    _refused(world, pub, plan(ir(dimensions=[CH])), "result_truncated")


# ---------------------------------------------------------------- PRN-7
def test_prn7_numbers_are_numbers_and_dates_are_iso_text(world, pub):
    """PRN-7: the values can be compared and stored as JSON."""
    got = run(world, pub, plan(ir(time_grain="month")))
    json.dumps(got)
    assert len(got["rows"]) == 12
    for day, value in got["rows"]:
        assert isinstance(day, str) and re.match(r"2024-\d\d-01", day)
        assert type(value) in (int, float)
    expected = ref(world.dsn, f"SELECT SUM(amount_b) {FLOWS} AND {IN_2024} "
                              "GROUP BY date_trunc('month', date_b) ORDER BY date_trunc('month', date_b)")
    assert sorted(v for _, v in got["rows"]) == pytest.approx(sorted(float(r[0]) for r in expected))


def test_prn7_the_row_order_does_not_depend_on_the_warehouse(world, pub, monkeypatch):
    """PRN-7: the same plan gives the same order when the warehouse returns the rows in the other order."""
    stored = plan(ir(dimensions=["flows_b.entity_key"]))
    first = run(world, pub, stored)["rows"]
    real, reversed_calls = world.wh.run, []

    def backwards(*args, **kw):
        reversed_calls.append(args)
        return list(reversed(real(*args, **kw)))
    monkeypatch.setattr(world.wh, "run", backwards)
    assert len(first) > 1 and run(world, pub, stored)["rows"] == first
    assert reversed_calls


def test_prn7_an_empty_result_has_no_rows(world, pub):
    """PRN-7: no data is a result with no rows, not an error."""
    got = run(world, pub, plan(ir(dimensions=[CH], time=absolute("1990-01-01", "1991-01-01"))))
    assert got["rows"] == []


# ---------------------------------------------------------------- PRN-8
PAYLOAD = {"view": "view_b", "members": [MD], "filters": []}


class Capture:
    def __init__(self):
        self.payloads = []

    def run(self, *, tenant_id, model_version, payload, as_of_date):
        self.payloads.append(payload)
        return {"columns": [], "rows": []}


def approved(conn, tenant, stored=None, qid="q1"):
    extra = {} if stored is None else {"plan": stored}
    candidate.create_candidate(conn, tenant, qid, "measure_d total", PAYLOAD, fake_embed, as_of_date=AS_OF, **extra)
    candidate.approve(conn, tenant, qid)


def test_prn8_the_plan_has_its_own_column_and_the_search_never_returns_it(pub, admin_conn):
    """PRN-8: approved_questions.plan holds the plan; `payload` (given to the AI) does not."""
    stored = plan(ir(), span="span_only_in_the_plan")
    tenant = f"t2_{uuid.uuid4().hex[:10]}"
    approved(admin_conn, tenant, stored)
    column, payload = admin_conn.execute(
        "SELECT plan, payload FROM phase_b.approved_questions WHERE tenant_id = %s", (tenant,)).fetchone()
    assert column == stored and "plan" not in payload
    found = s3.search(admin_conn, tenant, 1, fake_embed(["measure_d total"])[0], pub.manifest,
                      w4.user(tenant, "role_b2"))
    assert [f["question_id"] for f in found] == ["q1"]
    assert "span_only_in_the_plan" not in json.dumps(found) and "plan" not in found[0]["payload"]


def test_prn8_replay_gives_the_plan_to_the_runner(admin_conn):
    """PRN-8: replay adds the stored plan to the payload of both runs."""
    stored, tenant, capture = plan(ir()), f"t2_{uuid.uuid4().hex[:10]}", Capture()
    approved(admin_conn, tenant, stored)
    replay.replay(admin_conn, tenant, 1, 2, capture, default_as_of=AS_OF, profile="p")
    assert [p["plan"] for p in capture.payloads] == [stored, stored]


def test_prn8_an_approved_question_without_a_plan_blocks_the_replay(world, admin_conn):
    """PRN-8, PRN-6: an old entry cannot be run: the replay does not pass and publish is blocked."""
    from phase_b.offline.engine_runner import PlanRunRefused
    first = load(world)
    load(world, tenant=first.tenant)
    approved(admin_conn, first.tenant)
    with contextlib.suppress(PlanRunRefused):
        done = replay.replay(admin_conn, first.tenant, 1, 2, engine_runner(world), default_as_of=AS_OF, profile="p")
        assert done.status == "blocked"
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, first.tenant, 1, 2)


# ---------------------------------------------------------------- PRN-9
def _no_warehouse_settings(monkeypatch):
    for name in list(os.environ):
        if name.startswith("PHASE_B_") and ("WAREHOUSE" in name or "FABRIC" in name):
            monkeypatch.delenv(name)


def test_prn9_the_command_line_runner_is_built_on_first_use(monkeypatch):
    """PRN-9: naming the runner needs no setting; a run without one is refused with the name of the setting only."""
    _no_warehouse_settings(monkeypatch)
    runner = cli._load_runner("phase_b.offline.engine_runner:RUNNER")
    from phase_b.offline.engine_runner import PlanRunRefused
    with pytest.raises(PlanRunRefused) as e:
        runner.run(tenant_id="t2_none", model_version=1, payload={"plan": plan(ir())}, as_of_date=AS_OF)
    text = str(e.value)
    assert re.search(r"[A-Z]+_[A-Z_]+", text) and not re.search(r"password=|host=|://", text)


def test_prn9_the_cli_replay_without_the_settings_is_refused(world, admin_conn, monkeypatch, capsys):
    """PRN-9: exit code 2 and the name of the setting; the publish stays blocked."""
    _no_warehouse_settings(monkeypatch)
    first = load(world)
    load(world, tenant=first.tenant)
    approved(admin_conn, first.tenant, plan(ir()))
    argv = ["replay", "--tenant", first.tenant, "--from", "1", "--to", "2", "--profile", "p",
            "--as-of", "2025-03-31", "--runner", "phase_b.offline.engine_runner:RUNNER"]
    assert cli.main(argv, dbname=world.pb_db) == 2
    assert re.search(r"[A-Z]+_[A-Z_]+", capsys.readouterr().err)
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, first.tenant, 1, 2)


# ---------------------------------------------------------------- the replay with the real runner
@pytest.mark.parametrize("changed, status", [(False, "passed"), (True, "blocked")], ids=["same", "changed"])
def test_prn1_prn8_replay_with_the_real_runner(world, admin_conn, changed, status):
    """PRN-1, PRN-2, PRN-8: the same model passes the replay, a model that calculates another number is blocked."""
    first = load(world)
    load(world, changed_doc(world.dsn) if changed else None, first.tenant)
    approved(admin_conn, first.tenant, plan(ir()))
    done = replay.replay(admin_conn, first.tenant, 1, 2, engine_runner(world), default_as_of=AS_OF, profile="p")
    assert (done.status, done.compared) == (status, 1)
