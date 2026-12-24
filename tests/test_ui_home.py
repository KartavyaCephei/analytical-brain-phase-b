"""Step 17 "Home", server part (spec block EF 6.3, HOM-1 to HOM-10, PAGE-1 to PAGE-7, 6.1): GET /home and the
standard view `focus`. Real B6, B7, Cube engine, gateway, shape and visuals; no AI (the LLM of a run raises).

The data: a throw-away warehouse of its own with hand-written rows in the tables of model alpha, one market (region)
code per row group. Today is 2025-03-15 (UTC), so the periods of the last n complete days and the n before them are
    7:  2025-03-08..03-14 against 03-01..03-07
    30: 2025-02-13..03-14 against 01-14..02-12
    90: 2024-12-15..03-14 against 2024-09-16..12-14
Each code has one amount on each of six days (ROWS), so every sum can be checked by hand.

Changes of the amount (current minus before), by hand:
    code         1      2    3    4     5      6      7     8      9    10   11
    value (30)   1000   900  800  700   600    50     300   500    -    100  40
    30 days      +10    -5   +20  -10   +10    -400   +260  new    gone 0    0
    7 days       +2     -1   +1   -3    +2     +25    -40   -      -    0    0
    90 days      -10    +5   +80  +10   -10    -20    -1000 new    0    0    0
So code_6 (biggest fall) and code_7 (biggest rise) of 30 days are NOT among the five biggest values.

code_20 to code_23 carry invented people (amount 0), for the count of people with small groups. People, by hand:
    code_20: 20 -> 12    code_21: 11 -> 18    code_22: 40 -> 2 (hidden at 5)    code_23: 3 (hidden) -> 60

A test that says "Assumption:" fixes a point that the spec leaves open."""
from __future__ import annotations

import re
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest

from phase_b import config
from phase_b.contracts.ir import Compare, IRv1
from phase_b.contracts.ui import BlockResult, ViewCreated
from phase_b.db import connect, migrate
from phase_b.engine import crossview
from phase_b.engine.cube import engine as cube_engine
from phase_b.engine.cube.live_lookup import live_for
from phase_b.engine.hidden import Masked
from phase_b.flow import standard_views
from phase_b.flow.real_steps import real_steps
from phase_b.index import distinct
from phase_b.s1.errors import LoaderRefusal
from tests import ui_common as ui
from tests.conftest import admin_conn_to
from tests.fixtures import gen_alpha, reader
from tests.fixtures import helpers as h
from tests.step3b_common import ref
from tests.test_items2_runner import cube_world
from tests.test_ui_evidence import GRADE, MEASURE, MEASURE_2, MemoryAccess, MemoryStore, labels
from tests.test_ui_evidence import AREA as MARKET
from tests.test_ui_views import NOT_FOUND, NoAI, close, numbers, pairs, refused

REGION, TIER, ZONE = "events_a.region_code", "segments_a.tier", "sites_a.area"
A, B, RATIO, TOP = "events_a.measure_a", "events_a.measure_b", "events_a.ratio_a", "events_a.amount_max"
ITEMS_C, PEOPLE = "event_items_a.measure_c", "events_a.people"
PAGE = {"main_measure": A, "ranking_dimension": REGION, "split_dimension": TIER, "filter_dimension": ZONE}
CLIENT, AREA_LABEL, ZONE_LABEL = "Client Alpha", "Area One", "Site zone"
FOCUS = "std:view_a:focus"

WINDOWS = {7: (("2025-03-08", "2025-03-15"), ("2025-03-01", "2025-03-08")),
           30: (("2025-02-13", "2025-03-15"), ("2025-01-14", "2025-02-13")),
           90: (("2024-12-15", "2025-03-15"), ("2024-09-16", "2024-12-15"))}
# days: in the last 7 | the 7 before | in 30, before both | the 30 before | in 90, before both | the 90 before
DAYS = (date(2025, 3, 10), date(2025, 3, 4), date(2025, 2, 20), date(2025, 1, 20), date(2024, 12, 20),
        date(2024, 10, 15))
ROWS = {"code_1": (10, 8, 982, 990, 0, 2000), "code_2": (10, 11, 879, 905, 0, 1800),
        "code_3": (10, 9, 781, 780, 0, 1500), "code_4": (10, 13, 677, 710, 0, 1400),
        "code_5": (12, 10, 578, 590, 0, 1200), "code_6": (30, 5, 15, 450, 0, 520),
        "code_7": (5, 45, 250, 40, 0, 1340), "code_8": (0, 0, 500, 0, 0, 0),
        "code_9": (0, 0, 0, 600, 0, 600), "code_10": (50, 50, 0, 100, 0, 200),
        "code_11": (20, 20, 0, 40, 0, 80)}
PERSONS = {"code_20": (12, 20), "code_21": (18, 11), "code_22": (2, 40), "code_23": (60, 3)}   # (now, before)

# rows that a role may see
ROLES = {"role_falls": ["code_2", "code_6"], "role_rises": ["code_3", "code_7"],
         "role_flat": ["code_10", "code_11"], "role_new_gone": ["code_8", "code_9"]}
BLOCKS = {"role_no_market": ["events_a.region_code"], "role_no_tier": ["segments_a.tier"],
          "role_no_zone": ["sites_a.area"], "role_no_amount": ["events_a.amount_a"],
          "role_no_qty": ["events_a.qty_a"]}
# a ranking column of its own: column -> the code whose rows have NULL there. code_6 is the biggest fall of 30 days,
# code_7 the biggest rise, code_2 (-5) neither
NULLED = {"no_code_6": "code_6", "no_code_7": "code_7", "no_code_2": "code_2"}
BOTH_PERIODS = "only values with data in both periods are compared"
WHY_WORDS = ("because", "due to", "driven", "explain", "caus", "contribut", "reason", "forecast", "expect", "will ",
             "likely", "share of")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


# ================================================================ the warehouse of this file
def _events() -> list[tuple]:
    out: list[tuple] = []

    def add(day, code, amount, qty, person=None):
        part = 1 if int(code.split("_")[1]) % 2 else 2          # odd codes: tier_1 and area_1; even: tier_2, area_2
        out.append((len(out) + 1, day, part, part, code, amount, qty, len(out) + 1,
                    person, None if person is None else f"Person {person}"))

    for code, amounts in ROWS.items():
        for day, amount in zip(DAYS, amounts):
            if amount:
                add(day, code, amount, 10)
    for code, (now, before) in PERSONS.items():
        for day, count in ((DAYS[2], now), (DAYS[3], before)):
            for i in range(count):
                add(day, code, 0, 0, f"{code}-{i}")
    return out


