"""Step 16, watchlist (spec block EF, 6.2): DSH-8 to DSH-12 on the server, UI-1, UI-4, UI-8, UI-9, UI-12, UI-13, UI-15.

The routes run on the published synthetic model; `routes_watch.run_plan` is a recording fake, except in one test
(real engine and gateway). Synthetic names only."""
from __future__ import annotations

import asyncio
import importlib
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.util import find_spec
from types import SimpleNamespace

import psycopg
import pytest

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.db import connect
from phase_b.db.user_scope import user_scope
from tests import ui_common as ui
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.meta import META

ROUTES_MODULE = "phase_b.api.routes_watch"
AREA, AREA_Z = "view_a", "view_z"
A, RATIO, B = "events_a.measure_a", "events_a.ratio_a", "events_a.measure_b"
REGION = "events_a.region_code"
NOT_OFFERED = "event_items_a.measure_c"
SHARE, MONEY, MIXED = "events_a.share_a", "events_a.money_a", "events_a.mixed_a"
ROLE_BLIND = "role_no_measure_a"        # all rows, measure_a blocked
ROLE_ONE_AREA = "role_one_area"         # all rows, view_a only
ROLE_UNKNOWN = "role_not_in_the_model"  # B1 refuses: zero grants
FAILURE_MARK = "ZZRUNFAILUREMARKER"
CHECK_KEYS = {"rule_id", "state", "value_text", "difference_text", "value_position", "limit_position", "message"}
NULLABLE = ("area", "measure", "measure_label", "scope_value", "scope_label", "limit", "limit_text", "unit_label")


# ================================================================ the worlds
def _fx(dsn):
    return SimpleNamespace(name="alpha", dsn=dsn, model=FIXTURES / "alpha" / "model.yaml", meta=META["alpha"])


def _mutate(dsn):
    def mutate(doc):
        view = h.views(doc)[0]
        view["ext"].update(page={"main_measure": A, "ranking_dimension": REGION}, default_kpis=[A, RATIO])
        h.metric(doc, "events_a", "ratio_a")["display_name"] = "Shown ratio"
        h.views(doc).append({"name": AREA_Z, "datasets": ["events_a"], "measures": [B], "dimensions": [REGION],
                             "time_dimensions": ["events_a.date_a"],
                             "ext": {"default_time_dim": "events_a.date_a", "default_kpis": [B]}})
        w4.m_role_g(doc, _fx(dsn))                                      # grants: code_1 only
        h.tenant(doc)["roles"] += [{"name": ROLE_BLIND, "access_scope": "all_rows", "column_blocks": [A]},
                                   {"name": ROLE_ONE_AREA, "access_scope": "all_rows", "allowed_views": [AREA]}]
    return mutate


def _units(dsn):
    """One more world: a percentage, an amount of money and a number whose unit only its rows say."""
    def mutate(doc):
        _mutate(dsn)(doc)
        metrics = h.dataset(doc, "events_a")["metrics"]
        for name, sql, ext in (("share_a", "SUM(qty_a) / NULLIF(SUM(amount_a), 0)",
                                {"unit": "pct", "additivity": "non_additive"}),
                               ("money_a", "SUM(amount_a)", {"unit": "USD", "additivity": "additive"}),
                               ("mixed_a", "SUM(amount_a)", {"unit_column": "region_code", "additivity": "additive"})):
            metrics.append({"name": name, "expression": {"sql": sql}, "datatype": "Decimal",
                            "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": ext}]})
        view = h.views(doc)[0]
        view["measures"] += [SHARE, MONEY, MIXED]
        view["ext"]["default_kpis"] += [SHARE, MONEY, MIXED]
    return mutate


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    return ui.make_world(fixture_alpha, pb_db, _mutate(fixture_alpha))


@pytest.fixture(scope="module")
def units(pb_db, fixture_alpha):
    return ui.make_world(fixture_alpha, pb_db, _units(fixture_alpha))


# ================================================================ helpers
class NoLlm:
    def __init__(self):
        self.calls = []

    async def run(self, **kw):
        self.calls.append(kw)
        raise AssertionError("the watchlist must not call a model")


class Run:
    """Recording fake of run_plan. `answer`: a number, None, an exception, or a function of the plan."""

    def __init__(self, monkeypatch, answer=None):
        self.answer, self.calls = answer, []
        if find_spec(ROUTES_MODULE) is not None:        # absent: the HTTP test fails on its own status assert
            monkeypatch.setattr(importlib.import_module(ROUTES_MODULE), "run_plan", self)

    def __call__(self, api, ctx, plan):
        self.calls.append((ctx, plan))
        out = self.answer(plan) if callable(self.answer) else self.answer
        if isinstance(out, BaseException):
            raise out
        return out


def ok(res, status=200):
    assert res.status_code == status, (res.status_code, res.text)
    return res.json() if status != 204 else res.content


def refused(res, status, code):
    assert (res.status_code, res.json()) == (status, {"detail": code})


def rule(measure=A, limit=100, *, area=AREA, scope=None, above=True, enabled=True) -> dict:
    body = {"area": area, "measure": measure, "above": above, "limit": limit, "enabled": enabled}
    return body if scope is None else {**body, "scope_value": scope}


