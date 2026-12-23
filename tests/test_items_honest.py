"""Onboarding items, block C, step 6: data problems, business rules in words, late data (spec section 2).
Made-up companies, the real B10, B12 and B14 steps, a fake planner and writer. No live model.

Expected results are written by hand from the spec and from tests/fixtures/companies/*/data.py.

Names that the spec does not fix (one constant each): the CLI command, the trace field of HON-05 and the key of
a saved turn. The column names of phase_b.data_problems are tenant_id and the fields of DataProblem."""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import uuid
from contextlib import ExitStack
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import psycopg
import pytest
import yaml

from phase_b import cli, config
from phase_b.contracts.ir import Compare, Filter, IRv1, TimeRange
from phase_b.contracts.plan import DistinctValuesRequest, PlanOutput
from phase_b.contracts.response import TurnMetrics
from phase_b.contracts.run import QueryRun
from phase_b.db import connect
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b1_load, b12_narrate, problems, turn
from phase_b.flow.b0_auth import mint_test_token
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.disclosures import shown
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.flow.steps import ListTraceSink
from phase_b.gateway.gateway import Gateway
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.trace.spans import clean_fields
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.companies import ROOT, load_company, warehouse
from tests.fixtures.fake_embed import fake_embed
from tests.step3b_common import engine_for
from tests.test_step4c_turn_e2e import AUD, ISS, FakeDistinct, _auth_env, keys, script, sq  # noqa: F401

# ---- names the spec does not fix
CLI_LOAD = "load-data-problems"                     # load-data-problems --tenant T --file F
TRACE_STEP, TRACE_FIELD = "data_problems", "ignored"
SAVED_KEY = "data_problems"                         # key of a card in the saved turn

FEES, MEMBERS = "agreements.fee_total", "agreements.member_count"
# subscription data ends on 2024-11-02: with this clock the data is not late
NOW = datetime(2024, 11, 3, 12, 0, tzinfo=timezone.utc)
RECORDS = load_company("subscription", None, items=True).records["DataProblem"]     # January, March, June
JAN, MARCH_REC, JUNE_REC = RECORDS
MARCH_TEXT = ("Known problem (critical): March fees may be misstated. "
              "Affected: Mar 1, 2024 to Mar 31, 2024.")
JUNE_TEXT = ("Known problem (info): Some fees are blank in mid-June. "
             "Affected: Jun 10, 2024 to Jun 20, 2024.")
NEUTRAL = "Part of the data behind this answer has a known problem."
MARKER = "MARKER-7QX"
RULE = "Test orders are left out."
QUESTION = "What are the monthly fees of the agreements and the members with an agreement?"


def record(base=MARCH_REC, **change) -> dict:
    return {**base, **change}


def month(first: int, last: int | None = None) -> TimeRange:
    """Whole months of 2024, end exclusive."""
    last = last or first
    return TimeRange(kind="absolute", start=date(2024, first, 1), end=date(2024, last + 1, 1))


def days(start: date, end: date) -> TimeRange:
    return TimeRange(kind="absolute", start=start, end=end)


ALL = TimeRange(kind="all_time")


def fees(time=None, *, dims=(), measure=FEES, **kw) -> IRv1:
    return IRv1(view="memberships", measures=[measure], dimensions=list(dims), time=time or month(3), **kw)


def bank_ir(measure="daily_position.balance_total", view="deposits", time=ALL, **kw) -> IRv1:
    return IRv1(view=view, measures=[measure], time=time, **kw)


# ================================================================ model copies
def _tenant(doc) -> dict:
    return h.tenant(doc)


def _dataset_ext(doc, name: str) -> dict:
    d = next(d for d in doc["datasets"] if d["name"] == name)
    return next(e for e in d["nonportable_extensions"] if e["vendor_name"] == "CEPHEI")["data"]


def _metric_ext(doc, metric: str) -> dict:
    ds, name = metric.split(".")
    d = next(d for d in doc["datasets"] if d["name"] == ds)
    m = next(m for m in d["metrics"] if m["name"] == name)
    return next(e for e in m["nonportable_extensions"] if e["vendor_name"] == "CEPHEI")["data"]


def _no_freshness(doc) -> None:
    for d in doc["datasets"]:
        for e in d.get("nonportable_extensions", []):
            e["data"].pop("freshness_source", None)
            e["data"].pop("freshness_column", None)