@contextmanager
def _warehouse():
    """A database and a read-only login with random names; the name has the form that may be dropped."""
    dbname, role = f"phase_b_test_{uuid.uuid4().hex[:8]}", f"fixture_reader_home_{uuid.uuid4().hex[:8]}"
    try:
        dsn = migrate.create_database(config.ADMIN_DSN, dbname)
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(gen_alpha.DDL)
            conn.execute("ALTER TABLE wh_a.events_a ADD COLUMN person_ref text, ADD COLUMN person_name text")
            with conn.cursor() as cur:
                cur.executemany("INSERT INTO wh_a.segments_a VALUES (%s,%s,%s)",
                                [(1, "segment_1", "tier_1"), (2, "segment_2", "tier_2")])
                cur.executemany("INSERT INTO wh_a.sites_a VALUES (%s,%s,%s)",
                                [(1, "site_1", "area_1"), (2, "site_2", "area_2")])
                cur.executemany("INSERT INTO wh_a.events_a VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", _events())
                cur.execute("INSERT INTO wh_a.event_items_a VALUES (1, 1, 1)")
            for column, code in NULLED.items():                    # the same rows; one code has no value here
                conn.execute(f"ALTER TABLE wh_a.events_a ADD COLUMN {column} text "
                             f"GENERATED ALWAYS AS (NULLIF(region_code, '{code}')) STORED")
        yield reader.create_reader(dsn, role, "wh_a")
    finally:
        try:
            migrate.drop_database(config.ADMIN_DSN, dbname)
        finally:
            reader.drop_reader(config.ADMIN_DSN, role)


# ================================================================ model variants
def paged(doc):
    """Hand-written names, page settings (PAGE-1 to PAGE-6), three default KPIs and the roles of this file."""
    labels(doc)
    view = h.views(doc)[0]
    view["ext"]["page"] = dict(PAGE)
    view["ext"]["label"] = AREA_LABEL
    view["ext"]["default_kpis"] = [A, B, RATIO]
    h.tenant(doc)["display_name"] = CLIENT
    h.field(doc, "sites_a", "area")["display_name"] = ZONE_LABEL
    for role, codes in ROLES.items():
        h.tenant(doc)["roles"].append({"name": role, "access_scope": "grants"})
        h.tenant(doc)["row_grants"].append({"role": role, "dataset": {"parts": ["wh_a", "events_a"]},
                                            "column": "region_code", "op": "in", "value_source": "literal",
                                            "values": codes})
    for role, columns in BLOCKS.items():
        h.tenant(doc)["roles"].append({"name": role, "access_scope": "all_rows", "column_blocks": columns})


def without_page(*names):
    """The page settings without these parts; no names: no page settings at all."""
    def mutate(doc):
        paged(doc)
        ext = h.views(doc)[0]["ext"]
        if not names:
            del ext["page"]
        for name in names:
            del ext["page"][name]
    return mutate


def direction(wanted):
    """measure_a with this desired_direction and no higher_is_better; None: no direction at all."""
    def mutate(doc):
        paged(doc)
        ext = h.ext_data(h.metric(doc, "events_a", "measure_a"))
        ext.pop("higher_is_better", None)
        if wanted is not None:
            ext["desired_direction"] = wanted
    return mutate


def ratio_main(doc):
    paged(doc)
    h.views(doc)[0]["ext"]["page"]["main_measure"] = RATIO
    h.views(doc)[0]["ext"]["default_kpis"] = [RATIO, A, B]


def five_kpis(doc):
    paged(doc)
    h.dataset(doc, "events_a")["metrics"].append(
        {"name": "amount_max", "expression": {"sql": "MAX(amount_a)"}, "datatype": "Decimal",
         "display_name": "Largest amount",
         "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": "non_additive"}}]})
    h.views(doc)[0]["measures"].append(TOP)
    h.views(doc)[0]["ext"]["default_kpis"] = [A, B, RATIO, TOP, ITEMS_C]


def people(protected: bool):
    """The main measure counts people. `protected`: a personal column and a smallest group of 5; else the control."""
    def mutate(doc):
        paged(doc)
        fields = h.dataset(doc, "events_a")["fields"]
        fields.append({"name": "person_ref", "expression": {"sql": "person_ref"}, "datatype": "String"})
        name = {"name": "person_name", "expression": {"sql": "person_name"}, "datatype": "String"}
        if protected:
            name["dimension"] = {}
            name["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {
                "dimension": {"pii": "mask", "person_key": "person_ref"}}}]
            h.tenant(doc)["min_group_size"] = 5
        fields.append(name)
        h.dataset(doc, "events_a")["metrics"].append(
            {"name": "people", "expression": {"sql": "COUNT(DISTINCT person_ref)"}, "datatype": "Integer",
             "display_name": "People",
             "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": "non_additive"}}]})
        h.views(doc)[0]["measures"].append(PEOPLE)
        h.views(doc)[0]["ext"]["page"]["main_measure"] = PEOPLE
        h.views(doc)[0]["ext"]["default_kpis"] = [PEOPLE]
    return mutate


def ranked_by(column):
    """The ranking dimension is a column that is NULL for one code (NULLED)."""
    def mutate(doc):
        paged(doc)
        h.dataset(doc, "events_a")["fields"].append(
            {"name": column, "expression": {"sql": column}, "datatype": "String", "display_name": "Market",
             "dimension": {}, "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"dimension": {}}}]})
        h.views(doc)[0]["dimensions"].append(f"events_a.{column}")
        h.views(doc)[0]["ext"]["page"]["ranking_dimension"] = f"events_a.{column}"
    return mutate


def ranked_by_masked(masked: bool):
    """The ranking dimension is a copy of region_code. `masked`: it is a personal column with the mask; else the control."""
    def mutate(doc):
        paged(doc)
        data = {"dimension": {"pii": "mask", "person_key": "region_code"}} if masked else {"dimension": {}}
        h.dataset(doc, "events_a")["fields"].append(
            {"name": "market_copy", "expression": {"sql": "region_code"}, "datatype": "String",
             "display_name": "Market", "dimension": {},
             "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": data}]})
        h.views(doc)[0]["dimensions"].append("events_a.market_copy")
        h.views(doc)[0]["ext"]["page"]["ranking_dimension"] = "events_a.market_copy"
    return mutate