class User:
    def __init__(self, client, world, keys, *, role=None, uid=None):
        self.client, self.world, self.keys = client, world, keys
        self.uid = uid or f"u_{uuid.uuid4().hex[:12]}"
        self.role = role or world.role

    def as_role(self, role):
        return User(self.client, self.world, self.keys, role=role, uid=self.uid)

    def call(self, method, path, body=None, *, raw=None):
        headers = {"Authorization": "Bearer " + ui.token(self.world, self.keys, self.role, self.uid)}
        if body is not None:
            raw = json.dumps(body)                       # allows NaN and Infinity
        return self.client.request(method, path, headers=headers, content=raw)

    def add(self, *a, **kw) -> dict:
        return ok(self.call("POST", "/watch-rules", rule(*a, **kw)), 201)

    def listing(self) -> dict:
        return ok(self.call("GET", "/watch-rules"))

    def check(self) -> dict:
        return ok(self.call("POST", "/watch-rules/check"))


def _client(world, pb_db, keys, llm=None):
    deps = ui.make_deps(world, pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[world.ir()])))
    return ui.served(pb_db, keys.pub, replace(deps, llm=llm or NoLlm()))


@pytest.fixture
def client(world, pb_db, keys):
    llm = NoLlm()
    yield _client(world, pb_db, keys, llm)
    assert llm.calls == []


@pytest.fixture
def user(client, world, keys):
    return User(client, world, keys)


def state_only(entry, state):
    assert set(entry) == CHECK_KEYS and entry["state"] == state
    assert [entry[k] for k in CHECK_KEYS - {"rule_id", "state"}] == [None] * 5


def assert_unavailable(entry) -> str:
    assert set(entry) == CHECK_KEYS and entry["state"] == "unavailable"
    assert isinstance(entry["message"], str) and entry["message"].strip()
    assert [entry[k] for k in CHECK_KEYS - {"rule_id", "state", "message"}] == [None] * 4
    return entry["message"]


def areas(listing) -> dict:
    return {a["area"]: a for a in listing["options"]["areas"]}


def codes(*numbers) -> list[dict]:
    return [{"value": f"code_{i}", "label": f"code_{i}"} for i in numbers]


def assert_hollow(got, made):
    assert got["rule_id"] == made["rule_id"]
    assert {k: got[k] for k in NULLABLE} == dict.fromkeys(NULLABLE)


def pos(x):
    return None if x is None else pytest.approx(x, abs=1e-5)


# ================================================================ create, list, change, delete
def test_a_rule_is_created_listed_changed_and_deleted_without_a_query(user, monkeypatch):
    """DSH-8, DSH-9, UI-1: the reply carries labels and the limit as text; no route but check runs a query."""
    run = Run(monkeypatch, 1.0)
    made = user.add(A, 1234.5)
    assert isinstance(made["rule_id"], str) and made["rule_id"]
    assert made == {"rule_id": made["rule_id"], "area": AREA, "measure": A, "measure_label": "Measure a",
                    "scope_value": None, "scope_label": "All", "above": True, "limit": 1234.5,
                    "limit_text": "1,234.5 unit_a", "unit_label": "unit_a", "enabled": True}
    assert user.listing()["rules"] == [made]

    body = rule(RATIO, 50, scope="code_2", above=False, enabled=False)
    changed = ok(user.call("PUT", f"/watch-rules/{made['rule_id']}", body))
    assert changed == {"rule_id": made["rule_id"], "area": AREA, "measure": RATIO, "measure_label": "Shown ratio",
                       "scope_value": "code_2", "scope_label": "code_2", "above": False, "limit": 50,
                       "limit_text": "50 unit_a", "unit_label": "unit_a", "enabled": False}
    assert user.listing()["rules"] == [changed]

    assert ok(user.call("DELETE", f"/watch-rules/{made['rule_id']}"), 204) == b""
    assert user.listing()["rules"] == []
    assert user.check() == {"period_text": "Last 30 complete days", "outside_count": 0, "rules": []}
    assert run.calls == []


def test_the_options_offer_main_and_default_measures_once_and_the_ranking_values(user, monkeypatch):
    """DSH-9, UI-9: each offered measure once, with label and unit; per area the values of its ranking dimension."""
    run = Run(monkeypatch)
    got = user.listing()
    assert got["rules"] == []
    options = got["options"]
    assert set(options) == {"measures", "areas"}
    assert sorted(options["measures"], key=lambda m: (m["area"], m["measure"])) == [
        {"area": AREA, "measure": A, "label": "Measure a", "unit_label": "unit_a"},
        {"area": AREA, "measure": RATIO, "label": "Shown ratio", "unit_label": "unit_a"},
        {"area": AREA_Z, "measure": B, "label": "Measure b", "unit_label": "unit_a"}]
    assert len(options["areas"]) == 2
    assert areas(got) == {AREA: {"area": AREA, "scope_label": "Region code", "scopes": codes(1, 2, 3, 4, 5)},
                          AREA_Z: {"area": AREA_Z, "scope_label": None, "scopes": []}}
    assert run.calls == []