def _limited_roles(doc) -> None:
    """Roles that may not see one column, and roles that see only some agreements."""
    agreements = next(d for d in doc["datasets"] if d["name"] == "agreements")
    plan = next(f for f in agreements["fields"] if f["name"] == "plan_name")
    plan["nonportable_extensions"][0]["data"]["field"] = {"row_filterable": True}
    part = {"dataset": {"parts": ["wh_sub", "agreements"]}, "column": "plan_name", "value_source": "literal"}
    _tenant(doc)["roles"] += [
        {"name": "no_member_no", "access_scope": "all_rows", "column_blocks": ["agreements.member_no"]},
        {"name": "no_member_name", "access_scope": "all_rows", "column_blocks": ["members.member_name"]},
        {"name": "no_fee_column", "access_scope": "all_rows", "column_blocks": ["agreements.monthly_fee"]},
        {"name": "solo_only", "access_scope": "grants"},
        {"name": "not_studio", "access_scope": "all_rows",
         "deny_rules": [{"role": "not_studio", "op": "eq", "values": ["Studio"], **part}]}]
    _tenant(doc)["row_grants"] = [{"role": "solo_only", "op": "in", "values": ["Solo"], **part}]


def _ended_freshness(doc) -> None:
    _dataset_ext(doc, "agreements")["freshness_column"] = "ended_on"
    _tenant(doc)["roles"].append(
        {"name": "no_end_date", "access_scope": "all_rows", "column_blocks": ["agreements.ended_on"]})


def _loan_freshness(doc) -> None:
    _dataset_ext(doc, "loan_book").update(freshness_source="column_max", freshness_column="paid_out_on")


def _long_limit(doc) -> None:
    _dataset_ext(doc, "daily_position")["stale_after_hours"] = 1000


# variant -> (company, items model, change)
VARIANTS = {
    "problems": ("subscription", True, None),
    "fresh": ("subscription", True, None),
    "plain": ("subscription", False, _no_freshness),
    "roles": ("subscription", True, _limited_roles),
    "ended": ("subscription", True, _ended_freshness),
    "bank": ("bank", True, None),
    "bank_loans": ("bank", True, _loan_freshness),
    "bank_limit": ("bank", True, _long_limit),
}


class Companies:
    """One read-only database per company, one published tenant per variant, ONE Cube process at a time."""

    def __init__(self, stack: ExitStack, pb_db: str):
        self.stack, self.pb_db = stack, pb_db
        self.dsns, self.pubs, self.running = {}, {}, None

    def doc(self, variant: str) -> dict:
        company, items, change = VARIANTS[variant]
        doc = copy.deepcopy(load_company(company, None, items=items).model)
        calendar = _tenant(doc)["calendar"]       # a whole turn needs every key written (B4 fails closed)
        calendar.setdefault("fiscal_year_label", "end_year")
        calendar.setdefault("week_start", "mon")
        if change:
            change(doc)
        return doc

    def get(self, variant: str):
        company = VARIANTS[variant][0]
        if company not in self.dsns:
            self.dsns[company] = self.stack.enter_context(warehouse(company, config.ADMIN_DSN))
        dsn = self.dsns[company]
        if variant not in self.pubs:
            self.pubs[variant] = w4.publish_doc(SimpleNamespace(dsn=dsn), self.pb_db, self.doc(variant), index=True)
        pub = self.pubs[variant]
        if self.running is None or self.running[0] != company:
            self.stop()
            proc = CubeProcess(dsn).start()
            self.running = (company, proc, *engine_for(proc, dsn, self.pb_db))
        engine = self.running[2]
        engine.register(pub.tenant, pub.version, pub.manifest)
        return pub, engine

    def stop(self):
        if self.running is not None:
            _, proc, _, runner = self.running
            runner.close()
            proc.stop()
            self.running = None


@pytest.fixture(scope="module")
def co(pb_db):
    with ExitStack() as stack:
        made = Companies(stack, pb_db)
        stack.callback(made.stop)          # runs before the databases are dropped
        yield made


# ================================================================ fake planner and writer, spies
class FakeLLM:
    llm_adapter = "recorded_fake"

    def __init__(self, plan: dict):
        self.plan, self.prompts = plan, []

    async def run(self, **kw):
        self.prompts.append(kw["system_prompt"] + "\n" + kw["user_prompt"])
        model = kw["output_model"]
        if model is PlanOutput:
            reply = self.plan
        else:
            out = ({"findings": ["The result changed."]} if model.__name__ == "WhyAnswer"
                   else {"narrative": "The result is shown below.", "headline": "Result"})
            reply = {"llm_model": "recorded", "tool_calls": [], "output": out}
        return await RecordedLLM(reply).run(**kw)


class KeepShaped:
    """The real shape step; keeps what it returned (rows, subtitle, run)."""

    def __init__(self, inner):
        self.inner, self.made = inner, []

    async def shape(self, *args, **kwargs):
        out = await self.inner.shape(*args, **kwargs)
        self.made.append(out)
        return out


@pytest.fixture
def gateway(monkeypatch):
    """The SQL of every statement that reaches the gateway. `fail`: raised for a MAX statement."""
    spy = SimpleNamespace(sql=[], fail=None, failed=0)
    real = Gateway.run

    async def run(gw, sql, params, c, **kw):
        spy.sql.append(sql)
        if spy.fail is not None and _is_max(sql):
            spy.failed += 1
            raise spy.fail
        return await real(gw, sql, params, c, **kw)

    monkeypatch.setattr(Gateway, "run", run)
    return spy