def second_area(default: str | None = None):
    """A second area, and a role for each area only."""
    def mutate(doc):
        paged(doc)
        first = h.views(doc)[0]
        h.views(doc).append({"name": "view_s", "datasets": ["events_a"], "measures": [A], "dimensions": [REGION],
                             "time_dimensions": list(first["time_dimensions"]),
                             "ext": {"default_time_dim": "events_a.date_a", "label": "Area Two",
                                     "page": {"main_measure": A}}})
        if default:
            h.tenant(doc)["default_view"] = default
        for view in ("view_a", "view_s"):
            h.tenant(doc)["roles"].append({"name": f"role_only_{view}", "access_scope": "all_rows",
                                           "allowed_views": [view]})
    return mutate


def nordwind(doc):
    """HOM-10: a second made-up company with other names, currency and number format."""
    paged(doc)
    tenant = h.tenant(doc)
    tenant["display_name"] = "Nordwind"
    tenant["locale"] = {"babel_locale": "de_DE", "decimal_places": 1, "currency_placement": "suffix"}
    for name, label in (("measure_a", "Umsatz"), ("measure_b", "Stueckzahl")):
        h.metric(doc, "events_a", name)["display_name"] = label
    h.ext_data(h.metric(doc, "events_a", "measure_a"))["unit"] = "EUR"
    h.field(doc, "events_a", "region_code")["display_name"] = "Standort"
    h.field(doc, "segments_a", "tier")["display_name"] = "Stufe"
    h.field(doc, "sites_a", "area")["display_name"] = "Zone"
    h.views(doc)[0]["ext"]["label"] = "Vertrieb"


@pytest.fixture(scope="module")
def cube(pb_db):
    with _warehouse() as dsn, cube_world(dsn, pb_db) as made:
        yield made


def publish(cube, mutate):
    """A client of its own (so a result cache of its own)."""
    world = ui.make_world(cube.dsn, cube.pb_db, mutate)
    cube.eng.register(world.tenant, world.version, world.manifest)
    return world


# ================================================================ harness
class Site:
    """The routes for one published model, with no AI, at any "today"."""

    def __init__(self, world, cube, keys):
        self.world, self.cube, self.keys = world, cube, keys
        connect_ = lambda: connect.connect_app(cube.pb_db)      # noqa: E731
        deps = ui.make_deps(world, cube.pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[world.ir()])),
                            engine=cube.eng, conversations=MemoryStore(), access=MemoryAccess())
        steps = real_steps(engine=cube.eng, llm=deps.llm, store_connect=connect_)
        self.no_ai = NoAI()
        self.deps = replace(deps, llm=self.no_ai, narrate=self.no_ai, shape=steps["shape"],
                            card_visuals=steps["card_visuals"], freshness_for=steps["freshness_for"],
                            live_for=live_for(cube.eng),
                            distinct_for=lambda ctx, gctx: distinct.distinct_for(cube.eng._gateway, ctx.manifest)(
                                ctx, gctx))

    def client(self, today=ui.NOW, **change):
        return ui.served(self.cube.pb_db, self.keys.pub, replace(self.deps, now=lambda: today, **change))

    def auth(self, role=None):
        return {"Authorization": f"Bearer {ui.token(self.world, self.keys, role)}"}

    def get_home(self, *, role=None, today=ui.NOW, change=None, **params):
        return self.client(today, **(change or {})).get("/home", params=params, headers=self.auth(role))

    def home(self, **kw) -> dict:
        res = self.get_home(**kw)
        assert res.status_code == 200, (res.status_code, res.json())
        assert self.no_ai.calls == 0
        return res.json()

    def sections(self, **kw) -> dict:
        return self.home(**kw)["sections"]

    def post(self, path, body, *, role=None):
        return self.client().post(path, json=body, headers=self.auth(role))

    def run(self, view_id, days=None, *, role=None, value=None) -> BlockResult:
        body = {} if days is None else {"period_days": days}
        if value is not None:
            body["filters"] = [{"dimension": REGION, "value": value}]
        res = self.post(f"/views/{view_id}/run", body, role=role)
        assert res.status_code == 200, (view_id, res.status_code, res.json())
        assert self.no_ai.calls == 0
        return BlockResult.model_validate(res.json())

    def focus(self, days=None, *, role=None) -> dict:
        """kind -> item of the focus block."""
        block = self.run(FOCUS, days, role=role)
        assert block.status == "ok", block
        found = {item.kind: item for item in block.items}
        assert len(found) == len(block.items) <= 2, block.items
        return found

    def statements(self, *like: str) -> int:
        """Audited statements of this client; with `like`, only those whose SQL has one of these texts."""
        where = " AND (" + " OR ".join(["sql LIKE %s"] * len(like)) + ")" if like else ""
        with admin_conn_to(self.cube.pb_db) as conn:
            return conn.execute(f"SELECT count(*) FROM phase_b.gateway_audit WHERE tenant_id = %s{where}",
                                (self.world.tenant, *like)).fetchone()[0]


@pytest.fixture(scope="module")
def site(cube, keys):
    """One published client per model variant: site(mutate, "name")."""
    made: dict[str, Site] = {}

    def of(mutate=paged, name="paged") -> Site:
        if name not in made:
            made[name] = Site(publish(cube, mutate), cube, keys)
        return made[name]

    return of


# ================================================================ hand-written SQL
def total(dsn, window, expr="SUM(e.amount_a)", where="TRUE") -> float:
    return float(ref(dsn, f"SELECT {expr} FROM wh_a.events_a e LEFT JOIN wh_a.segments_a s USING (seg_id) "
                          f"WHERE e.date_a >= %s AND e.date_a < %s AND {where}", window)[0][0])


def moves(dsn, days, expr="SUM(e.amount_a)") -> dict[str, tuple[float, float]]:
    """code -> (now, before), only for a code that has a value in BOTH periods."""
    now, before = WINDOWS[days]
    sql = (f"SELECT e.region_code, {expr} FROM wh_a.events_a e WHERE e.date_a >= %s AND e.date_a < %s GROUP BY 1")
    first, second = dict(ref(dsn, sql, now)), dict(ref(dsn, sql, before))
    return {k: (float(first[k]), float(second[k])) for k in first.keys() & second.keys()
            if first[k] is not None and second[k] is not None}