@pytest.mark.parametrize("role,values", [(w4.ROLE_G, (1,)), ("role_a", (1, 2))])
def test_a_restricted_role_is_offered_only_its_values(user, monkeypatch, role, values):
    """DSH-9, UI-9."""
    Run(monkeypatch)
    assert areas(user.as_role(role).listing())[AREA]["scopes"] == codes(*values)


def test_a_hidden_measure_and_area_are_not_offered(user, monkeypatch):
    """DSH-9, UI-9."""
    Run(monkeypatch)
    offered = {(m["area"], m["measure"]) for m in user.listing()["options"]["measures"]}
    assert {(AREA, A), (AREA_Z, B)} <= offered                                                   # control
    assert A not in {m["measure"] for m in user.as_role(ROLE_BLIND).listing()["options"]["measures"]}
    got = user.as_role(ROLE_ONE_AREA).listing()
    assert {m["area"] for m in got["options"]["measures"]} == {AREA} and set(areas(got)) == {AREA}


# ================================================================ check: the plan, states, texts, positions
@pytest.mark.parametrize("area,measure,scope", [(AREA, A, None), (AREA, A, "code_3"), (AREA, RATIO, "code_1"),
                                                (AREA_Z, B, None)])
def test_check_runs_one_plan_of_the_last_30_complete_days(user, world, monkeypatch, area, measure, scope):
    """DSH-10, DSH-11: the exact plan and the context of the asking user."""
    run = Run(monkeypatch, 500.0)
    made = user.add(measure, 100, area=area, scope=scope)
    got = user.check()
    assert [r["rule_id"] for r in got["rules"]] == [made["rule_id"]]
    (ctx, plan), = run.calls
    filters = [] if scope is None else [Filter(member=REGION, op="eq", values=[scope])]
    want = IRv1(view=area, measures=[measure], filters=filters,
                time=TimeRange(kind="relative", unit="day", n=30, anchor="completed"))
    assert plan.route == "data" and [p.model_dump() for p in plan.query_plans] == [want.model_dump()]
    assert (ctx.tenant_id, ctx.user.user_id, ctx.user.roles) == (world.tenant, user.uid, [world.role])
    assert ctx.user.policy_hash and ctx.model_version == world.version


@pytest.mark.parametrize("above,value,limit,state", [
    (True, 101, 100, "triggered"), (True, 100.01, 100, "triggered"), (True, 100, 100, "within"),
    (True, 99.99, 100, "within"), (False, 99, 100, "triggered"), (False, 99.99, 100, "triggered"),
    (False, 100, 100, "within"), (False, 100.01, 100, "within"), (True, -5, 100, "within"),
    (False, -5, 100, "triggered"), (True, 0, 0, "within"), (False, 0, 0, "within")])
def test_the_state_of_a_rule(user, monkeypatch, above, value, limit, state):
    """DSH-11: exactly at the limit is within, above and below."""
    Run(monkeypatch, float(value))
    user.add(A, limit, above=above)
    got = user.check()
    assert got["period_text"] == "Last 30 complete days" and set(got) == {"period_text", "outside_count", "rules"}
    entry, = got["rules"]
    assert set(entry) == CHECK_KEYS and entry["state"] == state and entry["message"] is None
    assert got["outside_count"] == (1 if state == "triggered" else 0)


@pytest.mark.parametrize("value,limit,value_text,limit_text,difference", [
    (1234.5, 1000, "1,234.5 unit_a", "1,000 unit_a", "+234.5 unit_a"),
    (300, 100, "300 unit_a", "100 unit_a", "+200 unit_a"),
    (100, 300, "100 unit_a", "300 unit_a", "-200 unit_a"),
    (100, 100, "100 unit_a", "100 unit_a", "0 unit_a"),
    (0, 100, "0 unit_a", "100 unit_a", "-100 unit_a"),
    (-5, 100, "-5 unit_a", "100 unit_a", "-105 unit_a"),
    (100, -5, "100 unit_a", "-5 unit_a", "+105 unit_a"),
    (1_250_000, 95_250, "1,250,000 unit_a", "95,250 unit_a", "+1,154,750 unit_a")])     # never "95.25 K"
def test_value_limit_and_difference_are_server_texts(user, monkeypatch, value, limit, value_text, limit_text,
                                                     difference):
    """DSH-9, DSH-11, UI-1."""
    Run(monkeypatch, float(value))
    assert user.add(A, limit)["limit_text"] == limit_text
    entry, = user.check()["rules"]
    assert (entry["value_text"], entry["difference_text"]) == (value_text, difference)


@pytest.mark.parametrize("value,limit,value_position,limit_position", [
    (200, 100, 0.909091, 0.454545), (100, 200, 0.454545, 0.909091), (100, 100, 0.909091, 0.909091),
    (0, 100, 0.0, 0.909091), (100, 0, 0.909091, 0.0), (0, 0, None, None), (-5, 100, None, None),
    (100, -5, None, None), (-10, -5, None, None)])
def test_the_two_bar_positions(user, monkeypatch, value, limit, value_position, limit_position):
    """DSH-11: the bar is 1.1 x the larger number; no bar for a negative number or for two zeros."""
    Run(monkeypatch, float(value))
    user.add(A, limit)
    entry, = user.check()["rules"]
    assert entry["value_position"] == pos(value_position) and entry["limit_position"] == pos(limit_position)


