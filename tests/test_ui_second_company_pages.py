"""Task T3, part 2 (spec block EF, section 10): every page for the second made-up company "bank" (de_DE, EUR as suffix,
Europe/Berlin): Ask, chats, a board, the watchlist and Home. Real turn (B6, B7, Cube engine, gateway, shape, visuals),
recorded planner, no AI. Expected numbers are hand-written SQL on the bank warehouse or EXPECTED of
tests/test_ui_second_company.py, never the engine's output.

The clock is 2025-04-30 22:30 UTC, which is 2025-05-01 00:30 in Berlin. So "today" is 1 May only in the client's zone:
    last 30 complete days 2025-04-01..04-30, the 30 before 2025-03-02..03-31, last 7 days 2025-04-24..04-30.

The model is model_pages.yaml with one change made here, in memory: arrears is the default area, so that GET /me and
GET /home open it."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml

from phase_b import config
from phase_b.contracts.ir import Compare, IRv1, TimeRange
from phase_b.contracts.ui import BlockResult
from phase_b.db import connect
from phase_b.db.conversations import DbConversationStore
from phase_b.engine.cube.live_lookup import live_for
from phase_b.flow.access import ModelAccess
from phase_b.flow.b10_shape import TIME_KEY, baseline_col
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.index import distinct
from phase_b.s1.errors import LoaderRefusal
from tests import ui_common as ui
from tests.conftest import admin_conn_to
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.companies import ROOT, warehouse
from tests.step3b_common import ref
from tests.test_items2_runner import cube_world
from tests.test_ui_second_company import EXPECTED
from tests.test_ui_views import NoAI, close

NOW = datetime(2025, 4, 30, 22, 30, tzinfo=timezone.utc)
LAST_30 = ("2025-04-01", "2025-05-01")
PREVIOUS_30 = ("2025-03-02", "2025-04-01")
LAST_7 = ("2025-04-24", "2025-05-01")

MAIN = "bank_daily_overdue.daily_overdue_total"
AVG = "bank_daily_overdue.daily_overdue_avg"
REGION, STATE, CITY = "bank_daily_overdue.region", "bank_daily_overdue.state", "bank_daily_overdue.city"
AREA, AREA_LABEL, CLIENT = "arrears", "Forderungen", "Made-up Bank"
NOW_TOTAL = EXPECTED["main_measure_last_30_days"][0][0]            # 116100
BEFORE_TOTAL = EXPECTED["main_measure_30_days_before"][0][0]       # 111600
# names of model alpha that no page of the bank may hold
ALPHA = ("events_a", "measure_a", "unit_a", "wh_a", "region_code", "Client Alpha", "Area One")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


# ================================================================ model and warehouse
def _area(doc, name: str) -> dict:
    return next(v for v in h.views(doc) if v["name"] == name)


def bank_pages(doc):
    """The change of the module docstring."""
    h.tenant(doc)["default_view"] = AREA


def no_ranking(doc):
    """No ranking dimension: arrears loses it, and lending gets page settings without one."""
    bank_pages(doc)
    del _area(doc, AREA)["ext"]["page"]["ranking_dimension"]
    _area(doc, "lending")["ext"]["page"] = {"main_measure": "loan_book.principal_total"}


@pytest.fixture(scope="module")
def cube(pb_db):
    with warehouse("bank", config.ADMIN_DSN) as dsn, cube_world(dsn, pb_db) as made:
        yield made


def publish(cube, mutate) -> ui.World:
    """Model model_pages.yaml with `mutate`, as a new tenant (so a result cache of its own)."""
    doc = yaml.safe_load((ROOT / "bank" / "model_pages.yaml").read_text(encoding="utf-8"))
    mutate(doc)
    pub = w4.publish_doc(SimpleNamespace(dsn=cube.dsn), cube.pb_db, doc, index=True)
    cube.eng.register(pub.tenant, pub.version, pub.manifest)
    return ui.World(pub.tenant, pub.version, pub.manifest, "treasury", AREA, MAIN, REGION, cube.dsn)


@pytest.fixture(scope="module")
def world(cube):
    return publish(cube, bank_pages)


# ================================================================ harness
class Bank:
    """The served routes for one user of one published model, at the clock of this file."""

    def __init__(self, world, cube, keys, uid="user_1"):
        self.world, self.cube, self.keys, self.uid = world, cube, keys, uid
        connect_ = lambda: connect.connect_app(cube.pb_db)      # noqa: E731
        access = ModelAccess()
        deps = ui.make_deps(world, cube.pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[world.ir()])), engine=cube.eng,
                            conversations=DbConversationStore(connect_, access), access=access)
        steps = real_steps(engine=cube.eng, llm=deps.llm, store_connect=connect_)
        self.no_ai = NoAI()
        self.deps = replace(
            deps, shape=steps["shape"], card_visuals=steps["card_visuals"], freshness_for=steps["freshness_for"],
            live_for=live_for(cube.eng),
            distinct_for=lambda ctx, gctx: distinct.distinct_for(cube.eng._gateway, ctx.manifest)(ctx, gctx),
            session=SessionStoreImpl(connect_, now=lambda: NOW), answer=AnswerBuilder(now=lambda: NOW),
            now=lambda: NOW)

    def ask(self, question: str, *, dimensions=(), compare=True):
        """One real turn with a recorded plan: the main measure over the last 30 complete days."""
        ir = IRv1(view=AREA, measures=[MAIN], dimensions=list(dimensions),
                  time=TimeRange(kind="relative", unit="day", n=30, anchor="completed"),
                  compare=Compare(kind="previous_period") if compare else None,
                  order_by=[(MAIN, "desc")] if dimensions else [])
        deps = ui.with_llm(self.deps, ui.plan_script(ui.sq(1, plans=[ir])))
        turn = ui.ask(deps, ui.token(self.world, self.keys, uid=self.uid), question, session_id=str(uuid4()))
        assert turn.answers[0].status == "ok", turn.answers[0]
        return turn

    def call(self, method: str, path: str, body=None, *, uid=None, **params):
        """A route with no AI."""
        deps = replace(self.deps, llm=self.no_ai, narrate=self.no_ai)
        client = ui.served(self.cube.pb_db, self.keys.pub, deps)
        auth = {"Authorization": f"Bearer {ui.token(self.world, self.keys, uid=uid or self.uid)}"}
        return client.request(method, path, json=body, params=params or None, headers=auth)

    def ok(self, method: str, path: str, body=None, *, status=200, **params) -> dict:
        res = self.call(method, path, body, **params)
        assert res.status_code == status, (path, res.status_code, res.text)
        assert self.no_ai.calls == 0
        return res.json()

    def run(self, view_id: str, body=None) -> BlockResult:
        block = BlockResult.model_validate(self.ok("POST", f"/views/{view_id}/run", body or {}))
        assert block.status == "ok", block
        return block

    def pin(self, turn, listed="kpi_cards", index=0) -> str:
        body = {"turn_id": turn.turn_id, "card_id": "sq_1", "list": listed, "index": index}
        return self.ok("POST", "/views", body, status=201)["view_id"]

    def statements(self) -> int:
        """Every audited warehouse statement of this tenant."""
        with admin_conn_to(self.cube.pb_db) as conn:
            return conn.execute("SELECT count(*) FROM phase_b.gateway_audit WHERE tenant_id = %s",
                                (self.world.tenant,)).fetchone()[0]


@pytest.fixture
def bank(world, cube, keys):
    return Bank(world, cube, keys)


# ================================================================ hand-written SQL
def sql(dsn, days, select="SUM(overdue_amount)", tail="") -> list[tuple]:
    return ref(dsn, f"SELECT {select} FROM wh_bank.bank_daily_overdue "
                    f"WHERE overdue_date >= %s AND overdue_date < %s {tail}", days)


def total(dsn, days, tail="") -> float:
    return float(sql(dsn, days, tail=tail)[0][0])


def by(dsn, days, column="region") -> dict[str, float]:
    return {k: float(v) for k, v in sql(dsn, days, f"{column}, SUM(overdue_amount)", "GROUP BY 1")}


def column(data, name: str) -> list:
    return [row[data.columns.index(name)] for row in data.rows]


def cells(turn) -> dict[str, tuple]:
    """column -> (raw value, ready text, tone) of every one-value KPI card of the answer."""
    out = {}
    for card in turn.answers[0].kpi_cards:
        data = card.data
        tone = data.tone[0][0] if data.tone else None
        out[data.columns[0]] = (data.rows[0][0], data.text[0][0], tone)
    return out


def no_foreign_text(*replies) -> str:
    """The replies of pages as one text, without the SQL (its parameters are written $1): no dollar, no alpha name."""
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k != "sql"}
        return [strip(v) for v in x] if isinstance(x, list) else x

    text = json.dumps([strip(r) for r in replies], ensure_ascii=False)
    assert "$" not in text, text[max(text.find("$") - 200, 0):text.find("$") + 80]
    assert not [name for name in ALPHA if name in text]
    return text


# ================================================================ control of the hand numbers
def test_the_hand_sql_agrees_with_the_expected_numbers(cube):
    assert total(cube.dsn, LAST_30) == NOW_TOTAL == 116100
    assert total(cube.dsn, PREVIOUS_30) == BEFORE_TOTAL == 111600
    assert total(cube.dsn, LAST_7) == 27090
    now, before = by(cube.dsn, LAST_30), by(cube.dsn, PREVIOUS_30)
    change = {k: now[k] - before[k] for k in now}
    assert (max(change, key=change.get), min(change, key=change.get)) == ("Seeland", "Bergland")
    assert (before["Seeland"], now["Seeland"], before["Bergland"], now["Bergland"]) == (12000, 21000, 21000, 10500)


# ================================================================ the area names
def test_an_area_named_like_a_table_is_refused_at_load(cube):
    """With such a name the engine could compile no query of the client, so the model is not published."""
    def clash(doc):
        bank_pages(doc)
        _area(doc, "locations")["name"] = "bank_locations"

    with pytest.raises(LoaderRefusal) as refused:
        publish(cube, clash)
    assert (refused.value.code, refused.value.detail) == ("area_named_like_dataset", {"view": "bank_locations"})


# ================================================================ 1. /me
def test_me_shows_the_bank_in_german_and_in_berlin_time(bank):
    me = bank.ok("GET", "/me")
    assert (me["client_name"], me["area_label"], me["default_area"]) == (CLIENT, AREA_LABEL, AREA)
    assert {"name": AREA, "label": AREA_LABEL} in me["areas"]
    assert (me["locale"], me["timezone"]) == ("de_DE", "Europe/Berlin")
    assert me["today_text"] == "Donnerstag, 1. Mai 2025"          # still 30 April in UTC
    no_foreign_text(me)


# ================================================================ 2, 3. Ask
def test_ask_gives_the_main_number_in_euro_with_the_change_as_worse(bank):
    turn = bank.ask("What is the daily overdue total?")
    found = cells(turn)
    assert found[MAIN][:2] == (close(total(bank.world.dsn, LAST_30)), "116,1 K EUR")
    assert found[baseline_col(MAIN)][:2] == (close(total(bank.world.dsn, PREVIOUS_30)), "111,6 K EUR")
    change = (NOW_TOTAL - BEFORE_TOTAL) / BEFORE_TOTAL
    percent = [v for k, v in found.items() if k.startswith("pct_diff:")]
    assert percent == [(pytest.approx(change), "4,03%", "worse")], found      # desired_direction: decrease
    assert bank.statements() > 0
    no_foreign_text(turn.model_dump(mode="json"))


def test_ask_by_region_gives_the_rows_of_the_hand_sql(bank):
    turn = bank.ask("What is the daily overdue total by region?", dimensions=[REGION], compare=False)
    answer = turn.answers[0]
    data = (answer.charts or answer.tables)[0].data
    rows = dict(zip(column(data, REGION), column(data, MAIN)))
    assert rows == close(by(bank.world.dsn, LAST_30))
    assert sum(rows.values()) == close(NOW_TOTAL)
    assert list(rows)[:5] == [r[0] for r in EXPECTED["top_5_ranking_dimension"]]
    texts = dict(zip(column(data, REGION), (row[data.columns.index(MAIN)] for row in data.text)))
    assert (texts["Seeland"], texts["Bergland"]) == ("21 K EUR", "10,5 K EUR")
    no_foreign_text(turn.model_dump(mode="json"))


# ================================================================ 4. chats
def test_a_chat_is_listed_and_opens_with_no_warehouse_statement(world, cube, keys):
    v = Bank(world, cube, keys, uid="user_chat")
    question = "What is the daily overdue total in this chat?"
    turn = v.ask(question)
    before = v.statements()
    assert before > 0                                                                       # control: asks are counted
    item, = v.ok("GET", "/conversations")["items"]
    assert (item["title"], item["question_count"], item["value_text"]) == (question, 1, "116,1 K EUR"), item
    assert item["date_text"] == "01.05.2025", item                                          # Berlin, not 30 April
    opened = v.ok("GET", f"/conversations/{item['conversation_id']}/turns")
    shown, = opened["turns"]
    assert (shown["turn_id"], shown["state"], shown["question"]) == (turn.turn_id, "shown", question)
    assert shown["asked_at_text"] == "01.05.2025, 00:30"
    live, stored = turn.model_dump(mode="json")["answers"][0], shown["response"]["answers"][0]
    for name in ("headline", "scope_line", "narrative"):
        assert stored[name] == live[name], name
    assert [k["data"]["text"] for k in stored["kpi_cards"]] == [k["data"]["text"] for k in live["kpi_cards"]]
    assert v.statements() == before
    assert v.ok("GET", "/conversations", uid="user_other")["items"] == []                   # another user: no chat
    no_foreign_text(item, opened)


# ================================================================ 5. board
def test_a_board_block_of_the_last_7_days_equals_the_hand_sql(bank):
    view_id = bank.pin(bank.ask("What is the daily overdue total for my board?"))
    made = bank.ok("POST", "/boards", {"title": "Morning", "tiles": [{"view_id": view_id}]}, status=201)
    opened = bank.ok("GET", f"/boards/{made['board_id']}")
    assert [t["view_id"] for t in opened["tiles"]] == [view_id]

    def shown(block) -> tuple:
        visual = block.kpi or block.chart or block.table
        return visual.data.rows[0][visual.data.columns.index(MAIN)]

    assert shown(bank.run(view_id)) == close(total(bank.world.dsn, LAST_30))                             # control
    week = bank.run(view_id, {"period_days": 7})
    assert shown(week) == close(total(bank.world.dsn, LAST_7)), week
    no_foreign_text(opened, bank.ok("GET", "/boards"), week.model_dump(mode="json"))


# ================================================================ 6. watchlist
def test_a_watch_rule_shows_full_german_numbers_and_the_hand_value(world, cube, keys):
    v = Bank(world, cube, keys, uid="user_watch")

    def rule(limit, scope=None) -> dict:
        body = {"area": AREA, "measure": MAIN, "above": True, "limit": limit, "enabled": True}
        return v.ok("POST", "/watch-rules", body if scope is None else {**body, "scope_value": scope}, status=201)

    first = rule(95250)
    assert (first["limit_text"], first["unit_label"], first["limit"]) == ("95.250 EUR", "EUR", 95250)
    rule(120000)                                                                # control: a rule that is within
    rule(20000, "Seeland")
    rule(22000, "Seeland")
    checked = v.ok("POST", "/watch-rules/check")
    got = [(r["state"], r["value_text"], r["difference_text"]) for r in checked["rules"]]
    seeland = total(world.dsn, LAST_30, "AND region = 'Seeland'")
    assert seeland == 21000 and total(world.dsn, LAST_30) == 116100
    assert got == [("triggered", "116.100 EUR", "+20.850 EUR"), ("within", "116.100 EUR", "-3.900 EUR"),
                   ("triggered", "21.000 EUR", "+1.000 EUR"), ("within", "21.000 EUR", "-1.000 EUR")]
    assert checked["outside_count"] == 2
    listed = v.ok("GET", "/watch-rules")
    assert [r["scope_label"] for r in listed["rules"]] == ["All", "All", "Seeland", "Seeland"]
    no_foreign_text(listed, checked)


# ================================================================ 7. Home
def test_home_and_all_its_blocks_show_the_hand_numbers(bank):
    dsn = bank.world.dsn
    home = bank.ok("GET", "/home", area=AREA)
    assert (home["date_text"], home["client_name"], home["area_label"]) == ("01.05.2025", CLIENT, AREA_LABEL)
    sections = home["sections"]
    assert sections["main"] == {"view_id": f"std:{AREA}:main", "split_label": "State"}
    assert sections["kpis"] == [{"view_id": f"std:{AREA}:metric:{AVG}"}]
    assert (sections["ranking"]["label"], sections["ranking"]["filter_label"]) == ("Region", "City")

    main = bank.run(sections["main"]["view_id"])
    assert main.kpi.data.rows[0][0] == close(NOW_TOTAL)
    assert (main.previous.value, main.previous.text) == (close(BEFORE_TOTAL), "111,6 K EUR")
    assert (main.change.text, main.change.tone) == ("4,03%", "worse")
    days = {d.isoformat(): float(x) for d, x in sql(dsn, LAST_30, "overdue_date, SUM(overdue_amount)", "GROUP BY 1")}
    assert {str(d)[:10]: x for d, x in zip(column(main.trend.data, TIME_KEY), column(main.trend.data, MAIN))} \
        == close(days)
    split = {(str(d)[:10], s): x for d, s, x in zip(*(column(main.chart.data, c) for c in (TIME_KEY, STATE, MAIN)))}
    by_day = sql(dsn, LAST_30, "overdue_date, state, SUM(overdue_amount)", "GROUP BY 1, 2")
    assert split == close({(d.isoformat(), s): float(x) for d, s, x in by_day})
    # state S1 = Seeland 21000 + Bergland 10500; S2 = 19500 + 18600 + 18000; S5 = 15000 + 13500
    assert by(dsn, LAST_30, "state") == {"S1": 31500, "S2": 56100, "S5": 28500}
    assert main.chart.data.series_total_text == {"S1": "31,5 K EUR", "S2": "56,1 K EUR", "S5": "28,5 K EUR"}

    average = bank.run(sections["kpis"][0]["view_id"])
    rows = sql(dsn, LAST_30, "COUNT(*)")[0][0]
    assert average.kpi.data.rows[0][0] == close(NOW_TOTAL / rows)
    assert average.previous.value == close(BEFORE_TOTAL / rows)

    ranking = bank.run(sections["ranking"]["view_id"])
    shown = list(zip(column(ranking.chart.data, REGION), column(ranking.chart.data, MAIN)))
    assert dict(shown) == close(by(dsn, LAST_30))
    assert shown[:5] == [(name, close(value)) for name, value, _ in EXPECTED["top_5_ranking_dimension"]]

    detail = bank.run(sections["ranking"]["detail_view_id"],
                      {"filters": [{"dimension": REGION, "value": "Seeland"}]})
    assert (detail.kpi.data.rows[0][0], detail.previous.value) == (close(21000), close(12000))
    assert detail.share.value == pytest.approx(21000 / 116100)
    assert [(o.value.value, o.value.text) for o in detail.others] == [(close(700), "700 EUR")]

    focus = bank.run(sections["focus"]["view_id"])
    items = {i.kind: i for i in focus.items}
    assert set(items) == {"fall", "rise"}
    assert (items["rise"].title, items["rise"].tone) == ("Biggest rise: Seeland", "worse")
    assert (items["fall"].title, items["fall"].tone) == ("Biggest fall: Bergland", "better")
    assert "from 12 K EUR to 21 K EUR" in items["rise"].text, items["rise"].text
    assert "from 21 K EUR to 10,5 K EUR" in items["fall"].text, items["fall"].text

    blocks = [b.model_dump(mode="json") for b in (main, average, ranking, detail, focus)]
    text = no_foreign_text(home, *blocks)
    assert "EUR" in text and CLIENT in text                             # control: the checked text has the page


def _ready(visual) -> list[list[str]]:
    """A visual or table of a block: every shown cell has its text; a chart also has the ticks of its axis."""
    data = visual.data
    assert data.text is not None and [len(r) for r in data.text] == [len(data.columns)] * len(data.rows), visual
    assert all(isinstance(t, str) and t for row in data.text for t in row), data.text
    if getattr(visual, "kind", "kpi_card") != "kpi_card":
        ticks = visual.axis_ticks["value"]
        assert any(t.text.endswith(" EUR") for t in ticks), ticks
    return data.text


def test_the_visuals_of_a_block_carry_their_ready_text(bank):
    """UI-1, UI-2: each shown value of a standard view and of a pinned view comes from the server as text too, here in
    German with EUR; charts have their axis ticks."""
    std = f"std:{AREA}"
    assert _ready(bank.run(f"{std}:metric:{AVG}").kpi) == [["552,86 EUR"]]                       # one measure
    main = bank.run(f"{std}:main")
    assert _ready(main.kpi) == [["116,1 K EUR"]]
    assert _ready(main.trend)[0] == ["01.04.2025", "3.870 EUR"]
    assert _ready(main.chart)[0][0] == "01.04.2025"
    assert main.chart.data.series_total_text == {"S1": "31,5 K EUR", "S2": "56,1 K EUR", "S5": "28,5 K EUR"}
    assert main.chart.data.column_labels[TIME_KEY] == "Overdue date"                             # not "bucket"
    trend = bank.run(f"{std}:trend")
    assert _ready(trend.chart)[0] == ["01.04.2025", "3.870 EUR"]
    assert trend.chart.data.column_labels[TIME_KEY] == "Overdue date"
    assert _ready(bank.run(f"{std}:split").chart)[0] == ["S2", "56,1 K EUR"]
    ranking = bank.run(f"{std}:ranking")
    assert _ready(ranking.chart)[0] == ["Seeland", "21 K EUR"] == _ready(ranking.table)[0]
    detail = bank.run(f"{std}:ranking_detail", {"filters": [{"dimension": REGION, "value": "Seeland"}]})
    assert _ready(detail.kpi) == [["21 K EUR"]] and _ready(detail.trend)[0] == ["01.04.2025", "700 EUR"]
    assert _ready(bank.run(f"{std}:kpis").table)[0][2] == "116,1 K EUR"

    number = bank.pin(bank.ask("What is the daily overdue total as a block?"))
    assert _ready(bank.run(number).kpi) == [["116,1 K EUR"]]
    by_region = bank.ask("What is the daily overdue total by region as a block?", dimensions=[REGION], compare=False)
    assert _ready(bank.run(bank.pin(by_region, "charts")).chart)[0] == ["Seeland", "21 K EUR"]


def test_the_data_date_of_a_block_is_written_as_on_the_ask_page(bank):
    """The same sentence as GET /me. The deposits of the bank go up to 20 March 2025."""
    view_id = bank.ok("POST", "/views", {"standard": "kpis", "area": "deposits"}, status=201)["view_id"]
    assert bank.run(view_id, {"period_days": 90}).data_as_of_text == "Data up to 20.03.2025"


def test_the_period_line_of_a_block_is_written_for_the_reader(bank):
    """UI-1, UI-2: the screen prints `subtitle` and `period_text` as they are: dates in the client's form, no code word
    of the model, and each period only once."""
    april = "April 2025"                              # a whole month, as a turn writes it
    for kind in ("main", "trend", "kpis"):
        block = bank.run(f"std:{AREA}:{kind}")
        assert (block.subtitle, block.period_text) == ("", april), (kind, block.subtitle, block.period_text)
    pinned = bank.pin(bank.ask("What is the daily overdue total with its period?"))
    week = bank.run(pinned, {"period_days": 7})
    assert (week.subtitle, week.period_text) == (
        "", "24. April 2025 to 30. April 2025 \u00b7 compared with 17. April 2025 to 23. April 2025")


# ================================================================ 8. no ranking dimension
def test_an_area_without_a_ranking_dimension_has_no_ranking_and_no_focus(bank, cube, keys):
    def areas(v) -> dict:
        return {a["area"]: [k["kind"] for k in a["kinds"]] for a in v.ok("GET", "/boards")["options"]["areas"]}

    full = bank.ok("GET", "/home", area=AREA)["sections"]                                    # control
    assert full["ranking"] and full["focus"] and "ranking" in areas(bank)[AREA]

    # the model as shipped: lending has no page settings
    shipped = bank.ok("GET", "/home", area="lending")["sections"]
    assert (shipped["ranking"], shipped["focus"]) == (None, None)
    assert "ranking" not in areas(bank)["lending"]

    v = Bank(publish(cube, no_ranking), cube, keys)
    for area in (AREA, "lending"):
        sections = v.ok("GET", "/home", area=area)["sections"]
        assert sections["main"] and sections["ranking"] is None and sections["focus"] is None, (area, sections)
        assert "ranking" not in areas(v)[area] and "metric" in areas(v)[area], (area, areas(v))
        for kind in ("ranking", "focus"):
            assert v.call("POST", f"/views/std:{area}:{kind}/run", {}).status_code == 404, (area, kind)
    assert v.run(f"std:{AREA}:main").kpi.data.rows[0][0] == close(NOW_TOTAL)
    no_foreign_text(v.ok("GET", "/home", area=AREA), v.ok("GET", "/boards"))