def words(item) -> str:
    return f"{item.title} | {item.text} | {item.question}"


def codes(item) -> set[str]:
    return set(re.findall(r"code_\d+", words(item)))


# a whole number with its unit or percent sign; a market code or a count of days is none
NUMBER = re.compile(r"(?<![\w.,])\d(?:[\d.,]*\d)?(?: ?unit_a| ?EUR|%)")


def check_item(item, code, tone, *, measure=MEASURE, one_of=()):
    """One item names its own market and the KPI and says what changed, never why. `one_of`: the change, the change in
    percent, now and before, as the client writes them. Each number with a unit or % in the sentence is one of these,
    and the sentence has the change, the percent, or both now and before."""
    assert codes(item) == {code}, words(item)
    assert item.tone == tone, (item.tone, words(item))
    assert item.title and item.text and item.question
    assert measure.lower() in f"{item.title} {item.text}".lower(), words(item)
    assert measure.lower() in item.question.lower() and code in item.question, item.question
    if one_of:
        said = set(NUMBER.findall(item.text))
        change, percent, now, before = one_of
        assert said <= set(one_of), (one_of, item.text)
        assert change in said or percent in said or {now, before} <= said, (one_of, item.text)
    for word in WHY_WORDS:
        assert word not in f"{item.title} {item.text} ".lower(), (word, words(item))


# the hand numbers of an item, written as the client writes them: change, change in percent, now, before
FALL_30 = ("400 unit_a", "88.89%", "50 unit_a", "450 unit_a")       # code_6: 450 -> 50
RISE_30 = ("260 unit_a", "650%", "300 unit_a", "40 unit_a")         # code_7: 40 -> 300


# ================================================================ seam (these pass before the feature)
def test_the_data_is_as_the_hand_calculation_says(cube, site):
    """Control of every focus test: the SQL sums equal the table of the module docstring, and the biggest fall and
    rise of 30 days are outside the five biggest values."""
    by_hand = {7: ("code_7", "code_6"), 30: ("code_6", "code_7"), 90: ("code_7", "code_3")}     # (fall, rise)
    for days, (fall, rise) in by_hand.items():
        change = {k: now - before for k, (now, before) in moves(cube.dsn, days).items() if k not in PERSONS}
        assert (min(change, key=change.get), max(change, key=change.get)) == (fall, rise), days
    assert {k: v for k, v in moves(cube.dsn, 30).items() if k in ("code_6", "code_7")} \
        == {"code_6": (50, 450), "code_7": (300, 40)}
    assert "code_8" not in moves(cube.dsn, 30) and "code_9" not in moves(cube.dsn, 30)
    values = {k: now for k, (now, _) in moves(cube.dsn, 30).items()}
    assert not {"code_6", "code_7"} & set(sorted(values, key=values.get, reverse=True)[:5])
    assert total(cube.dsn, WINDOWS[30][0]) == 4990 and total(cube.dsn, WINDOWS[30][1]) == 5205
    ratio = "SUM(e.amount_a) / NULLIF(SUM(e.qty_a), 0)"
    change = {k: now - before for k, (now, before) in moves(cube.dsn, 30, ratio).items() if k not in PERSONS}
    assert (min(change, key=change.get), max(change, key=change.get)) == ("code_1", "code_7")


def test_the_harness_runs_a_standard_view(site):
    """Control of the harness: the ranking of step 15 runs on this warehouse with no AI."""
    block = site().run("std:view_a:ranking", 30)
    assert block.status == "ok" and pairs(block.chart)["code_1"] == 1000 and pairs(block.chart)["code_6"] == 50


# ================================================================ In focus (HOM-5)
def test_focus_finds_the_biggest_change_outside_the_five_biggest_values(site):
    """HOM-5: ranked by the change over all markets, not by the value; fall worse, rise better (higher_is_better).
    A new market (code_8, +500) and a gone one (code_9, -600) are bigger numbers but are not changes."""
    found = site().focus(30)
    assert set(found) == {"fall", "rise"}
    check_item(found["fall"], "code_6", "worse", one_of=FALL_30)
    check_item(found["rise"], "code_7", "better", one_of=RISE_30)


@pytest.mark.parametrize("days, fall, rise, fall_texts, rise_texts", [
    (7, "code_7", "code_6", ("40 unit_a", "88.89%", "5 unit_a", "45 unit_a"),
     ("25 unit_a", "500%", "30 unit_a", "5 unit_a")),
    (90, "code_7", "code_3", ("1,000 unit_a", "74.63%", "340 unit_a", "1,340 unit_a"),
     ("80 unit_a", "5.33%", "1,580 unit_a", "1,500 unit_a"))])
def test_focus_uses_both_periods_of_the_asked_days(site, days, fall, rise, fall_texts, rise_texts):
    """HOM-2, HOM-5: `period_days` moves the current period and the one before it."""
    found = site().focus(days)
    check_item(found["fall"], fall, "worse", one_of=fall_texts)
    check_item(found["rise"], rise, "better", one_of=rise_texts)


def test_focus_without_days_is_the_last_30(site):
    """6.1: a standard view without `period_days` uses 30."""
    found = site().focus()
    assert codes(found["fall"]) == {"code_6"} and codes(found["rise"]) == {"code_7"}


@pytest.mark.parametrize("wanted, name, fall_tone, rise_tone", [
    ("decrease", "down_good", "better", "worse"),
    ("increase", "up_good", "worse", "better"),
    (None, "no_direction", "neutral", "neutral")])
def test_focus_tone_follows_the_desired_direction(site, wanted, name, fall_tone, rise_tone):
    """UI-5, HOM-5: a rise of a "decrease is good" KPI is bad; no direction is neutral. The same markets."""
    found = site(direction(wanted), name).focus(30)
    check_item(found["fall"], "code_6", fall_tone, one_of=FALL_30)
    check_item(found["rise"], "code_7", rise_tone, one_of=RISE_30)