def test_texts_follow_the_locale_of_the_tenant(pb_db, fixture_alpha, keys, monkeypatch):
    """UI-1: de_DE."""
    def german(doc):
        _mutate(fixture_alpha)(doc)
        h.tenant(doc)["locale"]["babel_locale"] = "de_DE"

    world = ui.make_world(fixture_alpha, pb_db, german)
    user = User(_client(world, pb_db, keys), world, keys)
    Run(monkeypatch, 1234.5)
    assert user.add(A, 1000)["limit_text"] == "1.000 unit_a"
    assert user.listing()["rules"][0]["limit_text"] == "1.000 unit_a"
    entry, = user.check()["rules"]
    assert (entry["value_text"], entry["difference_text"]) == ("1.234,5 unit_a", "+234,5 unit_a")


@pytest.mark.parametrize("above,value,limit,state,value_text,difference,positions", [
    (True, 0.15, 12, "triggered", "15%", "+3 pp", (0.909091, 0.727273)),
    (True, 0.09, 12, "within", "9%", "-3 pp", (0.681818, 0.909091)),
    (True, 0.12, 12, "within", "12%", "0 pp", (0.909091, 0.909091)),
    (True, 0.07, 7, "within", "7%", "0 pp", (0.909091, 0.909091)),
    (False, 0.07, 7, "within", "7%", "0 pp", (0.909091, 0.909091))])
def test_a_percentage_is_typed_as_shown_and_compared_without_a_float_error(units, pb_db, keys, monkeypatch, above,
                                                                          value, limit, state, value_text,
                                                                          difference, positions):
    """DSH-9, DSH-11: the user types 12 for 12 %; our values are fractions; differences in percentage points."""
    Run(monkeypatch, value)
    user = User(_client(units, pb_db, keys), units, keys)
    made = user.add(SHARE, limit, above=above)
    assert (made["limit"], made["limit_text"], made["unit_label"]) == (limit, f"{limit}%", "%")
    assert user.listing()["rules"] == [made]
    entry, = user.check()["rules"]
    assert (entry["state"], entry["value_text"], entry["difference_text"]) == (state, value_text, difference)
    assert (entry["value_position"], entry["limit_position"]) == tuple(map(pos, positions))


@pytest.mark.parametrize("value,limit,value_text,limit_text,difference", [
    (300, 100, "$300", "$100", "+$200"), (100, 300, "$100", "$300", "-$200"),
    (-5, 100, "-$5", "$100", "-$105"), (100, -5, "$100", "-$5", "+$105"), (100, 100, "$100", "$100", "$0")])
def test_the_sign_stands_before_the_currency_symbol(units, pb_db, keys, monkeypatch, value, limit, value_text,
                                                    limit_text, difference):
    """DSH-9, DSH-11, UI-1."""
    Run(monkeypatch, float(value))
    user = User(_client(units, pb_db, keys), units, keys)
    assert user.add(MONEY, limit)["limit_text"] == limit_text
    entry, = user.check()["rules"]
    assert (entry["value_text"], entry["difference_text"]) == (value_text, difference)


def test_units_of_the_options_and_of_a_measure_without_a_fixed_unit(units, pb_db, keys, monkeypatch):
    """DSH-9: "%" for a percentage, the code for money, "" when only the rows say the unit."""
    Run(monkeypatch, 5.0)
    user = User(_client(units, pb_db, keys), units, keys)
    labels = {m["measure"]: m["unit_label"] for m in user.listing()["options"]["measures"]}
    assert (labels[SHARE], labels[MONEY], labels[MIXED]) == ("%", "USD", "")
    made = user.add(MIXED, 10)
    assert (made["limit_text"], made["unit_label"]) == ("10", "")
    assert user.check()["rules"][0]["value_text"] == "5"


def test_a_very_large_limit_does_not_break_the_list(user, monkeypatch):
    """DSH-9: any finite limit that is accepted can be shown."""
    Run(monkeypatch, 1.0)
    made = user.add(A, 1e40)
    assert made["limit"] == 1e40 and made["limit_text"].endswith(" unit_a")
    assert user.listing()["rules"] == [made]
    assert user.check()["rules"][0]["state"] == "within"


def test_no_data_is_never_shown_as_zero(user, monkeypatch):
    """DSH-11, DSH-12, UI-4: an unknown value is not 0, has no position and does not count."""
    run = Run(monkeypatch, None)
    user.add(A, 100, above=False)
    got = user.check()
    entry, = got["rules"]
    assert entry["state"] == "no_data" and got["outside_count"] == 0 and len(run.calls) == 1
    assert entry["value_text"] == "(no value)"
    assert (entry["difference_text"], entry["value_position"], entry["limit_position"]) == (None, None, None)