def _is_max(sql: str, column: str = "") -> bool:
    return bool(re.search(r"\bmax\s*\(", sql, re.IGNORECASE)) and column in sql.lower()


def write_file(tmp_path, records, name="records.yaml") -> str:
    path = tmp_path / name
    path.write_text(yaml.safe_dump({"DataProblem": records}), encoding="utf-8")
    return str(path)


def load_problems(pb_db, tenant: str, path: str) -> int:
    return cli.main([CLI_LOAD, "--tenant", tenant, "--file", path], dbname=pb_db)


def stored(pb_db, tenant: str) -> list[tuple]:
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, tenant):
            return conn.execute("SELECT target, severity, text FROM phase_b.data_problems "
                                "ORDER BY severity, target").fetchall()
    finally:
        conn.close()


@pytest.fixture
def ask(co, pb_db, keys, gateway, tmp_path):
    """One turn. `records`: loaded with the CLI first. `freshness=False`: TurnDeps without freshness_for."""
    def run(variant, *cards, records=None, role=None, now=NOW, tz=None, freshness=False, session_id=None,
            question=QUESTION, attributes=None):
        pub, engine = co.get(variant)
        if records is not None:
            assert load_problems(pb_db, pub.tenant, write_file(tmp_path, records)) == 0, "the records did not load"
        llm, trace = FakeLLM(script(*cards)), ListTraceSink()
        store = lambda: connect.connect_app(pb_db)                                       # noqa: E731
        steps = real_steps(engine=engine, llm=llm, store_connect=store)
        if not freshness:
            steps.pop("freshness_for", None)
        keep = steps["shape"] = KeepShaped(steps["shape"])
        deps = turn.TurnDeps(
            public_key=keys.pub, store_connect=store, engine=engine, llm=llm, embed_fn=fake_embed,
            live_for=lambda ctx, gctx: StubLiveLookup(),
            distinct_for=lambda ctx, gctx: FakeDistinct(["Family", "Solo"]),
            answer=AnswerBuilder(now=lambda: now), session=SessionStoreImpl(store, now=lambda: now), trace=trace,
            now=lambda: now, **steps)
        default_role = "treasury" if pub.doc["name"] == "model_bank" else "account_admin"
        token = mint_test_token(private_key=keys.priv, tenant_id=pub.tenant, user_id="user_1",
                                roles=[role or default_role], audience=AUD, issuer=ISS, tz=tz,
                                attributes=attributes or {})
        del gateway.sql[:]
        resp = asyncio.run(turn.run_turn(token, question, session_id, deps=deps))
        return SimpleNamespace(resp=resp, card=resp.answers[0], shaped=keep.made, llm=llm, trace=trace,
                               tenant=pub.tenant, sql=list(gateway.sql), token=token, pub=pub)

    return run


def found(card) -> list[tuple[str, str]]:
    return [(p.severity, p.text) for p in card.data_problems]


def total(result, measure=FEES) -> float:
    return round(float(sum(row[measure] or 0 for s in result.shaped for row in s.rows)), 2)


def card(*irs, route="data", i=1, **kw):
    kw.setdefault("purposes", ["headline_kpi", "breakdown"][:len(irs)])
    return sq(i, route=route, plans=list(irs), **kw)


# ================================================================ storage
def test_the_table_has_forced_row_security(co, pb_db, tmp_path, admin_conn):
    """HON-01: no rows without a tenant and for another tenant; no row can be written for another tenant."""
    pub, _ = co.get("problems")
    assert load_problems(pb_db, pub.tenant, write_file(tmp_path, RECORDS)) == 0
    assert admin_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                              "WHERE oid = 'phase_b.data_problems'::regclass").fetchone() == (True, True)
    conn = connect.connect_app(pb_db)
    try:
        count = "SELECT count(*) FROM phase_b.data_problems"
        with conn.transaction():
            assert conn.execute(count).fetchone()[0] == 0
        with connect.tenant_scope(conn, "co_other"):
            assert conn.execute(count).fetchone()[0] == 0
        with connect.tenant_scope(conn, pub.tenant):
            assert conn.execute(count).fetchone()[0] == 3
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(conn, "co_other"):
                conn.execute("INSERT INTO phase_b.data_problems (tenant_id, target, kind, severity, text, state, "
                             "repaired, source, as_of) VALUES (%s, 'agreements', 'k', 'info', 't', 'open', false, "
                             "'s', '2024-01-01')", (pub.tenant,))
    finally:
        conn.close()