def test_focus_of_a_kpi_that_cannot_be_added(site):
    """HOM-5: a ratio (amount / quantity, 10 for each row). By hand: code_1 990/10 -> 1000/30, -65.67 (biggest fall);
    code_7 40/10 -> 300/30, +6 (the only rise). Not the markets of the amount."""
    found = site(ratio_main, "ratio").focus(30)
    check_item(found["fall"], "code_1", "neutral", measure="Ratio a",
               one_of=("65.67 unit_a", "66.33%", "33.33 unit_a", "99 unit_a"))
    check_item(found["rise"], "code_7", "neutral", measure="Ratio a",
               one_of=("6 unit_a", "150%", "10 unit_a", "4 unit_a"))


@pytest.mark.parametrize("role, expected", [
    ("role_falls", {"fall": "code_6"}),          # code_2 -5, code_6 -400: no rise
    ("role_rises", {"rise": "code_7"}),          # code_3 +20, code_7 +260: no fall
    ("role_flat", {}),                           # no change at all
    ("role_new_gone", {}),                       # only a new and a gone market
])
def test_focus_gives_only_what_changed(site, role, expected):
    """HOM-5. Control: with all rows there are both items.
    Assumption (new and gone): a market with a value in only one of the two periods has no known change (UI-4: an
    unknown value is never 0), so it is never the biggest fall or rise."""
    s = site()
    assert set(s.focus(30)) == {"fall", "rise"}
    block = s.run(FOCUS, 30, role=role)
    assert block.status in (("ok",) if expected else ("ok", "empty")), block
    assert {item.kind: codes(item) for item in block.items} == {k: {v} for k, v in expected.items()}


def test_focus_names_only_the_rows_of_this_user(site):
    """HOM-5, SAV-3: role_a sees code_1 (+10) and code_2 (-5) only; also after a run of a user with all rows, so no
    cached row is shared."""
    s = site()
    assert codes(s.focus(30)["fall"]) == {"code_6"}                      # control: all rows
    found = s.focus(30, role="role_a")
    check_item(found["fall"], "code_2", "worse", one_of=("5 unit_a", "0.55%", "900 unit_a", "905 unit_a"))
    check_item(found["rise"], "code_1", "better", one_of=("10 unit_a", "1.01%", "1,000 unit_a", "990 unit_a"))


def test_focus_of_a_cut_list_gives_no_item(cube, keys, monkeypatch):
    """HOM-5: a row limit of 3 cuts the 15 markets of each side, so the change cannot be ranked over all values (the
    engine refuses the compared, ranked plan too): no item, never the best of the shown rows. Control: the same
    client has both items with the normal limit."""
    s = Site(publish(cube, paged), cube, keys)
    assert set(s.focus(30)) == {"fall", "rise"}
    for module in (cube_engine, crossview):
        monkeypatch.setattr(module, "LIMITS", replace(module.LIMITS, gateway_row_limit=3))
    block = s.run(FOCUS, 30)
    assert block.status in ("ok", "empty", "unavailable") and block.items == [], block


def test_focus_never_names_a_hidden_small_group(site):
    """HOM-5, PRV-14: code_22 (40 -> 2) and code_23 (3 -> 60) have a hidden count and are the biggest changes. They
    are not named, and no changes of theirs (38, 57) or hidden counts can be read.
    One hidden count in the list, now or before: no item at all, neither fall nor rise."""
    open_ = site(people(False), "people_open").focus(30)                 # control: no protected column
    assert codes(open_["fall"]) == {"code_22"} and codes(open_["rise"]) == {"code_23"}
    block = site(people(True), "people_hidden").run(FOCUS, 30)
    assert block.status in ("ok", "empty"), block
    assert block.items == [], block.items
    said = " ".join(words(item) for item in block.items)
    said = re.sub(r"code_\d+", "", said)
    for number in ("38", "57", "95%", "1,900%", "2", "3"):
        assert not re.search(rf"(?<![\d.,]){re.escape(number)}(?![\d.,%])", said), (number, said)
    for word in ("code_22", "code_23"):
        assert word not in block.model_dump_json(), word


def test_focus_of_a_hidden_dimension_gives_no_name(site):
    """SAV-4: a user who may not see the ranking dimension gets no item and no name of it."""
    s = site()
    assert s.focus(30)                                                   # control
    res = s.post(f"/views/{FOCUS}/run", {}, role="role_no_market")
    assert res.status_code == 200 and res.json()["status"] == "no_access", refused(res)
    assert res.json()["items"] == []
    for word in (MARKET, REGION, "code_"):
        assert word.lower() not in res.text.lower(), word


def test_focus_is_a_standard_view_without_storage(site):
    """SAV-11: POST /views gives `std:<area>:focus`; for a user who may not see its dimension it does not exist."""
    s = site()
    res = s.post("/views", {"standard": "focus", "area": "view_a"})
    assert res.status_code == 201, refused(res)
    assert ViewCreated.model_validate(res.json()).view_id == FOCUS
    assert refused(s.post("/views", {"standard": "focus", "area": "view_a"}, role="role_no_market")) == NOT_FOUND


@pytest.mark.parametrize("missing", ["ranking_dimension", "main_measure"])
def test_focus_without_its_setting_does_not_exist(site, missing):
    """HOM-8, SAV-11. Control: with the settings the same route answers."""
    assert site().run(FOCUS).status == "ok"
    s = site(without_page(missing), f"no_{missing}")
    assert refused(s.post(f"/views/{FOCUS}/run", {})) == NOT_FOUND


@pytest.mark.parametrize("column, expected", [
    ("no_code_2", {"fall": "code_6", "rise": "code_7"}),     # control: the empty value is not the biggest change
    ("no_code_6", {"rise": "code_7"}),                       # the empty value fell most: no fall, not the next one
    ("no_code_7", {"fall": "code_6"}),                       # the empty value rose most: no rise
])
def test_focus_never_names_an_empty_value(site, column, expected):
    """HOM-5: nobody can ask about an empty value of the ranking dimension, and the next one is not "the biggest"."""
    found = site(ranked_by(column), column).focus(30)
    assert {kind: codes(item) for kind, item in found.items()} == {k: {v} for k, v in expected.items()}


def test_a_masked_column_cannot_be_the_ranking_of_a_page(site):
    """PAGE-2 to PAGE-5, PRV-4 (spec EF 2.4): a page dimension with personal data is refused at load, so no masked
    value reaches "In focus" from a published model. Control: the same column without the mask loads and gives items."""
    open_ = site(ranked_by_masked(False), "market_open").focus(30)
    assert {kind: codes(item) for kind, item in open_.items()} == {"fall": {"code_6"}, "rise": {"code_7"}}
    with pytest.raises(LoaderRefusal) as refused_load:
        site(ranked_by_masked(True), "market_masked")
    assert refused_load.value.code == "personal_data_not_allowed_here"