def test_a_paused_rule_runs_nothing_and_does_not_count(user, monkeypatch):
    """DSH-8, DSH-12."""
    run = Run(monkeypatch, 500.0)
    paused = user.add(A, 100, enabled=False)
    got = user.check()
    state_only(got["rules"][0], "paused")
    assert got["outside_count"] == 0 and run.calls == []
    ok(user.call("PUT", f"/watch-rules/{paused['rule_id']}", rule(A, 100)))                  # control: enabled
    got = user.check()
    assert got["rules"][0]["state"] == "triggered" and got["outside_count"] == 1 and len(run.calls) == 1


def test_one_failing_run_does_not_stop_the_others(user, monkeypatch):
    """DSH-11, DSH-12: order as in the list; the text of the failure is not in the reply."""
    def answer(plan):
        scope = plan.query_plans[0].filters[0].values[0]
        return {"code_1": 500.0, "code_2": RuntimeError(FAILURE_MARK), "code_3": 50.0, "code_4": 700.0}[scope]

    run = Run(monkeypatch, answer)
    made = [user.add(A, 100, scope=f"code_{i}") for i in range(1, 5)]
    listed = [r["rule_id"] for r in user.listing()["rules"]]
    assert sorted(listed) == sorted(r["rule_id"] for r in made)
    res = user.call("POST", "/watch-rules/check")
    got = ok(res)
    assert FAILURE_MARK not in res.text
    assert [r["rule_id"] for r in got["rules"]] == listed and len(run.calls) == 4
    by_id = {r["rule_id"]: r for r in got["rules"]}
    entries = [by_id[r["rule_id"]] for r in made]
    assert [e["state"] for e in entries] == ["triggered", "unavailable", "within", "triggered"]
    assert [e["value_text"] for e in entries] == ["500 unit_a", None, "50 unit_a", "700 unit_a"]
    assert [entries[1][k] for k in ("difference_text", "value_position", "limit_position")] == [None] * 3
    assert got["outside_count"] == 2


# ================================================================ rights after a rule exists
@pytest.mark.parametrize("role,made_with,secrets", [
    (ROLE_BLIND, {"measure": A, "scope": "code_3"}, ["Measure a", "measure_a", "code_3"]),
    (w4.ROLE_G, {"measure": A, "scope": "code_2"}, ["code_2"]),
    (ROLE_ONE_AREA, {"measure": B, "area": AREA_Z}, ["Measure b", "measure_b", AREA_Z])],
    ids=["measure", "scope_value", "area"])
def test_a_rule_on_a_hidden_thing_shows_nothing_and_runs_nothing(user, monkeypatch, role, made_with, secrets):
    """DSH-12, UI-9: no label, limit or value anywhere in the reply; it can still be deleted."""
    run = Run(monkeypatch, 8765.0)
    made = user.add(limit=4321, **made_with)
    assert user.check()["rules"][0]["value_text"] == "8,765 unit_a"                             # control
    run.calls.clear()
    other = user.as_role(role)

    listed = other.call("GET", "/watch-rules")
    got = ok(listed)
    entry, = got["rules"]
    assert_hollow(entry, made)
    checked = other.call("POST", "/watch-rules/check")
    result = ok(checked)
    assert_unavailable(result["rules"][0])
    assert result["outside_count"] == 0 and run.calls == []

    hidden = [*secrets, "4321", "4,321", "8765", "8,765"]
    for one in got["options"]["areas"]:
        one.pop("scopes")                        # a blind role still sees code_3 there, as a value of its own
    for text in (json.dumps(got), checked.text):
        text = text.replace(made["rule_id"], "ID")
        assert [s for s in hidden if s in text] == []
    assert ok(other.call("DELETE", f"/watch-rules/{made['rule_id']}"), 204) == b""
    assert user.listing()["rules"] == []


def test_a_paused_rule_on_a_hidden_thing_is_unavailable(user, monkeypatch):
    """DSH-12: not "paused", and no query."""
    run = Run(monkeypatch, 500.0)
    user.add(A, 100, enabled=False)
    state_only(user.check()["rules"][0], "paused")                                              # control
    assert_unavailable(user.as_role(ROLE_BLIND).check()["rules"][0])
    assert run.calls == []


def _next_version(fixture_alpha, pb_db, world, change) -> None:
    fx = _fx(fixture_alpha)
    doc = w4.doc_of(fx)
    _mutate(fixture_alpha)(doc)
    change(doc)
    new = w4.publish_doc(fx, pb_db, doc, tenant=world.tenant, index=True)
    w4.release_version(pb_db, world.tenant, world.version, new.version)


def test_a_measure_that_is_no_longer_offered_still_runs(pb_db, fixture_alpha, keys, monkeypatch):
    """DSH-9, DSH-12: it left the default KPIs but is still in the area; a change needs an offered measure."""
    world = ui.make_world(fixture_alpha, pb_db, _mutate(fixture_alpha))
    user = User(_client(world, pb_db, keys), world, keys)
    run = Run(monkeypatch, 500.0)
    made = user.add(RATIO, 100)
    _next_version(fixture_alpha, pb_db, world, lambda doc: h.views(doc)[0]["ext"].update(default_kpis=[A]))

    got = user.listing()
    assert got["rules"] == [made]
    assert RATIO not in {m["measure"] for m in got["options"]["measures"]}
    entry, = user.check()["rules"]
    assert (entry["state"], entry["value_text"]) == ("triggered", "500 unit_a") and len(run.calls) == 1
    path = f"/watch-rules/{made['rule_id']}"
    refused(user.call("PUT", path, rule(RATIO, 100)), 422, "invalid_request")
    assert user.listing()["rules"] == [made]
    ok(user.call("PUT", path, rule(A, 100)))                                                   # control