@pytest.mark.parametrize("wrong, field", [
    ({"target": "agreements.no_such_member"}, "target"),
    ({"affected_end": date(2024, 2, 1)}, "affected_end"),
    ({"severity": MARKER}, "severity"),
], ids=["target", "period", "severity"])
def test_a_wrong_record_leaves_the_old_list(co, pb_db, tmp_path, capsys, wrong, field):
    """HON-02, HON-03: the list is replaced as a whole; one wrong record writes nothing; no value in the message."""
    pub, _ = co.get("problems")
    path = str(ROOT / "subscription" / "beside_items.yaml")        # its other key is ignored
    assert load_problems(pb_db, pub.tenant, path) == 0
    before = stored(pb_db, pub.tenant)
    assert [row[1] for row in before] == ["critical", "info", "warning"]
    capsys.readouterr()
    bad = [record(text="a new text"), record(JUNE_REC, **wrong)]
    assert load_problems(pb_db, pub.tenant, write_file(tmp_path, bad)) == cli.REFUSED
    output = "".join(capsys.readouterr())
    assert field in output
    assert not any(str(v) in output for v in [*wrong.values(), "a new text"])
    assert stored(pb_db, pub.tenant) == before
    assert load_problems(pb_db, pub.tenant, write_file(tmp_path, [MARCH_REC])) == 0
    assert stored(pb_db, pub.tenant) == [("agreements.monthly_fee", "critical", "March fees may be misstated")]


def test_the_records_are_read_but_never_reach_an_ai_a_trace_or_a_log(ask, pb_db, caplog):
    """HON-04: the marker is on the card and in LoadedContext only; also not in the planner prompt of the next turn."""
    caplog.set_level(logging.DEBUG)
    marked = [record(text=f"{MARKER} fees are wrong", source=f"{MARKER}-source", kind=f"{MARKER}-kind")]
    session = uuid.uuid4().hex
    first = ask("problems", card(fees()), records=marked, session_id=session)
    assert MARKER in first.card.model_dump_json()
    second = ask("problems", card(fees()), session_id=session)
    for r in (first, second):
        assert MARKER not in "\n".join(r.llm.prompts) and len(r.llm.prompts) == 2
        assert MARKER not in repr(r.trace.events)
    assert MARKER not in caplog.text
    assert MARKER not in json.dumps(first.pub.manifest)
    user = load_company("subscription", None).users["all"].model_copy(update={"tenant_id": first.tenant})
    conn = connect.connect_app(pb_db)
    try:
        loaded = b1_load.load(conn, user)
    finally:
        conn.close()
    assert [p.text for p in loaded.data_problems] == [f"{MARKER} fees are wrong"]


def test_a_record_for_a_target_outside_the_served_version_is_counted_only(ask, admin_conn):
    """HON-05: a stored record whose target the served model does not have (the command refuses such a record, so
    the row is written with plain SQL)."""
    ask("problems", card(fees()), records=[MARCH_REC])
    pub_tenant = ask("problems", card(fees())).tenant
    admin_conn.execute(
        "INSERT INTO phase_b.data_problems (tenant_id, target, kind, severity, text, state, repaired, source, as_of) "
        "VALUES (%s, 'agreements.removed_member', 'k', 'critical', %s, 'open', false, 's', '2024-01-01')",
        (pub_tenant, f"{MARKER} orphan"))
    r = ask("problems", card(fees()))
    assert found(r.card) == [("critical", MARCH_TEXT)]
    assert [f[TRACE_FIELD] for _, _, step, *_, f in r.trace.events if step == TRACE_STEP] == [1]
    assert clean_fields({TRACE_FIELD: 1}) == ({TRACE_FIELD: 1}, [])      # the stored trace keeps the number
    assert "removed_member" not in repr(r.trace.events) and MARKER not in repr(r.trace.events)


# ================================================================ when a problem is shown
@pytest.mark.parametrize("time, value, problems", [
    (month(1), 59.25, []),
    (month(3), 18.00, [("critical", MARCH_TEXT)]),
    (month(4), 41.25, []),
    (month(6), 41.25, [("info", JUNE_TEXT)]),
    (days(date(2024, 6, 10), date(2024, 6, 21)), 41.25, [("info", JUNE_TEXT)]),
    (month(7), 9.50, []),
    (days(date(2024, 3, 2), date(2024, 3, 10)), 0, [("critical", MARCH_TEXT)]),
    (ALL, None, [("critical", MARCH_TEXT), ("info", JUNE_TEXT)]),
], ids=["january_repaired", "march", "april_end_is_exclusive", "june", "june_10_to_20", "july", "empty_card",
        "all_time"])
def test_a_problem_is_shown_for_the_period_of_the_card(ask, time, value, problems):
    """HON-10, HON-11, HON-14, HON-16, HON-24, HON-26: critical first; the severity is on the card."""
    r = ask("problems", card(fees(time)), records=RECORDS)
    assert r.card.status == ("empty" if value == 0 else "ok")
    if value:
        assert total(r) == value
    assert found(r.card) == problems
    assert r.card.narrative_notice is None or NEUTRAL not in r.card.narrative_notice


def test_the_number_of_members_does_not_use_the_fee_column(ask):
    """HON-11, HON-24: the March problem of monthly_fee is not on a member count."""
    r = ask("problems", card(fees(measure=MEMBERS)), records=RECORDS)
    assert r.card.status == "ok" and found(r.card) == []