@pytest.mark.parametrize("masked, expected", [
    (set(), {"fall": "code_6", "rise": "code_7"}),           # control: no value is masked
    ({"code_6"}, {"rise": "code_7"}),                        # the masked value fell most: no fall, not the next one
    ({"code_7"}, {"fall": "code_6"}),                        # the masked value rose most: no rise
])
def test_focus_never_names_a_masked_value(monkeypatch, masked, expected):
    """HOM-5 (lead, builder2-08): a masked value is treated like the empty value, also behind the load check.
    Rows by hand (30 days, now / before): code_2 879/905 (-26), code_6 15/450 (-435), code_7 250/40 (+210)."""
    m, dim = "events_a.amount_a", "events_a.market"
    rows = [{dim: Masked(code) if code in masked else code, m: Decimal(now), f"{m}__baseline": Decimal(before)}
            for code, now, before in (("code_2", 879, 905), ("code_6", 15, 450), ("code_7", 250, 40))]
    ir = IRv1(view="view_a", measures=[m], dimensions=[dim], compare=Compare(kind="previous_period"))
    sr = SimpleNamespace(run=SimpleNamespace(ir=ir, rows_meta=SimpleNamespace(truncated=False)), rows=rows,
                         columns=[], unit=None)
    make = SimpleNamespace(info=None, text=lambda v, *_: str(v), tone=lambda *_: "neutral")
    monkeypatch.setattr(standard_views.naming, "display_name", lambda _info, member: member)
    found = standard_views._focus(make, SimpleNamespace(shaped={"q": sr}), standard_views.Setting([m], dim), 30)
    got = {item.kind: item.title.removeprefix(f"Biggest {item.kind}: ") for item in found["items"]}
    assert got == expected, found


@pytest.mark.parametrize("days, role, said", [
    (30, None, True),            # code_8 is new, code_9 is gone
    (7, None, False),            # control: neither has a row in these two periods
    (30, "role_a", False),       # control: this user sees neither
])
def test_focus_says_that_new_and_gone_values_are_not_compared(site, days, role, said):
    """UI-4: with a new or gone value, "biggest" is true only of the values with data in both periods."""
    found = site().focus(days, role=role)
    assert set(found) == {"fall", "rise"}
    for item in found.values():
        assert (BOTH_PERIODS in item.text.lower()) is said, item.text
        assert not {"code_8", "code_9"} & codes(item), words(item)


# ================================================================ GET /home
def test_home_has_the_reply_of_the_spec(site):
    """6.3, HOM-1, HOM-2, PAGE-1 to PAGE-5: head and sections; the reply is `contracts.ui_home.HomeReply` and it
    refuses unknown keys. Assumption: that is the name of the reply class."""
    body = site().home()
    from pydantic import ValidationError

    from phase_b.contracts.ui_home import HomeReply

    HomeReply.model_validate(body)
    with pytest.raises(ValidationError):
        HomeReply.model_validate({**body, "plan": {}})
    assert body["client_name"] == CLIENT and body["area_label"] == AREA_LABEL
    assert body["periods"] == [7, 30, 90]
    assert re.search(r"Mar(ch)? 15, 2025", body["date_text"]), body["date_text"]
    s = body["sections"]
    assert s["main"]["view_id"] and s["main"]["split_label"] == GRADE
    assert s["focus"]["view_id"] == FOCUS
    r = s["ranking"]
    assert r["view_id"] and r["detail_view_id"] and r["label"] == MARKET
    assert (r["filter_dimension"], r["filter_label"]) == (ZONE, ZONE_LABEL)
    ids = [k["view_id"] for k in s["kpis"]]
    assert len(ids) == 2 and len({*ids, s["main"]["view_id"]}) == 3, s


def test_home_has_no_client_name_when_the_model_has_none(site):
    """PAGE-1: the field is absent."""
    def nameless(doc):
        paged(doc)
        del h.tenant(doc)["display_name"]

    assert site().home()["client_name"] == CLIENT                        # control
    assert site(nameless, "nameless").home().get("client_name") is None


def test_home_date_is_in_the_time_zone_of_the_client(site):
    """HOM-1: 2025-03-15 20:00 UTC is already the 16th in Tokyo. Control: a client in UTC has the 15th."""
    def tokyo(doc):
        paged(doc)
        h.tenant(doc)["calendar"]["timezone"] = "Asia/Tokyo"

    evening = datetime(2025, 3, 15, 20, 0, tzinfo=timezone.utc)
    utc = site().home(today=evening)["date_text"]
    there = site(tokyo, "tokyo").home(today=evening)["date_text"]
    assert re.search(r"Mar(ch)? 15, 2025", utc), utc
    assert re.search(r"Mar(ch)? 16, 2025", there), there


def test_home_asks_no_warehouse_and_no_ai(cube, keys):
    """6.3: GET /home sends no statement and calls no AI, also with an engine that only fails. Control: the focus
    block of the same page does send statements."""
    s = Site(publish(cube, paged), cube, keys)

    class Broken:
        dialect, _models, register = cube.eng.dialect, cube.eng._models, cube.eng.register

        async def run(self, *a, **kw):
            raise AssertionError("GET /home must not ask the warehouse")

    before = s.statements()
    body = s.home(change={"engine": Broken()})
    assert body["sections"]["focus"] and s.statements() == before and s.no_ai.calls == 0
    s.focus(30)
    assert s.statements() > before


def test_home_without_an_area_takes_the_default_area_of_me(site):
    """6.3, 5.1.2. Assumption: the default area is the tenant's `default_view` when the user may use it, else the
    first area that the user may use."""
    s = site(second_area("view_s"), "default_second")
    assert s.home()["area_label"] == "Area Two"
    assert s.home(role="role_only_view_a")["area_label"] == AREA_LABEL
    assert s.home(area="view_a")["area_label"] == AREA_LABEL
    other = s.sections(area="view_s")                       # view_s: only a main measure
    assert other["main"] and not other.get("focus") and not other.get("ranking") and other["kpis"] == []