def test_a_ranking_dimension_with_live_lookup_offers_no_values(pb_db, fixture_alpha, keys, monkeypatch):
    """DSH-9: its label and an empty list; a rule with a value is refused, one without works."""
    def live(doc):
        _mutate(fixture_alpha)(doc)
        h.dim_ext(doc, "events_a", "region_code")["lookup_mode"] = "live"

    world = ui.make_world(fixture_alpha, pb_db, live)
    user = User(_client(world, pb_db, keys), world, keys)
    Run(monkeypatch, 500.0)
    assert areas(user.listing())[AREA] == {"area": AREA, "scope_label": "Region code", "scopes": []}
    refused(user.call("POST", "/watch-rules", rule(A, 100, scope="code_1")), 422, "invalid_request")
    user.add(A, 100)                                                                            # control
    assert user.check()["rules"][0]["state"] == "triggered"


def test_hidden_and_gone_give_the_same_state_and_message(pb_db, fixture_alpha, keys, monkeypatch):
    """DSH-12: measure, area and scope value that left the model; also options without a ranking dimension."""
    world = ui.make_world(fixture_alpha, pb_db, _mutate(fixture_alpha))
    client = _client(world, pb_db, keys)
    user = User(client, world, keys)
    run = Run(monkeypatch, 500.0)
    gone = [user.add(RATIO, 4321), user.add(B, 4321, area=AREA_Z), user.add(A, 4321, scope="code_1")]
    kept = user.add(A, 100)
    hidden = user.as_role(ROLE_BLIND).check()["rules"]
    messages = {assert_unavailable(r) for r in hidden if r["rule_id"] == kept["rule_id"]}
    assert len(messages) == 1

    fx = _fx(fixture_alpha)
    doc = w4.doc_of(fx)
    _mutate(fixture_alpha)(doc)
    view = h.views(doc)[0]
    view["measures"].remove(RATIO)
    view["ext"].update(page={"main_measure": A}, default_kpis=[A])
    del h.views(doc)[1]
    new = w4.publish_doc(fx, pb_db, doc, tenant=world.tenant, index=True)
    w4.release_version(pb_db, world.tenant, world.version, new.version)

    run.calls.clear()
    got = user.listing()
    by_id = {r["rule_id"]: r for r in got["rules"]}
    for made in gone:
        assert_hollow(by_id[made["rule_id"]], made)
    assert by_id[kept["rule_id"]] == kept
    assert got["options"]["areas"] == [{"area": AREA, "scope_label": None, "scopes": []}]
    result = user.check()
    states = {r["rule_id"]: r for r in result["rules"]}
    assert {assert_unavailable(states[m["rule_id"]]) for m in gone} == messages
    assert states[kept["rule_id"]]["state"] == "triggered" and result["outside_count"] == 1
    assert len(run.calls) == 1
    refused(user.call("POST", "/watch-rules", rule(A, 1, scope="code_1")), 422, "invalid_request")
    user.add(A, 1)                                                                              # control
    assert ok(user.call("DELETE", f"/watch-rules/{gone[0]['rule_id']}"), 204) == b""


# ================================================================ refusals
BAD = {      # name: (body, role)
    "unknown_measure": (rule("events_a.nothing"), None),
    "measure_not_offered": (rule(NOT_OFFERED), None),
    "measure_of_another_area": (rule(B), None),
    "hidden_measure": (rule(A), ROLE_BLIND),
    "unknown_area": (rule(area="view_nothing"), None),
    "hidden_area": (rule(B, area=AREA_Z), ROLE_ONE_AREA),
    "unknown_scope_value": (rule(scope="code_99"), None),
    "hidden_scope_value": (rule(scope="code_2"), w4.ROLE_G),
    "scope_without_ranking_dimension": (rule(B, area=AREA_Z, scope="code_1"), None),
    "limit_nan": (rule(limit=float("nan")), None),
    "limit_infinite": (rule(limit=float("inf")), None),
    "limit_minus_infinite": (rule(limit=float("-inf")), None),
    "limit_text": (rule(limit="many"), None),
    "unknown_key": ({**rule(), "extra": 1}, None),
    "user_key": ({**rule(), "user_id": "u_other"}, None),
    "tenant_key": ({**rule(), "tenant_id": "t_other"}, None),
    "no_measure": ({k: v for k, v in rule().items() if k != "measure"}, None),
}


@pytest.mark.parametrize("name", list(BAD))
def test_a_bad_rule_is_refused_and_changes_nothing(user, monkeypatch, name):
    """UI-8, UI-9: the same 422 on create and on change."""
    Run(monkeypatch)
    body, role = BAD[name]
    asking = user if role is None else user.as_role(role)
    control = rule(B, area=AREA_Z) if role == ROLE_BLIND else rule(A, scope="code_1")   # blind: no measure_a, ratio_a
    made = ok(asking.call("POST", "/watch-rules", control), 201)
    refused(asking.call("POST", "/watch-rules", body), 422, "invalid_request")
    refused(asking.call("PUT", f"/watch-rules/{made['rule_id']}", body), 422, "invalid_request")
    assert asking.listing()["rules"] == [made]
    assert ok(asking.call("PUT", f"/watch-rules/{made['rule_id']}", control)) == made