def test_the_baseline_of_a_comparison_counts(ask):
    """HON-14: July compared with June shows the June problem."""
    r = ask("problems", card(fees(month(7), compare=Compare(kind="previous_period"))), records=RECORDS)
    assert r.card.status == "ok" and found(r.card) == [("info", JUNE_TEXT)]


@pytest.mark.parametrize("target, plan", [
    ("agreements.began_on", fees()),
    ("members.home_state", fees(filters=[Filter(member="members.home_state", op="is_not_null")])),
    ("members.home_state", fees(dims=["members.home_state"])),
], ids=["date_column_of_the_period", "filter_member", "dimension"])
def test_the_members_that_a_card_uses(ask, target, plan):
    """HON-11, HON-13: period date column, filter member, dimension."""
    r = ask("problems", card(plan), records=[record(target=target)])
    assert r.card.status == "ok" and found(r.card) == [("critical", MARCH_TEXT)]


@pytest.mark.parametrize("dim, problems", [("agreements.plan_name", []), ("members.home_state", [("critical",
                                                                                                 MARCH_TEXT)])],
                         ids=["by_plan", "by_home_state"])
def test_a_table_target_matches_the_tables_used_only(ask, dim, problems):
    """HON-12, HON-13: a record on the table members; only a card that reads it shows it."""
    r = ask("problems", card(fees(dims=[dim]), purposes=["breakdown"]), records=[record(target="members")])
    assert r.card.status == "ok" and total(r) == 18.00
    assert found(r.card) == problems


def test_each_problem_once_in_the_order_of_severity_and_start(ask):
    """HON-13, HON-15: two plans match the same records; a member target and a table target."""
    records = [record(severity="info", text="d", affected_start=date(2024, 2, 1)),
               record(severity="critical", text="b", affected_start=date(2024, 3, 9)),
               record(target="agreements", severity="warning", text="c"),
               record(text="a")]
    r = ask("problems", card(fees(), fees(dims=["agreements.plan_name"])), records=records)
    assert r.card.status == "ok"
    assert [text.split(": ")[1].split(".")[0] for _, text in found(r.card)] == ["a", "b", "c", "d"]


@pytest.mark.parametrize("change, shown_texts", [
    ({"state": "ignored"}, []),
    ({"state": "accepted"}, [MARCH_TEXT]),
    ({"state": "handled", "repaired": False}, [MARCH_TEXT]),
    ({"state": "open", "repaired": True}, []),
], ids=["ignored", "accepted", "handled_not_repaired", "repaired"])
def test_the_shown_states(ask, change, shown_texts):
    """HON-10."""
    r = ask("problems", card(fees()), records=[record(**change)])
    assert [text for _, text in found(r.card)] == shown_texts


@pytest.mark.parametrize("change, text", [
    ({"affected_end": None},
     "Known problem (critical): March fees may be misstated. Affected: from Mar 1, 2024."),
    ({"affected_start": None},
     "Known problem (critical): March fees may be misstated. Affected: until Mar 31, 2024."),
    ({"affected_start": None, "affected_end": None}, "Known problem (critical): March fees may be misstated."),
    ({"text": "March fees may be misstated."}, MARCH_TEXT),
], ids=["from", "until", "no_bounds", "one_full_stop"])
def test_the_text_of_a_problem(ask, change, text):
    """HON-14, HON-21: a missing bound is open; the client's date format."""
    r = ask("problems", card(fees()), records=[record(**change)])
    assert found(r.card) == [("critical", text)]


@pytest.mark.parametrize("planned", [
    card(fees(compare=Compare(kind="previous_period")), route="why", purposes=["headline_kpi"]),
    sq(1, route="explain", explain_members=[FEES]),
    sq(1, route="catalog_overview"),
    sq(1, route="distinct_values",
       distinct_values=DistinctValuesRequest(view="memberships", dimension="agreements.plan_name")),
], ids=["why", "explain", "catalog", "list_of_values"])
def test_no_problem_on_a_card_that_is_not_a_data_card(ask, planned):
    """HON-16."""
    r = ask("problems", planned, records=[record(affected_start=None, affected_end=None),
                                          record(target="agreements")])
    assert r.card.status != "clarify" and found(r.card) == []


# ================================================================ what the user sees
def test_the_list_is_kept_with_the_saved_turn(ask, pb_db):
    """HON-20, HON-25: separate from the notice; the saved turn holds the same list."""
    session = uuid.uuid4().hex
    r = ask("problems", card(fees()), records=RECORDS, session_id=session)
    assert r.card.narrative == "The result is shown below." and r.card.narrative_notice is None
    assert found(r.card) == [("critical", MARCH_TEXT)]
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, r.tenant):
            payload = conn.execute("SELECT payload FROM phase_b.session_turns WHERE tenant_id = %s "
                                   "AND session_id = %s", (r.tenant, session)).fetchone()[0]
    finally:
        conn.close()
    assert payload["cards"][0][SAVED_KEY] == [{"severity": "critical", "text": MARCH_TEXT}]