def test_home_refuses_a_forbidden_area_as_an_unknown_one(site):
    """UI-9, 6.3: the same 404. Controls: the area exists for a user who may use it, and the refused user has a page."""
    s = site(second_area(), "two_areas")
    assert s.home(area="view_a")["area_label"] == AREA_LABEL
    assert s.home(role="role_only_view_s")["area_label"] == "Area Two"
    for area in ("view_a", "no_such_area"):
        assert refused(s.get_home(role="role_only_view_s", area=area)) == NOT_FOUND, area


def test_home_needs_a_token_and_a_grant(site):
    """6.3: 401 and 403. Control: the same page with a token is there."""
    s = site()
    assert s.home()
    assert refused(s.client().get("/home")) == (401, {"detail": "unauthorized"})
    assert refused(s.get_home(role="role_nobody")) == (403, {"detail": "no_access"})


def test_home_without_page_settings_is_empty(site):
    """HOM-8, 6.3: 200 with empty sections, also with default KPIs in the model. Control: with settings there are
    sections."""
    assert site().sections()["main"]
    body = site(without_page(), "no_page").home()
    assert body["area_label"] == AREA_LABEL and body["periods"] == [7, 30, 90]
    s = body["sections"]
    assert not s.get("main") and not s.get("focus") and not s.get("ranking") and not s.get("kpis"), s


@pytest.mark.parametrize("missing, there, absent", [
    ("main_measure", (), ("main", "focus", "ranking")),
    ("ranking_dimension", ("main",), ("focus", "ranking")),
    ("split_dimension", ("main", "focus", "ranking"), ()),
    ("filter_dimension", ("main", "focus", "ranking"), ())])
def test_home_sections_follow_the_settings(site, missing, there, absent):
    """HOM-8, PAGE-2 to PAGE-5: a part without its setting is not there. Control: the full settings give all."""
    full = site().sections()
    assert full["main"] and full["focus"] and full["ranking"]["filter_dimension"] == ZONE
    s = site(without_page(missing), f"no_{missing}").sections()
    for name in there:
        assert s.get(name), (name, s)
    for name in absent:
        assert not s.get(name), (name, s)
    if missing == "split_dimension":
        assert not s["main"].get("split_label")
    if missing == "filter_dimension":
        assert not s["ranking"].get("filter_dimension") and not s["ranking"].get("filter_label")


@pytest.mark.parametrize("role, absent, hidden", [
    ("role_no_market", ("focus", "ranking"), (MARKET, REGION)),
    ("role_no_amount", ("main", "focus", "ranking"), (MEASURE,)),
    ("role_no_tier", (), (GRADE, TIER)),
    ("role_no_zone", (), (ZONE_LABEL, ZONE))])
def test_home_of_a_hidden_member_gives_no_section_and_no_name(site, role, absent, hidden):
    """6.3, HOM-8: a member that this user may not see gives no section of it and no name. Control: the reply of a
    user with all rights has the name."""
    s = site()
    full = s.get_home()
    assert full.status_code == 200, full.status_code
    res = s.get_home(role=role)
    assert res.status_code == 200, refused(res)
    found = res.json()["sections"]
    for name in absent:
        assert not found.get(name), (name, found)
    for word in hidden:
        assert word.lower() not in res.text.lower(), word
    if role == "role_no_tier":
        assert found["focus"] and found["ranking"]
    if role == "role_no_zone":
        assert found["ranking"] and not found["ranking"].get("filter_dimension")
    if role == "role_no_amount":                                          # the reply holds no measure name
        assert full.json()["sections"]["main"]
    else:
        assert hidden[0] in full.text


def test_the_blocks_of_a_limited_user_give_no_hidden_name(cube, site):
    """SAV-4, UI-9, HOM-5: not only GET /home. Controls: the same blocks of a user with all rights.
    Assumption: a hidden split dimension leaves the main number on the page."""
    s = site()
    full = s.sections()
    assert "tier_1" in s.run(full["main"]["view_id"], 30).model_dump_json()

    main = s.sections(role="role_no_tier")["main"]
    block = s.run(main["view_id"], 30, role="role_no_tier")
    assert block.status == "ok" and numbers(block.kpi)[0] == close(total(cube.dsn, WINDOWS[30][0]))
    for word in (GRADE, TIER, "tier_"):
        assert word.lower() not in block.model_dump_json().lower(), word

    found = s.focus(30, role="role_no_tier")
    assert set(found) == {"fall", "rise"}
    for item in found.values():
        for word in (GRADE, TIER, "tier"):
            assert word.lower() not in item.question.lower(), item.question

    quantity = full["kpis"][0]["view_id"]                               # the first other default KPI
    assert s.run(quantity, 30).status == "ok"
    res = s.post(f"/views/{quantity}/run", {}, role="role_no_qty")
    assert refused(res) == NOT_FOUND or (res.status_code, res.json()["status"]) == (200, "no_access"), refused(res)
    for word in (MEASURE_2, B):
        assert word.lower() not in res.text.lower(), word


# ================================================================ the blocks of the page
@pytest.mark.parametrize("days", [7, 30, 90])
def test_the_main_block_has_kpi_change_and_split_chart(cube, site, days):
    """HOM-2, HOM-3, 6.3 `main`: kpi, change and the chart by tier; the total of each tier is server text."""
    s = site()
    block = s.run(s.sections()["main"]["view_id"], days)
    now, before = total(cube.dsn, WINDOWS[days][0]), total(cube.dsn, WINDOWS[days][1])
    assert block.status == "ok" and numbers(block.kpi)[0] == close(now)
    assert block.change.value == pytest.approx((now - before) / before)
    assert block.change.tone == ("better" if now > before else "worse")
    parts = {t: total(cube.dsn, WINDOWS[days][0], where=f"s.tier = '{t}'") for t in ("tier_1", "tier_2")}
    said = block.chart.data.series_total_text or {}
    assert sorted(said.values()) == sorted(f"{int(v):,} unit_a" for v in parts.values()), said
    assert sum(numbers(block.chart)) == close(now)