def test_a_user_has_at_most_20_rules(user, monkeypatch):
    """UI-15."""
    Run(monkeypatch)
    made = [user.add(A, i) for i in range(20)]
    refused(user.call("POST", "/watch-rules", rule()), 422, "limit_reached")
    assert len(user.listing()["rules"]) == 20
    ok(user.call("PUT", f"/watch-rules/{made[0]['rule_id']}", rule(A, 7)))                   # change still works
    ok(user.call("DELETE", f"/watch-rules/{made[1]['rule_id']}"), 204)
    user.add(A, 1)
    User(user.client, user.world, user.keys).add(A, 1)                                       # another user


def test_the_rules_of_another_user_do_not_exist(user, client, world, keys, monkeypatch):
    """UI-12: the same 404 as for an unknown id; nothing listed, run or changed."""
    run = Run(monkeypatch, 500.0)
    made = user.add(A, 100)
    other = User(client, world, keys)
    for rule_id in (made["rule_id"], str(uuid.uuid4()), "nothing", "a%00b"):
        refused(other.call("PUT", f"/watch-rules/{rule_id}", rule(A, 1)), 404, "not_found")
        refused(other.call("DELETE", f"/watch-rules/{rule_id}"), 404, "not_found")
    assert other.listing()["rules"] == []
    assert other.check()["rules"] == [] and run.calls == []
    assert user.listing()["rules"] == [made]
    ok(user.call("PUT", f"/watch-rules/{made['rule_id']}", rule(A, 2)))                      # control
    ok(user.call("DELETE", f"/watch-rules/{made['rule_id']}"), 204)
    refused(user.call("DELETE", f"/watch-rules/{made['rule_id']}"), 404, "not_found")


ROUTES = {"list": ("GET", "/watch-rules", None, 200), "create": ("POST", "/watch-rules", rule(), 201),
          "change": ("PUT", "/watch-rules/{id}", rule(), 200), "delete": ("DELETE", "/watch-rules/{id}", None, 204),
          "check": ("POST", "/watch-rules/check", None, 200)}


@pytest.mark.parametrize("name", list(ROUTES))
def test_each_route_needs_a_token_and_a_grant(user, client, monkeypatch, name):
    """UI-8, UI-12 (spec 2.2): 401 without or with a bad token, 403 with zero grants; nothing runs."""
    run = Run(monkeypatch, 1.0)
    method, path, body, status = ROUTES[name]
    path = path.replace("{id}", user.add()["rule_id"])
    content = None if body is None else json.dumps(body)
    for headers in ({}, {"Authorization": "Bearer not-a-token"}):
        refused(client.request(method, path, headers=headers, content=content), 401, "unauthorized")
    refused(user.as_role(ROLE_UNKNOWN).call(method, path, body), 403, "no_access")
    assert run.calls == []
    ok(user.call(method, path, body), status)


def test_the_body_is_read_only_after_the_token(user, client, monkeypatch):
    """UI-8: an anonymous caller with a bad body learns nothing."""
    Run(monkeypatch)
    refused(client.post("/watch-rules", content=b"{not json"), 401, "unauthorized")
    refused(user.call("POST", "/watch-rules", raw=b"{not json"), 422, "invalid_request")
    user.add()


# ================================================================ the real engine and gateway
WINDOW_SQL = ("SELECT SUM(amount_a) FROM wh_a.events_a "         # 30 complete days before 15 Mar 2025
              "WHERE date_a >= DATE '2025-02-13' AND date_a < DATE '2025-03-15'")