def _leaves(node):
    children = getattr(node, "children", None)
    if children:
        for child in children.values():
            yield from _leaves(child)
    else:
        value = getattr(node, "value", None)
        if isinstance(value, str):
            yield value


def test_the_page_shows_the_list_under_the_answer(ask, keys, tmp_path, monkeypatch):
    """HON-25: ui_b."""
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    r = ask("problems", card(fees()), records=RECORDS)
    key = tmp_path / "test_private.pem"
    key.write_text(keys.priv)
    monkeypatch.setenv("PHASE_B_TEST_PRIVATE_KEY_FILE", str(key))
    page = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "ui_b" / "app.py"))
    page.session_state["turn"] = r.resp
    page.run(timeout=30)
    assert not page.exception
    texts = list(_leaves(page.main))
    at = next(i for i, t in enumerate(texts) if "The result is shown below." in t)
    assert "March fees may be misstated" in texts[at + 1]


@pytest.mark.parametrize("role", ["solo_only", "not_studio"], ids=["row_grant", "deny_rule"])
def test_limited_rows_give_one_neutral_line(ask, role):
    """HON-22: the highest severity, no text, no date, and no name of a column that a text holds."""
    records = [record(), record(JUNE_REC, text="Some agreements.member_no values are wrong")]
    r = ask("roles", card(fees(ALL)), records=records, role=role)
    assert r.card.status == "ok"
    assert found(r.card) == [("critical", NEUTRAL)]
    assert "misstated" not in r.card.model_dump_json() and "member_no values" not in r.card.model_dump_json()


def test_a_hidden_column_is_never_named_in_a_problem_text(ask):
    """HON-22, GEN-6: the role may see the table of the target, but not the column that the text names."""
    named = record(target="agreements", text="Some agreements.member_no values are wrong")
    r = ask("roles", card(fees()), records=[named], role="no_member_no")
    assert r.card.status == "ok"
    assert "member_no" not in str(found(r.card))


@pytest.mark.parametrize("text, hidden", [("The MEMBER NAME of some records is wrong", True),
                                          ("Some member_name values are blank", True),
                                          ("Some member nameplates are wrong", False)],
                         ids=["business_name", "column_name", "part_of_a_word"])
def test_a_text_that_names_a_hidden_member_gives_the_neutral_line(ask, text, hidden):
    """HON-22, GEN-6: whole words, ignoring case."""
    r = ask("roles", card(fees()), records=[record(text=text)], role="no_member_name")
    assert r.card.status == "ok"
    assert (found(r.card) == [("critical", NEUTRAL)]) is hidden
    assert (text in str(found(r.card))) is not hidden


def test_a_hidden_target_gives_the_neutral_line():
    """HON-22(a), HON-23: the function alone; a turn with a hidden member is refused before (B7)."""
    doc = copy.deepcopy(load_company("subscription", None, items=True).model)
    _limited_roles(doc)
    user = load_company("subscription", None).users["all"].model_copy(update={"roles": ["no_member_name"]})
    records = [b1_load.DataProblem(**record(target="members.member_name"))]
    resolved = [SimpleNamespace(compare=None, time=SimpleNamespace(start=None, end=None))]
    ir = fees(dims=["members.member_name"])
    assert [(p.severity, p.text) for p in problems.for_card(doc, user, records, [ir], resolved)] == \
        [("critical", NEUTRAL)]


@pytest.mark.parametrize("role, status, time", [("no_fee_column", "policy_denied", month(3)),
                                                ("solo_only", "ok", month(7))],
                         ids=["blocked_column_of_the_measure", "limited_rows_other_period"])
def test_nothing_for_a_refused_card_or_another_period(ask, role, status, time):
    """HON-22, HON-23, HON-24: a role that blocks the target gets no card and no text; a problem that does not
    match the period gives no neutral line."""
    r = ask("roles", card(fees(time)), records=[MARCH_REC], role=role)
    assert r.card.status == status
    assert found(r.card) == []
    assert "misstated" not in r.card.model_dump_json() and "monthly_fee" not in str(r.card.data_problems)


# ================================================================ rules in words, meaning of a row
def _built(doc: dict, measure: str, view: str):
    """B14 on one hand-made run, without a warehouse."""
    user = next(iter(load_company(doc["name"].removeprefix("model_"), None).users.values()))
    ctx = b1_load.LoadedContext(user=user, tenant_id=user.tenant_id, model_version=1, manifest=doc, settings={},
                                allowed_views=policy.allowed_views(doc, user), session_turns=[])
    ir = IRv1(view=view, measures=[measure], time=ALL)
    run = QueryRun(run_id="sq_1_r0", sub_question_id="sq_1", purpose="headline_kpi", ir=ir, sql=None, params=None,
                   statements=1, rows_meta=None, shape=None, status="ok")
    metrics = TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                          warehouse_statements=1, cache_hits=0, latency_ms=0, per_step_ms={})
    resp = asyncio.run(AnswerBuilder().build(
        ctx=ctx, turn_id="t1", trace_id="t2", cards=[turn._card("sq_1", "q", "data", "ok")],
        runs_by_card={"sq_1": [run]}, overflow_clauses=[], metrics=metrics))
    return ctx, resp.answers[0]