def test_a_main_kpi_that_cannot_be_added_is_one_line(cube, site):
    """HOM-3: never split. Control: the additive main of the other client is split."""
    split = site()
    assert split.sections()["main"]["split_label"] == GRADE
    s = site(ratio_main, "ratio")
    main = s.sections()["main"]
    assert not main.get("split_label")
    block = s.run(main["view_id"], 30)
    ratio = "SUM(e.amount_a) / NULLIF(SUM(e.qty_a), 0)"
    assert numbers(block.kpi)[0] == close(total(cube.dsn, WINDOWS[30][0], ratio))
    assert block.chart.kind == "line" and block.chart.dimension is None
    assert "tier_" not in block.model_dump_json()


def test_at_most_three_other_kpis_with_small_charts(cube, site):
    """HOM-4, PAGE-6: the first three of `default_kpis` without the main one, each with kpi, change and trend."""
    s = site(five_kpis, "five_kpis")
    found = s.sections()["kpis"]
    assert len(found) == 3 and len({k["view_id"] for k in found}) == 3, found
    now = WINDOWS[30][0]
    expected = [(MEASURE_2, total(cube.dsn, now, "SUM(e.qty_a)")),
                ("Ratio a", total(cube.dsn, now, "SUM(e.amount_a) / NULLIF(SUM(e.qty_a), 0)")),
                ("Largest amount", total(cube.dsn, now, "MAX(e.amount_a)"))]
    for entry, (label, value) in zip(found, expected):
        block = s.run(entry["view_id"], 30)
        assert block.status == "ok" and label in block.title, (label, block.title)
        assert numbers(block.kpi)[0] == close(value) and block.change is not None and block.trend is not None


def test_a_hidden_kpi_has_no_card(site):
    """HOM-4, SAV-4: a role without the quantity sees neither Alpha Quantity nor the ratio."""
    s = site()
    assert len(s.sections()["kpis"]) == 2                                 # control
    res = s.get_home(role="role_no_qty")
    assert res.status_code == 200 and res.json()["sections"]["kpis"] == [], refused(res)
    assert MEASURE_2.lower() not in res.text.lower()


def test_a_kpi_card_exists_only_for_a_visible_default_kpi(site):
    """6.3, SAV-4: `std:<area>:metric:<measure id>` only for a measure of `default_kpis` that this user may see in
    the area; every other one is the same 404. Control: a default KPI of the same user runs."""
    s = site()
    card = f"std:view_a:metric:{B}"
    assert [k["view_id"] for k in s.sections()["kpis"]] == [card, f"std:view_a:metric:{RATIO}"]
    assert s.run(card, 30).status == "ok"
    for measure in (ITEMS_C, "events_a.no_such_measure"):              # not a default KPI
        assert refused(s.post(f"/views/std:view_a:metric:{measure}/run", {})) == NOT_FOUND, measure
    assert refused(s.post(f"/views/{card}/run", {}, role="role_no_qty")) == NOT_FOUND           # hidden
    assert s.sections()["main"]["view_id"] == "std:view_a:main"
    assert refused(s.post("/views", {"standard": "main", "area": "view_a"})) == NOT_FOUND


def test_the_ranking_section(cube, site):
    """HOM-6: the list of all markets, and for a chosen one: value, change, trend, share and the other KPIs."""
    s = site()
    ranking = s.sections()["ranking"]
    listed = pairs(s.run(ranking["view_id"], 30).chart)
    assert {k: v for k, v in listed.items() if k in ROWS} \
        == {k: total(cube.dsn, WINDOWS[30][0], where=f"e.region_code = '{k}'") for k in ROWS if k != "code_9"}
    block = s.run(ranking["detail_view_id"], 30, value="code_6")
    assert numbers(block.kpi)[0] == close(50) and sum(numbers(block.trend)) == close(50)
    assert block.change.value == pytest.approx(-400 / 450) and block.change.tone == "worse"
    assert block.share.value == pytest.approx(50 / 4990)
    assert [x.label for x in block.others] == [MEASURE_2, "Ratio a"]


def test_no_share_for_a_kpi_that_cannot_be_added(site):
    """HOM-6. Control: the additive KPI has a share."""
    add, ratio = site(), site(ratio_main, "ratio")
    assert add.run(add.sections()["ranking"]["detail_view_id"], 30, value="code_6").share is not None
    block = ratio.run(ratio.sections()["ranking"]["detail_view_id"], 30, value="code_6")
    assert block.status == "ok" and block.kpi is not None and block.share is None


def test_opening_the_page_twice_sends_no_second_query(cube, keys):
    """HOM-9, SAV-7: the page and all its blocks, twice, same data and rights: the second time no data statement and
    no value check reaches the warehouse. Control: the first time does."""
    s = Site(publish(cube, paged), cube, keys)

    def open_page():
        found = s.sections()
        ids = [found["main"]["view_id"], found["focus"]["view_id"], found["ranking"]["view_id"],
               *(k["view_id"] for k in found["kpis"])]
        for view_id in ids:
            assert s.run(view_id, 30).status == "ok", view_id
        assert s.run(found["ranking"]["detail_view_id"], 30, value="code_6").status == "ok"

    def sent():
        return s.statements("%amount_a%", "%qty_a%", "%DISTINCT%region_code%")

    before = sent()
    open_page()
    first = sent()
    open_page()
    assert first > before and sent() == first, (before, first, sent())


def test_a_second_company_shows_a_correct_page(site):
    """HOM-10: other names, currency and number format on the page, in the blocks and in the sentences."""
    s = site(nordwind, "nordwind")
    body = s.home()
    assert (body["client_name"], body["area_label"]) == ("Nordwind", "Vertrieb")
    assert re.search(r"15\.\s?(03\.|März)\s?2025", body["date_text"]), body["date_text"]
    found = body["sections"]
    assert (found["main"]["split_label"], found["ranking"]["label"], found["ranking"]["filter_label"]) \
        == ("Stufe", "Standort", "Zone")
    main = s.run(found["main"]["view_id"], 30)
    assert sorted((main.chart.data.series_total_text or {}).values()) == ["2.250 EUR", "2.740 EUR"]
    items = s.focus(30)
    check_item(items["fall"], "code_6", "worse", measure="Umsatz",
               one_of=("400 EUR", "88,9%", "50 EUR", "450 EUR"))
    check_item(items["rise"], "code_7", "better", measure="Umsatz",
               one_of=("260 EUR", "650%", "300 EUR", "40 EUR"))
    for item in items.values():
        assert "unit_a" not in words(item) and "Alpha" not in words(item) and not re.search(r"\d\.\d(?!\d)", item.text)