def test_a_limited_user_gets_the_value_of_the_limited_rows(world, pb_db, keys, fixture_alpha, monkeypatch):
    """DSH-10, DSH-11: one rule, two roles, real engine; the numbers equal hand-written SQL."""
    from phase_b.engine.cube.process import CubeProcess
    from phase_b.flow import turn
    from phase_b.flow.b6_resolve import resolve_ir
    from tests.step3b_common import engine_for, ref

    every = float(ref(fixture_alpha, WINDOW_SQL)[0][0])
    limited = float(ref(fixture_alpha, WINDOW_SQL + " AND region_code = 'code_1'")[0][0])
    assert 0 < limited < every                                                                  # control
    limit = round((limited + every) / 2, 2)
    returned = []
    client = _client(world, pb_db, keys)

    proc = CubeProcess(fixture_alpha).start()
    try:
        engine, runner = engine_for(proc, fixture_alpha, pb_db)
        engine.register(world.tenant, world.version, world.manifest)

        def real(api, ctx, plan):
            resolved = resolve_ir(plan.query_plans[0], ctx, now=ui.NOW)
            result = asyncio.run(engine.run(resolved.ir, ctx.user, turn.gateway_context(ctx, uuid.uuid4().hex),
                                            today=resolved.today))
            assert result.status == "ok", (result.status, result.error_code)
            value = result.rows[0][0]
            returned.append(None if value is None else float(value))
            return returned[-1]

        if find_spec(ROUTES_MODULE) is not None:        # absent: the status assert of the first POST fails
            monkeypatch.setattr(importlib.import_module(ROUTES_MODULE), "run_plan", real)
        got = {}
        for role in (w4.ROLE_G, world.role):
            asking = User(client, world, keys, role=role)
            asking.add(A, limit)
            got[role] = asking.check()
        runner.close()
    finally:
        proc.stop()

    assert returned == [pytest.approx(limited), pytest.approx(every)]
    low, high = got[w4.ROLE_G]["rules"][0], got[world.role]["rules"][0]
    assert (low["state"], high["state"]) == ("within", "triggered")
    assert low["difference_text"].startswith("-") and high["difference_text"].startswith("+")
    assert low["value_text"].endswith("unit_a") and low["value_text"] != high["value_text"]
    top = 1.1 * every                                            # the high rule: the value is the larger number
    assert (high["value_position"], high["limit_position"]) == (pos(every / top), pos(limit / top))
    assert low["value_position"] == pos(limited / (1.1 * limit))
    assert (got[w4.ROLE_G]["outside_count"], got[world.role]["outside_count"]) == (0, 1)


# ================================================================ the database itself: row security, creates at once
RULE_COLUMNS = "rule_id, area, measure, above, limit_value, enabled"
RULE_VALUES = "'r_1', 'view_a', 'events_a.measure_a', true, 1, true"


def _need_table(conn) -> None:
    if conn.execute("SELECT to_regclass('phase_b.watch_rules')").fetchone()[0] is None:
        pytest.fail("table phase_b.watch_rules is absent")


def _insert(conn, tenant: str, uid: str) -> None:
    conn.execute(f"INSERT INTO phase_b.watch_rules (tenant_id, user_id, {RULE_COLUMNS}) "
                 f"VALUES (%s, %s, {RULE_VALUES})", (tenant, uid))


def test_the_database_refuses_the_rule_of_another_user(pb_db, admin_conn):
    """UI-12: row security checks the tenant AND the user, also for a query that names neither."""
    _need_table(admin_conn)
    assert admin_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                              "WHERE oid = 'phase_b.watch_rules'::regclass").fetchone() == (True, True)
    ten, one, two = f"t_{uuid.uuid4().hex[:8]}", "user_one", "user_two"
    count, change = "SELECT count(*) FROM phase_b.watch_rules", "UPDATE phase_b.watch_rules SET enabled = false"
    with connect.connect_app(pb_db) as conn:
        with user_scope(conn, ten, one):
            _insert(conn, ten, one)
        for tenant, uid in ((ten, two), (f"{ten}_x", one)):         # another user; the same user id of another tenant
            with user_scope(conn, tenant, uid):
                assert conn.execute(count).fetchone()[0] == 0
                assert conn.execute(change).rowcount == 0
                assert conn.execute("DELETE FROM phase_b.watch_rules").rowcount == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with user_scope(conn, tenant, uid):
                    _insert(conn, ten, one)
        with connect.tenant_scope(conn, ten):                       # the tenant alone is not enough
            assert conn.execute(count).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):   # a rule cannot be given to another user
            with user_scope(conn, ten, one):
                conn.execute("UPDATE phase_b.watch_rules SET user_id = 'user_two'")
        with user_scope(conn, ten, one):                            # control: the owner sees, changes and deletes it
            assert conn.execute(count).fetchone()[0] == 1
            assert conn.execute(change).rowcount == 1
            assert conn.execute("DELETE FROM phase_b.watch_rules").rowcount == 1


def test_rules_made_at_the_same_time_do_not_pass_the_limit(user, monkeypatch):
    """UI-15: with one place left of 20, one of four creates wins."""
    Run(monkeypatch)
    for _ in range(19):
        user.add()
    gate = threading.Barrier(4)

    def create(_):
        gate.wait(timeout=20)
        return user.call("POST", "/watch-rules", rule())

    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(create, range(4)))
    assert sorted(r.status_code for r in replies) == [201, 422, 422, 422]
    assert all(r.json() == {"detail": "limit_reached"} for r in replies if r.status_code == 422)
    assert len(user.listing()["rules"]) == 20


def test_delete_a_client_removes_its_rules(pb_db, admin_conn):
    """UI-13: the rules of the deleted client go, those of another client stay."""
    from phase_b.admin.delete_tenant import delete_tenant

    _need_table(admin_conn)
    gone, kept = f"t_{uuid.uuid4().hex[:8]}", f"t_{uuid.uuid4().hex[:8]}"
    with connect.connect_app(pb_db) as conn:
        for tenant in (gone, kept):
            with user_scope(conn, tenant, "user_one"):
                _insert(conn, tenant, "user_one")
    delete_tenant(admin_conn, gone, langfuse_delete=lambda t: None)
    assert [admin_conn.execute("SELECT count(*) FROM phase_b.watch_rules WHERE tenant_id = %s", (t,)).fetchone()[0]
            for t in (gone, kept)] == [0, 1]