def _with_rule(rule=RULE) -> dict:
    doc = copy.deepcopy(load_company("shop", None, items=True).model)
    _metric_ext(doc, "order_lines.sales_value")["rules"] = [rule, "Gift cards count."]
    return doc


def test_how_made_shows_each_business_rule():
    """HON-30: one line per rule; a measure without rules has none."""
    _, c = _built(_with_rule(), "order_lines.sales_value", "sales")
    assert [n for n in shown(c.how_made) if n.startswith("Business rule")] == [
        f"Business rule for Gross sales: {RULE}", "Business rule for Gross sales: Gift cards count."]
    _, other = _built(_with_rule(), "order_lines.units_sold", "sales")
    assert not [n for n in shown(other.how_made) if n.startswith("Business rule")]


@pytest.mark.parametrize("measure, rules", [("order_lines.sales_value", [RULE, "Gift cards count."]),
                                            ("order_lines.units_sold", None)], ids=["with_rules", "without"])
def test_the_writer_gets_the_rules_of_the_shown_measures(measure, rules):
    """HON-31: the key rules of the name entry, only when set."""
    info = policy.get_model(_with_rule())
    sr = SimpleNamespace(columns=[SimpleNamespace(kind="measure", member_id=measure, name="n")])
    [entry] = b12_narrate._name_entries(sr, info, {measure}, "q")
    assert entry.get("rules") == rules


@pytest.mark.parametrize("measure, name", [("agreements.agreement_count", "Agreements"),
                                           ("agreements.member_count", "Members with an agreement"),
                                           ("agreements.ended_count", "Ended agreements"),
                                           ("agreements.fee_total", None)],
                         ids=["count_star", "count_distinct", "count_column", "sum_has_none"])
def test_how_made_shows_the_meaning_of_a_row_for_a_count(measure, name):
    """HON-40."""
    doc = copy.deepcopy(load_company("subscription", None, items=True).model)
    _dataset_ext(doc, "agreements")["row_meaning"] = "One row = one agreement"
    _, c = _built(doc, measure, "memberships")
    expected = [f"Meaning of one row for {name}: One row = one agreement"] if name else []
    assert [n for n in shown(c.how_made) if n.startswith("Meaning of one row")] == expected


def test_how_made_of_the_number_of_trades():
    """HON-40: the case of table 2.7."""
    doc = load_company("multi_country", None, items=True).model
    _, c = _built(doc, "trade_entries.entry_count", "trading")
    assert "Meaning of one row for Trade entries: One row = one trade" in shown(c.how_made)


@pytest.mark.xfail(reason="HON-41 needs step 5 (SRP-30, ModelInfo.glossary_names), not merged yet", strict=True)
def test_the_writer_gets_the_glossary_word_that_the_user_typed():
    """HON-41."""
    info = policy.get_model(load_company("multi_country", None, items=True).model)
    member = "trade_entries.trade_value"
    sr = SimpleNamespace(columns=[SimpleNamespace(kind="measure", member_id=member, name="n")])
    [entry] = b12_narrate._name_entries(sr, info, {member}, "What is the turnover in April?")
    assert [w.casefold() for w in entry.get("user_calls_it", [])] == ["turnover"]


# ================================================================ data as of
def _as_of(c) -> set:
    return set(c.how_made.data_as_of.values())


def test_the_card_says_data_as_of_after_the_data_queries(ask):
    """HON-50, HON-51, HON-52, HON-54: one MAX statement per table and turn, not before the data, counted; midnight
    in the zone of the area."""
    r = ask("fresh", card(fees()), card(fees(month(7)), i=2), freshness=True)
    assert [c.status for c in r.resp.answers] == ["ok", "ok"]
    assert len([s for s in r.sql if _is_max(s, "began_on")]) == 1
    assert r.resp.metrics.warehouse_statements == len(r.sql) == 3
    assert not _is_max(r.sql[0])
    for c in r.resp.answers:
        [value] = _as_of(c)
        assert value == datetime(2024, 11, 2, tzinfo=ZoneInfo("America/New_York"))
        assert c.how_made.stale is False
        assert any("data as of Nov 2, 2024" in text for text in c.how_made.date_ranges)


def test_the_shown_day_does_not_move_for_a_user_west_of_the_area(ask):
    """HON-50, HON-52: the MAX statement is after the data query."""
    r = ask("fresh", card(fees()), freshness=True, tz="Pacific/Honolulu")
    assert _is_max(r.sql[-1], "began_on")
    assert any("data as of Nov 2, 2024" in text for text in r.card.how_made.date_ranges)


def test_without_freshness_for_there_is_no_date_and_no_error(ask):
    """HON-51: guard, passes today."""
    r = ask("fresh", card(fees()))
    assert r.card.status == "ok" and _as_of(r.card) == {None}
    assert not [s for s in r.sql if _is_max(s)]


def test_a_date_in_the_future_is_not_the_newest_date(ask):
    """HON-50: on 11 Oct 2024 the agreement of 2 Nov is in the future; the newest one before is of 10 Oct."""
    r = ask("fresh", card(fees()), freshness=True, now=datetime(2024, 10, 11, 12, tzinfo=timezone.utc))
    assert any("data as of Oct 10, 2024" in text for text in r.card.how_made.date_ranges)


@pytest.mark.parametrize("role, statements, day", [(None, 1, "Oct 24, 2024"), ("no_end_date", 0, None)],
                         ids=["sees_the_column", "blocked"])
def test_no_statement_for_a_blocked_freshness_column(ask, role, statements, day):
    """HON-50: the freshness column is ended_on; the newest end date up to 3 Nov 2024 is 24 Oct 2024."""
    r = ask("ended", card(fees()), freshness=True, role=role)
    assert r.card.status == "ok" and total(r) == 18.00
    assert len([s for s in r.sql if _is_max(s, "ended_on")]) == statements
    if day:
        assert any(f"data as of {day}" in text for text in r.card.how_made.date_ranges)
    else:
        assert _as_of(r.card) == {None}


@pytest.mark.parametrize("error", [GatewayRefusal("statement_cap_exceeded"), RuntimeError("x")],
                         ids=["cap", "failure"])
def test_a_failed_freshness_statement_still_answers(ask, gateway, error):
    """HON-57."""
    gateway.fail = error
    r = ask("fresh", card(fees()), freshness=True)
    assert gateway.failed == 1
    assert r.card.status == "ok" and total(r) == 18.00
    assert _as_of(r.card) == {None} and found(r.card) == []


def test_the_bank_balance_says_data_as_of(ask):
    """HON-50, HON-53, HON-54: not stale one day later."""
    r = ask("bank", card(bank_ir()), freshness=True, now=datetime(2025, 3, 21, 12, tzinfo=timezone.utc))
    assert r.card.status == "ok"
    assert [s.subtitle.split(" | ")[-1] for s in r.shaped] == ["data as of 2025-03-20"]
    assert r.card.how_made.stale is False and found(r.card) == []


def test_late_data_gives_a_warning_and_days_without_data(ask):
    """HON-54, HON-56: days after the newest date are "no data yet"."""
    time = days(date(2025, 3, 18), date(2025, 3, 26))
    r = ask("bank", card(bank_ir(time=time, time_grain="day"), purposes=["trend"]), freshness=True,
            now=datetime(2025, 3, 25, 12, tzinfo=timezone.utc))
    assert r.card.status == "ok" and r.card.how_made.stale is True
    assert found(r.card) == [("warning", "Data may be late. The newest data is from 20.03.2025.")]
    assert {f"2025-03-{d}" for d in range(21, 26)} <= set(r.shaped[0].no_data_buckets)


def test_a_table_limit_larger_than_the_client_limit(ask):
    """HON-55."""
    r = ask("bank_limit", card(bank_ir()), freshness=True, now=datetime(2025, 3, 25, 12, tzinfo=timezone.utc))
    assert _as_of(r.card) == {datetime(2025, 3, 20, tzinfo=ZoneInfo("Europe/Berlin"))}
    assert r.card.how_made.stale is False and found(r.card) == []


def test_a_card_over_two_tables_takes_the_oldest_date(ask):
    """HON-53: balances up to 20 March, loans up to 1 March."""
    r = ask("bank_loans", card(bank_ir(), bank_ir("loan_book.principal_total", "lending"),
                               purposes=["headline_kpi", "headline_kpi"]),
            freshness=True, now=datetime(2025, 3, 21, 12, tzinfo=timezone.utc))
    assert r.card.status == "ok"
    assert _as_of(r.card) == {datetime(2025, 3, 1, tzinfo=ZoneInfo("Europe/Berlin"))}


def test_a_model_without_the_items_answers_as_before(ask):
    """HON-60: guard, passes today. No freshness in the model and no records: one statement, no new text."""
    r = ask("plain", card(fees()), freshness=True)
    assert r.card.status == "ok" and total(r) == 18.00
    assert len(r.sql) == r.resp.metrics.warehouse_statements == 1
    assert _as_of(r.card) == {None} and r.card.how_made.stale is False
    assert r.card.narrative == "The result is shown below." and r.card.narrative_notice is None
    assert getattr(r.card, "data_problems", []) == []
    assert not [n for n in shown(r.card.how_made) if n.startswith(("Business rule", "Meaning of one row"))]
