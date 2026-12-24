"""Onboarding items, step 9 (spec block D, D.4): direction, targets and other benchmarks, usual monthly change and
dated notices. Company "shop" with named additions in a copy, a real Cube process and test database, a recorded
planner and writer. Expected numbers are written by hand (D.4, D.5). Synthetic data only.

The spec does not say where on a card the texts and the target values stand. So a test reads every text of the card
and the input of the writer (`Seen.said`), and every row of its visuals (`Seen.rows`).

Assumed, because the spec gives no name: `flow/notices.store(conn, tenant_id, model, events)` replaces the list of a
client (CHK-21) in the table `phase_b.events` of migration 012. Only `_store` and the isolation test use these."""
from __future__ import annotations

import asyncio
import dataclasses
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest

from phase_b import config
from phase_b.contracts.beside import DataProblem, Event
from phase_b.contracts.ir import BenchmarkUse, Filter, IRv1, RuleUse, TimeRange
from phase_b.contracts.plan import FollowUpEdit
from phase_b.db import connect
from phase_b.engine import capabilities as cap
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b0_auth, benchmarks, followup, turn
from phase_b.flow.real_steps import real_steps
from phase_b.flow.steps import FakeAnswer, ListTraceSink, MemorySessionStore
from phase_b.index import policy
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.s1 import item_checks
from phase_b.s1.errors import LoaderRefusal
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.companies import load_company, warehouse
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.world4e_narrate import SeqLLM
from tests.step3b_common import admin_dsn_of, engine_for
from tests.test_step4c_turn_e2e import AUD, ISS, FakeDistinct, script, sq

pytest_plugins = ("tests.test_step4c_turn_e2e",)

SALES, ORDERS, CUSTOMERS = ("shop_orders2.order_value_total", "shop_orders2.order_count",
                            "shop_orders2.customer_count")
REGION, STATUS, DAY = "shop_orders2.region", "shop_orders2.status_code", "shop_orders2.order_date"
APRIL_6 = datetime(2025, 4, 6, 12, tzinfo=timezone.utc)
DEC_10 = datetime(2025, 12, 10, 12, tzinfo=timezone.utc)

T1 = 'Compared with "monthly target" (approved by: commercial).'
T2 = "No target or other benchmark is available for this number."
T3 = "There is no matching benchmark for this question, so the number is not judged."
T3_TARGET = "There is no matching target for this question, so the number is not compared."
KIND_TEXT = "This kind of benchmark is not supported yet."



# ================================================================ periods and plans
def span(start: date, end: date) -> TimeRange:
    return TimeRange(kind="absolute", start=start, end=end)


def month(m: int, year: int = 2025) -> TimeRange:
    return span(date(year, m, 1), date(year + m // 12, m % 12 + 1, 1))


MARCH, FEBRUARY, APRIL = month(3), month(2), month(4)
TARGET, THRESHOLD = BenchmarkUse(asked="target"), BenchmarkUse(asked="threshold")
ASKED, USUAL = BenchmarkUse(), BenchmarkUse(kind="usual_change")


def plan(measure=SALES, *, dims=(), time=MARCH, use=ASKED, filters=(), **kw) -> IRv1:
    return IRv1(view="shopping", measures=[measure], dimensions=list(dims), time=time, benchmark=use,
                filters=list(filters), **kw)


def eq(member: str, value: str) -> Filter:
    return Filter(member=member, op="eq", values=[value])


# ================================================================ the model: named additions in a copy
def _ext(doc: dict, member: str) -> dict:
    return h.ext_data(h.metric(doc, *member.split(".")))


def shop_doc(*changes) -> dict:
    """model_items.yaml with the additions of D.8 that it lacks: a shared region (BEN-21), the direction of the order
    value, and users with a limit on one column. And the two calendar keys without which no turn runs (B4)."""
    doc = load_company("shop", None, items=True).model
    h.tenant(doc)["calendar"].update(fiscal_year_label="end_year", week_start="mon")
    for table in ("shop_orders2", "shop_targets", "shop_customer_targets"):
        h.dim_ext(doc, table, "region")["shared_dimension_id"] = "sid_region"
    _ext(doc, SALES)["desired_direction"] = "increase"
    tenant = h.tenant(doc)

    def role(name, views, scope="grants"):
        tenant["roles"].append({"name": name, "access_scope": scope, "allowed_views": views})

    def grant(name, table, column, *values):
        tenant["row_grants"].append({"role": name, "dataset": {"parts": ["wh_shop", table]}, "column": column,
                                     "op": "in", "value_source": "literal", "values": list(values)})

    role("north_clerk", ["shopping", "targets", "target_customers"])
    grant("north_clerk", "shop_orders2", "region", "North")
    grant("north_clerk", "shop_targets", "region", "North")
    role("delivered_clerk", ["shopping", "targets"])
    grant("delivered_clerk", "shop_orders2", "status_code", "D")
    grant("delivered_clerk", "shop_targets", "region", "North", "South")
    role("no_targets", ["shopping"], "all_rows")
    for change in changes:
        change(doc)
    return doc


def bench(measure, *entries, **ext):
    def change(doc):
        data = _ext(doc, measure)
        data.update(ext)
        data["benchmarks"] = list(entries)
    return change


def limits(warn=None, bad=None, name="order limits") -> dict:
    given = {k: v for k, v in (("warn", warn), ("bad", bad)) if v is not None}
    return {"name": name, "kind": "threshold", "source": "owner", "per": "month", **given}


def threshold(warn, bad, direction="increase"):
    def change(doc):
        bench(ORDERS, limits(warn, bad))(doc)
        if direction:
            _ext(doc, ORDERS)["desired_direction"] = direction
    return change


LAST_MONTH = {"name": "last month", "kind": "historical_baseline", "source": "owner", "offset_months": 1}
MONTHLY = {"name": "monthly target", "kind": "target", "source": "commercial",
           "measure": "shop_targets.target_value_total", "per": "month", "splits": [REGION]}


def usual(**over):
    def change(doc):
        _ext(doc, SALES).update({"usual_change": 0.2, "usual_change_source": "analyst", **over})
    return change


def without_status_words(doc):
    """The stored codes as they are, so that a question may use the column before step 8."""
    h.dim_ext(doc, "shop_orders2", "status_code").pop("dirty_value_map")


def no_target_on_sales(doc):
    _ext(doc, SALES).pop("benchmarks")


# ================================================================ made rows, far from the dates of the company data
MADE_ORDERS = [  # (day, value): the usual change of 2024, and a month below zero in 2023. All North, status D
    (date(2024, 1, 10), 100), (date(2024, 2, 10), 120), (date(2024, 4, 10), 100), (date(2024, 5, 10), 121),
    (date(2024, 7, 10), 100), (date(2024, 8, 10), 80), (date(2024, 9, 10), 0), (date(2024, 10, 10), 50),
    (date(2023, 1, 10), -10), (date(2023, 2, 10), 50)]
MADE_STORED_N = [(date(2023, 3, 10), "North", 200), (date(2023, 3, 11), "N", 100)]        # BEN-48
MADE_TARGETS = [("North", date(2023, 3, 1), 100), ("North", date(2024, 1, 1), 0), ("South", date(2024, 1, 1), 300), ("NORTH", date(2024, 2, 1), 100)]
# D.3: the customers K1 to K6, November 2025 (one order of K3 in October): (customer, region, status, month)
MADE_CUSTOMERS = [(c, r, s, m) for c, m, orders in (
    ("K1", 11, "N:D N:C S:D"), ("K2", 11, "N:C S:CANC S:D"), ("K3", 11, "N:C N:C"), ("K3", 10, "N:D"),
    ("K4", 11, "N:D N:D N:D"), ("K5", 11, "S:CANC S:CANC S:CANC"), ("K6", 11, "N:C"))
    for r, s in (({"N": "North", "S": "South"}[o.split(":")[0]], o.split(":")[1]) for o in orders.split())]
MADE_CUSTOMER_TARGETS = [("North", date(2025, 11, 1), 1), ("South", date(2025, 11, 1), 3)]
MADE_BRAND = [(date(2022, 1, 10), "Good Foods", 70), (date(2022, 1, 11), "North", 30)]      # BEN-3: a name in the data that holds a judging word


def _add_rows(dsn: str) -> None:
    orders = [(9000 + i, "UC", d, d, "North", "D", v) for i, (d, v) in enumerate(MADE_ORDERS)]
    orders += [(9100 + i, c, date(2025, m, 3), date(2025, m, 3), r, s, 10)
               for i, (c, r, s, m) in enumerate(MADE_CUSTOMERS)]
    orders += [(9200 + i, "UN", d, d, r, "D", v) for i, (d, r, v) in enumerate(MADE_STORED_N)]
    orders += [(9300 + i, "UB", d, d, r, "D", v) for i, (d, r, v) in enumerate(MADE_BRAND)]
    with psycopg.connect(admin_dsn_of(dsn), autocommit=True) as conn, conn.cursor() as cur:
        cur.executemany("INSERT INTO wh_shop.shop_orders2 VALUES (%s,%s,%s,%s,%s,%s,%s)", orders)
        cur.executemany("INSERT INTO wh_shop.shop_targets VALUES (%s,%s,%s)", MADE_TARGETS)
        cur.executemany("INSERT INTO wh_shop.shop_customer_targets VALUES (%s,%s,%s)", MADE_CUSTOMER_TARGETS)


# ================================================================ running a question
@pytest.fixture(autouse=True)
def built(monkeypatch):
    """The gate of BEN-47 is open, so that each test reaches its own feature."""
    monkeypatch.setitem(cap.DECLARATIONS, "measure.benchmarks", None)


@pytest.fixture(scope="module")
def shop(pb_db):
    """get(key, *changes): the model variant `key`, published under its own tenant on one warehouse and one Cube."""
    with warehouse("shop", config.ADMIN_DSN) as dsn:
        _add_rows(dsn)
        proc = CubeProcess(dsn).start()
        engine, runner = engine_for(proc, dsn, pb_db)
        made: dict = {}

        def get(key: str, *changes):
            if key not in made:
                pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, shop_doc(*changes), index=True)
                engine.register(pub.tenant, pub.version, pub.manifest)
                made[key] = SimpleNamespace(pub=pub, engine=engine, pb_db=pb_db)
            return made[key]

        try:
            yield get
        finally:
            runner.close()
            proc.stop()


class Seen:
    def __init__(self, response, writer):
        (self.card,) = response.answers
        self.prompts = [c["user_prompt"] for c in writer.calls]
        self.planner = ""                                   # what the planner was told

        def strings(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    if k != "sql":
                        yield from strings(v)
            elif isinstance(x, list):
                for v in x:
                    yield from strings(v)
            elif isinstance(x, str):
                yield x

        self.text = "\n".join(strings(self.card.model_dump(mode="json")))
        self.said = "\n".join([self.text, *self.prompts])
        self.visuals = [*self.card.kpi_cards, *self.card.charts, *self.card.tables, *self.card.overflow_tables]
        self.rows = [row for v in self.visuals if v.data for row in v.data.rows]

    def row(self, *values) -> bool:
        """Some row of the card holds all these labels and numbers."""
        def has(row, v):
            return any(c == v if isinstance(v, str) else
                       isinstance(c, (int, float)) and not isinstance(c, bool) and abs(c - v) < 1e-9 for c in row)
        return any(all(has(row, v) for v in values) for row in self.rows)

    def number(self, value) -> bool:
        """The number stands somewhere: in a row, or as text on the card or in the input of the writer."""
        return self.row(value) or re.search(rf"(?<![\d.,\-])({value:,}|{value})(?![\d]|[.,][1-9])",
                                            re.sub(r"20\d\d-\d\d-\d\d\S*", "", self.said)) is not None


class Planner(RecordedLLM):
    told = ""

    async def run(self, **kw):
        self.told += kw["system_prompt"] + kw["user_prompt"]
        return await super().run(**kw)


def ask(world, keys, ir: IRv1, *, role="store_owner", now=APRIL_6, question="How did we do?", narrative="Done.",
        monkeypatch=None) -> Seen:
    writer = SeqLLM([{"narrative": narrative, "headline": ""}])
    planner = Planner(script(sq(1, plans=[ir], span=question)))
    store = lambda: connect.connect_app(world.pb_db)                                   # noqa: E731
    deps = turn.TurnDeps(
        public_key=keys.pub, store_connect=store, engine=world.engine, llm=planner, embed_fn=fake_embed,
        live_for=lambda ctx, gctx: StubLiveLookup(), distinct_for=lambda ctx, gctx: FakeDistinct([]),
        answer=FakeAnswer(), session=MemorySessionStore(), trace=ListTraceSink(), now=lambda: now,
        **real_steps(engine=world.engine, llm=writer, store_connect=store))
    token = b0_auth.mint_test_token(private_key=keys.priv, tenant_id=world.pub.tenant, user_id="user_1",
                                    roles=[role], audience=AUD, issuer=ISS)
    seen = Seen(asyncio.run(turn.run_turn(token, question, None, deps=deps)), writer)
    seen.planner = planner.told
    return seen


def answered(seen: Seen) -> Seen:
    assert (seen.card.status, seen.card.not_covered_detail) == ("ok", None), seen.card.narrative_notice
    return seen


def not_judged(seen: Seen, text: str = T3) -> None:
    answered(seen)
    assert text in seen.said, seen.text
    assert not re.search(r"past the (warning|critical) limit|within the limits|better than|worse than", seen.said)


# ================================================================ target (BEN-18 to BEN-29)
def test_each_region_against_its_target(shop, keys):
    """BEN-1 BEN-3 BEN-21 BEN-25, D.4 "March by region against the target", BEN-T1, BEN-T4."""
    seen = answered(ask(shop("base"), keys, plan(dims=[REGION], use=TARGET)))
    assert seen.row("North", 1300, 1200, 100) and seen.row("South", 250, 300, -50), seen.rows
    assert T1 in seen.said
    for word in ("above", "below", "better than", "worse than"):
        assert word in seen.said, word


@pytest.mark.parametrize("direction, ext, word", [
    ("decrease", {"desired_direction": "decrease"}, "worse than"),
    ("flag", {"desired_direction": None, "higher_is_better": False}, "worse than"),
    ("none", {"desired_direction": None}, None),
    ("neutral", {"desired_direction": "neutral"}, None),
    ("ossie", {"desired_direction": None}, "worse than"),
], ids=["decrease", "higher_is_better_false", "no_direction", "neutral", "ossie"])
def test_the_direction_of_the_measure_decides_the_judging_word(shop, keys, direction, ext, word):
    """BEN-1 BEN-2 BEN-3: North alone is above its target."""
    def ossie(doc):
        if direction == "ossie":
            h.metric(doc, *SALES.split("."))["extended_metadata"] = {"desired_direction": "lower_is_better"}

    world = shop(f"direction_{direction}", bench(SALES, MONTHLY, **ext), ossie)
    seen = answered(ask(world, keys, plan(use=TARGET, filters=[eq(REGION, "North")])))
    assert seen.row(1300, 1200) and "above" in seen.said, seen.rows
    if word:
        assert word in seen.said and "better than" not in seen.said
    else:
        assert not re.search(r"\b(better|worse|good|bad)\b", seen.text + "".join(seen.prompts), re.I)


def test_the_writer_may_not_judge_without_a_fact(shop, keys):
    """BEN-3: no benchmark was asked, so there is no judging word."""
    seen = ask(shop("base"), keys, plan(use=None), narrative="The order value is worse.")
    assert "worse" not in (seen.card.narrative or "")


@pytest.mark.parametrize("narrative, stays", [
    ("Sales of Good Foods are listed.", True), ("Sales of Good Foods are good.", False), ("Good Foods sold the most.", True),
], ids=["name_in_the_card", "judgement_beside_the_name", "name_and_a_comparison"])
def test_a_name_that_the_card_shows_is_no_judgement(shop, keys, narrative, stays):
    """BEN-3: "Good" in the name of a value that the card shows is no judging word; beside the name it still is."""
    seen = answered(ask(shop("base"), keys, plan(use=None, dims=[REGION], time=month(1, 2022)), narrative=narrative))
    assert seen.row("Good Foods", 70), seen.rows
    assert seen.card.narrative == (narrative if stays else None), seen.card.narrative_notice


@pytest.mark.parametrize("ir, value, targets", [
    (plan(use=TARGET), 1550, (1200, 300, 1500)),
    (plan(dims=[REGION], use=TARGET, time=span(date(2025, 3, 1), date(2025, 3, 16))), 1050, (1200, 300, 1500)),
    (plan(dims=[REGION], use=TARGET, time=span(date(2025, 1, 1), date(2025, 4, 1))), 1500, (1200, 300)),
    (plan(dims=[REGION], use=TARGET, time=APRIL), 850, (1200, 300, 1500)),
], ids=["no_split", "half_a_month", "quarter", "open_month"])
def test_a_target_of_another_period_or_split_is_not_compared(shop, keys, ir, value, targets):
    """BEN-18 BEN-19 BEN-21 BEN-24, BEN-T3: never divided, never added up."""
    seen = ask(shop("base"), keys, ir)
    not_judged(seen, T3_TARGET)
    assert seen.row(value), seen.rows
    for target in targets:
        assert not seen.number(target), (target, seen.said)


def test_a_filter_of_one_value_is_sent_to_the_target(shop, keys):
    """BEN-21 BEN-26, D.4 "March, filter North"."""
    seen = answered(ask(shop("base"), keys, plan(use=TARGET, filters=[eq(REGION, "North")])))
    assert seen.row(1300, 1200) and "above" in seen.said, seen.rows
    assert not seen.number(1500) and not seen.number(300)


@pytest.mark.parametrize("dims, filters", [([REGION, STATUS], []), ([REGION], [eq(STATUS, "C")])],
                         ids=["another_split", "another_filter"])
def test_another_split_or_filter_than_the_target_has(shop, keys, dims, filters):
    """BEN-21 BEN-22. Stored codes: the column has its value meanings in step 8."""
    seen = ask(shop("codes", without_status_words), keys, plan(dims=dims, use=TARGET, filters=filters))
    not_judged(seen, T3_TARGET)
    assert not seen.number(1200)                 # 300 is a real amount here


def test_a_target_with_a_rule_is_not_compared_without_the_rule(shop, keys):
    """BEN-20 BEN-22: the benchmark of the customer count has a rule and a filter; the question has neither."""
    seen = ask(shop("base"), keys, plan(CUSTOMERS, dims=[REGION], use=TARGET))
    not_judged(seen, T3_TARGET)


def test_a_trend_by_month_compares_each_month(shop, keys):
    """BEN-19 BEN-28: February has no target."""
    ir = plan(dims=[REGION], use=TARGET, time=span(date(2025, 2, 1), date(2025, 4, 1)), time_grain="month")
    seen = answered(ask(shop("base"), keys, ir))
    assert seen.row(1300, 1200, 100) and seen.row(250, 300, -50), seen.rows     # a trend row may hold no region name
    assert "no target" in seen.said


def test_a_target_of_zero_and_a_target_without_a_group(shop, keys):
    """BEN-28 BEN-29, BEN-T5: January 2024 has orders in North only; the target of North is 0: a difference, no
    percentage."""
    seen = answered(ask(shop("base"), keys, plan(dims=[REGION], use=TARGET, time=month(1, 2024))))
    assert seen.row(100, 0) and "1 groups have a target but no data in this period." in seen.said, seen.rows
    assert not seen.row("South")
    assert {c for row in seen.rows for c in row if isinstance(c, (int, float))} <= {0, 100}, seen.rows


def test_two_region_keys_that_differ_only_in_case_are_refused(shop, keys):
    """BEN-27: the orders say North, the target of February 2024 says NORTH."""
    seen = ask(shop("base"), keys, plan(dims=[REGION], use=TARGET, time=month(2, 2024)))
    assert (seen.card.status, seen.card.not_covered_reason) == ("not_covered", "merge_key_ambiguous"), seen.text


def test_a_result_cut_by_the_row_limit_is_not_compared(shop, keys, monkeypatch):
    """BEN-27: a result cut by the row limit is not compared, BEN-T3. A row limit of 2 keeps one of the two regions."""
    from phase_b.engine.cube import engine as engine_module
    from phase_b.gateway import gateway as gateway_module
    small = dataclasses.replace(config.LIMITS, gateway_row_limit=2)
    monkeypatch.setattr(engine_module, "LIMITS", small)
    monkeypatch.setattr(gateway_module, "LIMITS", small)
    seen = ask(shop("base"), keys, plan(dims=[REGION], use=TARGET))
    not_judged(seen, T3_TARGET)
    assert not seen.number(1200) and not seen.number(300), seen.said


def currencies(orders: str, targets: str):
    """A currency column on the order value and on the target, each with one stored code (a constant column stands
    for the stored currency of every row)."""
    def change(doc):
        for table, code in (("shop_orders2", orders), ("shop_targets", targets)):
            h.dataset(doc, table)["fields"].append({"name": "currency", "datatype": "String",
                                                    "expression": {"sql": f"CAST('{code}' AS VARCHAR(3))"}})
        _ext(doc, SALES)["currency_column"] = "currency"
        _ext(doc, "shop_targets.target_value_total")["currency_column"] = "currency"
    return change


@pytest.mark.parametrize("orders, targets, compared", [("AUD", "AUD", True), ("AUD", "NZD", False)],
                         ids=["same_currency", "another_currency"])
def test_a_target_in_another_currency_is_not_compared(shop, keys, orders, targets, compared):
    """BEN-23: same unit, and one currency on both sides, equal, read from the rows by unit_guard. Nothing is
    converted."""
    seen = ask(shop(f"currency_{orders}_{targets}", currencies(orders, targets)), keys,
               plan(dims=[REGION], use=TARGET))
    if compared:
        assert answered(seen).row("North", 1300, 1200, 100), seen.rows
        return
    not_judged(seen, T3_TARGET)
    assert seen.row(1300) and not seen.number(1200) and not seen.number(300), seen.said


# ================================================================ rights (BEN-30 to BEN-33)
def test_a_user_of_one_region_is_compared_in_that_region(shop, keys):
    """BEN-30: South is not named anywhere."""
    seen = answered(ask(shop("base"), keys, plan(dims=[REGION], use=TARGET), role="north_clerk"))
    assert seen.row(1300, 1200, 100), seen.rows          # one group: the row may hold no region name
    assert "South" not in seen.said and "have a target but no data" not in seen.said


def test_a_right_on_a_column_that_is_not_a_split_stops_the_comparison(shop, keys):
    """BEN-30 BEN-33: North 1000 against 1200 would say "below"; no text names the right."""
    seen = ask(shop("base"), keys, plan(dims=[REGION], use=TARGET), role="delivered_clerk")
    not_judged(seen, T3_TARGET)
    assert seen.row(1000) and not seen.number(1200), seen.rows


def test_a_hidden_target_looks_like_no_target(shop, keys):
    """BEN-6 BEN-10 BEN-33 GEN-6, BEN-T2."""
    hidden = answered(ask(shop("base"), keys, plan(dims=[REGION], use=TARGET), role="no_targets"))
    none = answered(ask(shop("no_target", no_target_on_sales), keys, plan(dims=[REGION], use=TARGET),
                        role="no_targets"))

    def shown(s):
        c = s.card
        return (c.status, c.narrative, c.narrative_notice, s.rows,
                [v for k, v in (c.how_made.definitions.items() if c.how_made else []) if k.startswith("disclosure:")])

    assert T2 in hidden.said and shown(hidden) == shown(none)
    assert "monthly target" not in hidden.said and not hidden.number(1200)


def test_a_right_on_a_column_with_value_meanings_stops_the_comparison(shop, keys):
    """BEN-48: North is stored as North and N; the right of the user is on the stored value N."""
    def change(doc):
        for table in ("shop_orders2", "shop_targets", "shop_customer_targets"):
            h.dim_ext(doc, table, "region")["dirty_value_map"] = {"North": ["N"]}
        h.tenant(doc)["roles"].append({"name": "n_clerk", "access_scope": "grants",
                                       "allowed_views": ["shopping", "targets"]})
        for table, value in (("shop_orders2", "N"), ("shop_targets", "North")):
            h.tenant(doc)["row_grants"].append({
                "role": "n_clerk", "dataset": {"parts": ["wh_shop", table]}, "column": "region", "op": "eq",
                "value_source": "literal", "values": [value]})

    seen = ask(shop("region_with_words", change), keys, plan(dims=[REGION], use=TARGET, time=month(3, 2023)),
               role="n_clerk")
    not_judged(seen, T3_TARGET)
    assert seen.row(100) and not seen.row(300), seen.rows        # only the rows stored as N


# ================================================================ which benchmark (BEN-6 to BEN-10)
CHOICES = [{"name": "order limits", "kind": "threshold", "source": "owner", "per": "month", "warn": 1.0}, MONTHLY,
           LAST_MONTH]


@pytest.mark.parametrize("use, role, name", [
    (BenchmarkUse(), "store_owner", "order limits"),
    (TARGET, "store_owner", "monthly target"),
    (THRESHOLD, "store_owner", "order limits"),
    (BenchmarkUse(asked="earlier_period"), "store_owner", "last month"),
    (BenchmarkUse(name="Last  MONTH"), "store_owner", "last month"),
    (BenchmarkUse(), "no_targets", "order limits"),
    (TARGET, "no_targets", None),
    (BenchmarkUse(name="monthly target"), "no_targets", None),
    (BenchmarkUse(name="other"), "store_owner", None),
], ids=["any", "target", "threshold", "earlier", "by_name", "any_of_visible", "hidden_target", "hidden_name",
        "unknown_name"])
def test_the_choice_of_the_benchmark(use, role, name):
    """BEN-6 SHR-6: the first typed one of the kind that was asked, from the visible ones; a text entry is not used."""
    info = policy.get_model(shop_doc(bench(SALES, "shop_targets.target_value_total", *CHOICES)))
    user = load_company("shop", None).users["all"].model_copy(update={"roles": [role]})
    chosen = benchmarks.choose(info, user, SALES, use)
    assert (chosen.name if chosen else None) == name


@pytest.mark.parametrize("entry", [
    {"name": "season", "kind": "seasonal_baseline", "source": "owner", "years": 2},
    {"name": "peers", "kind": "peer", "source": "owner", "by": REGION},
], ids=["seasonal", "peer"])
def test_a_kind_that_is_not_built_is_not_skipped(shop, keys, entry):
    """BEN-7: the first of the list decides; asked for a target, the target is used."""
    world = shop(f"first_{entry['name']}", bench(SALES, entry, MONTHLY))
    seen = ask(world, keys, plan(dims=[REGION]))
    assert (seen.card.status, seen.card.narrative_notice) == ("not_covered", KIND_TEXT), seen.text
    assert not seen.rows
    assert T1 in answered(ask(world, keys, plan(dims=[REGION], use=TARGET))).said


@pytest.mark.parametrize("key, changes, use", [
    ("no_target", (no_target_on_sales,), TARGET),
    ("base", (), BenchmarkUse(name="no such figure")),
    ("base", (), THRESHOLD),
], ids=["none_defined", "unknown_name", "none_of_the_asked_kind"])
def test_without_a_benchmark_the_number_is_given(shop, keys, key, changes, use):
    """BEN-10, BEN-T2."""
    seen = answered(ask(shop(key, *changes), keys, plan(use=use)))
    assert seen.row(1550) and T2 in seen.said, seen.text


def test_a_question_without_a_benchmark_is_as_before(shop, keys):
    """BEN-5 BEN-46: no text of a benchmark, and no target value."""
    seen = answered(ask(shop("base"), keys, plan(dims=[REGION], use=None)))
    assert seen.row("North", 1300) and not seen.number(1200)
    assert not any(t in seen.said for t in ("Compared with", "benchmark for this question", "available for this"))


def test_the_declaration_is_built(monkeypatch):
    """BEN-47. The fixture `built` is undone."""
    monkeypatch.undo()
    assert cap.DECLARATIONS["measure.benchmarks"] is None


def test_the_planner_is_told_the_benchmarks_that_the_user_may_see(shop, keys):
    """SHR-4: each with its kind; a benchmark with a hidden member is not listed."""
    world = shop("two_kinds", bench(SALES, limits(warn=1, name="order limits"), MONTHLY))
    owner = ask(world, keys, plan(use=None)).planner
    other = ask(world, keys, plan(use=None), role="no_targets").planner
    assert "order limits" in owner and "monthly target" in owner and "threshold" in owner
    assert "order limits" in other and "monthly target" not in other


# ================================================================ earlier period (BEN-11 to BEN-13)
def earlier():
    return ("earlier", bench(SALES, LAST_MONTH))


@pytest.mark.parametrize("time, now_value, before", [
    (MARCH, 1550, 200),
    (span(date(2025, 4, 1), date(2025, 4, 6)), 450, 600),
], ids=["whole_month", "open_month_same_number_of_days"])
def test_the_period_before(shop, keys, time, now_value, before):
    """BEN-11 BEN-12, D.4: March against February; 1 to 5 April (today is 6 April) against 1 to 5 March, never the whole March."""
    seen = answered(ask(shop(*earlier()), keys, plan(time=time)))
    assert seen.number(now_value) and seen.number(before), seen.said
    assert not (before == 600 and seen.number(1550))
    assert 'Compared with "last month" (approved by: owner).' in seen.said


@pytest.mark.parametrize("over", [
    dict(time=span(date(2025, 3, 5), date(2025, 4, 1))), dict(time=span(date(2025, 3, 1), date(2025, 3, 16))),
    dict(time=month(3), time_grain="week"), dict(time=TimeRange(kind="all_time")),
], ids=["not_from_a_month_start", "closed_part_of_a_month", "trend", "all_time"])
def test_a_period_that_cannot_be_moved_back(shop, keys, over):
    """BEN-13, BEN-T3."""
    not_judged(ask(shop(*earlier()), keys, plan(**over)))


# ================================================================ threshold (BEN-14 to BEN-17)
CRITICAL, WARNING, WITHIN = "past the critical limit", "past the warning limit", "within the limits"


@pytest.mark.parametrize("warn, bad, direction, time, value, word", [
    (10, 5, "increase", FEBRUARY, 1, CRITICAL),
    (10, 5, "increase", MARCH, 8, WARNING),
    (10, 8, "increase", MARCH, 8, CRITICAL),
    (8, 5, "increase", MARCH, 8, WARNING),
    (3, 1, "increase", MARCH, 8, WITHIN),
    (5, 10, "decrease", MARCH, 8, WARNING),
    (5, 8, "decrease", MARCH, 8, CRITICAL),
    (8, 10, "decrease", MARCH, 8, WARNING),
    (None, 9, "increase", MARCH, 8, CRITICAL),
], ids=["critical", "warning", "exactly_bad", "exactly_warn", "within", "decrease", "decrease_exactly_bad",
        "decrease_exactly_warn", "bad_only"])
def test_a_threshold(shop, keys, warn, bad, direction, time, value, word):
    """BEN-14 BEN-15: a value on a limit is past it; `bad` is tested first. BEN-T4."""
    world = shop(f"limits_{warn}_{bad}_{direction}", threshold(warn, bad, direction))
    seen = answered(ask(world, keys, plan(ORDERS, time=time, use=THRESHOLD)))
    assert seen.row(value) and word in seen.said, seen.said
    assert not any(other in seen.said for other in (CRITICAL, WARNING, WITHIN) if other != word)


def test_a_threshold_without_a_direction(shop, keys):
    """BEN-2 BEN-16: only "below" the one limit and "above" the other."""
    seen = answered(ask(shop("limits_no_direction", threshold(10, 5, None)), keys, plan(ORDERS, use=THRESHOLD)))
    assert "below" in seen.said and "above" in seen.said, seen.said
    assert not re.search(r"past the|\b(better|worse|good|bad|critical|warning)\b", seen.text + "".join(seen.prompts))


def test_a_threshold_on_each_month_of_a_trend(shop, keys):
    """BEN-14: February 1 order, March 8."""
    ir = plan(ORDERS, time=span(date(2025, 2, 1), date(2025, 4, 1)), use=THRESHOLD, time_grain="month")
    seen = answered(ask(shop("limits_10_5_increase", threshold(10, 5)), keys, ir))
    assert CRITICAL in seen.said and WARNING in seen.said, seen.said


@pytest.mark.parametrize("over, role", [
    (dict(dims=[REGION]), "store_owner"), (dict(filters=[eq(REGION, "North")]), "store_owner"),
    (dict(time=span(date(2025, 3, 1), date(2025, 3, 16))), "store_owner"), (dict(), "north_clerk"),
], ids=["split", "filter", "part_of_a_month", "row_limit"])
def test_a_threshold_that_does_not_match(shop, keys, over, role):
    """BEN-14 BEN-32, BEN-T3."""
    world = shop("limits_10_5_increase", threshold(10, 5))
    not_judged(ask(world, keys, plan(ORDERS, use=THRESHOLD, **over), role=role))


@pytest.mark.parametrize("direction, warn, bad, refused", [
    ("increase", 5, 10, True), ("increase", 5, 5, True), ("increase", 10, 5, False),
    ("decrease", 10, 5, True), ("decrease", 5, 10, False), ("increase", None, 10, False),
], ids=["increase_reversed", "increase_equal", "increase", "decrease_reversed", "decrease", "one_limit"])
def test_limits_in_the_wrong_order_are_refused_at_load(direction, warn, bad, refused):
    """BEN-17."""
    model = policy.get_model(shop_doc(threshold(warn, bad, direction)))._m
    if not refused:
        return item_checks.check_static(model)
    with pytest.raises(LoaderRefusal) as e:
        item_checks.check_static(model)
    assert e.value.code == "benchmark_limits_reversed"


# ================================================================ usual monthly change (BEN-34 to BEN-39)
def change_text(inside: bool) -> str:
    word = "within" if inside else "larger than"
    return rf"The change is {word} the usual monthly change of 20(\.0+)? ?% \(configured by: analyst\)\."


@pytest.mark.parametrize("m, inside", [(2, True), (5, False), (8, True)], ids=["up_20", "up_21", "down_20"])
def test_a_change_against_the_usual_change(shop, keys, m, inside):
    """BEN-35 BEN-36 BEN-39, BEN-T6, BEN-T7: 100 to 120, 100 to 121, 100 to 80."""
    seen = answered(ask(shop("usual", usual()), keys, plan(time=month(m, 2024), use=USUAL)))
    assert re.search(change_text(inside), seen.said), seen.said
    assert not re.search(change_text(not inside), seen.said) and "is marked as" not in seen.said


@pytest.mark.parametrize("over, role", [
    (dict(time=month(10, 2024)), "store_owner"), (dict(time=month(7, 2024)), "store_owner"),
    (dict(time=month(2, 2023)), "store_owner"), (dict(time=APRIL), "store_owner"),
    (dict(dims=[REGION]), "store_owner"), (dict(filters=[eq(REGION, "North")]), "store_owner"),
    (dict(), "north_clerk"),
], ids=["before_zero", "before_blank", "before_negative", "open_month", "split", "filter", "row_limit"])
def test_a_change_that_is_not_judged(shop, keys, over, role):
    """BEN-32 BEN-35 BEN-37, BEN-T3."""
    seen = ask(shop("usual", usual()), keys, plan(use=USUAL, **over), role=role)
    not_judged(seen)
    assert "usual monthly change of" not in seen.said


def test_a_change_of_points_is_not_judged(shop, keys):
    """BEN-37: change_unit is not pct."""
    not_judged(ask(shop("usual_pp", usual(change_unit="pp")), keys, plan(time=month(2, 2024), use=USUAL)))


@pytest.mark.parametrize("key, over, text", [
    ("high", {"high_months": [2]}, "February is marked as a high month."),
    ("low", {"low_months": [1]}, "January is marked as a low month."),
], ids=["high", "low"])
def test_a_marked_month_is_named(shop, keys, key, over, text):
    """BEN-38, BEN-T8: the month, or the month before; no reason is given."""
    seen = answered(ask(shop(f"usual_{key}", usual(**over)), keys, plan(time=month(2, 2024), use=USUAL)))
    assert text in seen.said and re.search(change_text(True), seen.said), seen.said


def test_a_follow_up_sets_the_benchmark_and_another_measure_removes_it():
    """SHR-7."""
    base = IRv1(view="shopping", measures=[SALES], filters=[eq(REGION, "North")], time=MARCH)
    after = followup.apply_edits(base, [FollowUpEdit(op="set_benchmark", benchmark=TARGET)])
    assert after == base.model_copy(update={"benchmark": TARGET})
    assert followup.apply_edits(after, [FollowUpEdit(op="set_measure", measure=ORDERS)]).benchmark is None


# ================================================================ a critical data problem (BEN-4)
def test_no_judging_word_with_a_critical_data_problem(shop, keys, monkeypatch):
    """BEN-4 (HON-04): the numbers and the warning stay."""
    from phase_b.flow import b1_load
    problem = DataProblem(target="shop_orders2", kind="late", severity="critical", text="Orders may be missing.",
                          affected_start=date(2025, 3, 1), affected_end=date(2025, 4, 1), state="open",
                          repaired=False, source="owner", as_of=date(2025, 4, 1))
    real = b1_load.load
    monkeypatch.setattr(b1_load, "load",
                        lambda *a, **k: dataclasses.replace(real(*a, **k), data_problems=[problem]))
    seen = answered(ask(shop("base"), keys, plan(dims=[REGION], use=TARGET)))
    assert seen.row("North", 1300, 1200) and "Orders may be missing." in seen.text
    assert not re.search(r"better than|worse than", seen.said)


# ================================================================ a target on a rule (D.4, D.5), needs step 10
def rule_of_three(doc):
    h.ext_data(doc)["calculated_rules"][0]["value"] = 3
    _ext(doc, CUSTOMERS)["benchmarks"][0]["filters"] = [{"member": STATUS, "op": "eq", "values": ["C"]}]


ACTIVE = [RuleUse(name="active customers")]
NOVEMBER, CANCELLED = month(11), [eq(STATUS, "Cancelled")]


@pytest.mark.parametrize("over, role, judged, total", [
    (dict(dims=[REGION], rules=ACTIVE, filters=CANCELLED), "store_owner", True, None),
    (dict(dims=[REGION], filters=CANCELLED), "store_owner", False, None),
    (dict(dims=[REGION], rules=ACTIVE), "store_owner", False, None),
    (dict(rules=ACTIVE, filters=CANCELLED), "store_owner", False, 3),
    (dict(dims=[REGION], rules=[RuleUse(name="active customers", keep="no")], filters=CANCELLED), "store_owner",
     False, None),
], ids=["by_region", "without_the_rule", "without_the_filter", "total", "not_the_rule"])
def test_a_target_on_a_rule(shop, keys, over, role, judged, total):
    """BEN-20 BEN-22 BEN-24 BEN-31, D.4: the total is 3, never 4."""
    world = shop("rule_of_three", rule_of_three)
    seen = ask(world, keys, plan(CUSTOMERS, time=NOVEMBER, use=TARGET, **over), role=role, now=DEC_10)
    if not judged:
        not_judged(seen, T3_TARGET)
        assert total is None or (seen.row(total) and not seen.row(4))
        return
    answered(seen)
    assert seen.row("North", 2, 1) and seen.row("South", 2, 3), seen.rows
    assert "above" in seen.said and "below" in seen.said


def test_a_target_on_a_rule_for_a_user_with_a_row_limit(shop, keys):
    """BEN-31 RUL-4. By hand: with the North rows of March only E5 has two orders, one of them cancelled. The target of
    North is 3, but the rule saw a part of the rows, so nothing is compared."""
    ir = plan(CUSTOMERS, dims=[REGION], use=TARGET, rules=ACTIVE, filters=CANCELLED)
    seen = ask(shop("base"), keys, ir, role="north_clerk")
    not_judged(seen, T3_TARGET)
    assert seen.rows == [[1]], seen.rows          # one row: a number card


def test_no_comparison_when_the_row_limit_leaves_no_customer(shop, keys):
    """D.3, user with rights on North only: with cancelled orders 0 (none), so the card is empty."""
    seen = ask(shop("rule_of_three", rule_of_three), keys,
               plan(CUSTOMERS, dims=[REGION], use=TARGET, rules=ACTIVE, filters=CANCELLED, time=NOVEMBER),
               role="north_clerk", now=DEC_10)
    assert seen.card.status == "empty" and seen.card.benchmark is None
    assert not re.search(r"above|below", seen.said)


def test_turn_three_of_the_release_conversation(shop, keys):
    """REL-3 BEN-20 BEN-22: conversation.yaml, turn 3 "Is that below target?"."""
    ir = plan(CUSTOMERS, dims=[REGION], use=TARGET, rules=ACTIVE, filters=CANCELLED)
    seen = answered(ask(shop("base"), keys, ir, question="Is that below target?"))
    assert seen.row("North", 2, 3) and seen.row("South", 1, 1), seen.rows
    assert "below" in seen.said and "equal to" in seen.said
    assert 'Compared with "cancelled active customers target" (approved by: commercial).' in seen.said


# ================================================================ dated notices (BEN-40 to BEN-45)
def event(name="Harvest fair", start=date(2025, 3, 10), end=date(2025, 3, 12), place=None, approved=True,
          **kw) -> Event:
    return Event(name=name, kind="festival", start=start, end=end, source="owner", approved=approved,
                 place=None if place is None else {"member": REGION, "value": place}, **kw)


def _store(world, *events) -> None:
    from phase_b.flow import notices
    conn = connect.connect_app(world.pb_db)
    try:
        notices.store(conn, world.pub.tenant, world.pub.manifest, list(events))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def noticed(shop, keys):
    """run(events, ...) on a model of its own; the list is emptied afterwards."""
    world = shop("notices")

    def run(*events, role="store_owner", **over):
        _store(world, *events)
        return answered(ask(world, keys, plan(use=None, **over), role=role))

    yield run
    try:
        _store(world)
    except ImportError:
        pass


@pytest.mark.parametrize("over, shown", [
    (dict(), True),
    (dict(start=date(2025, 2, 20), end=date(2025, 3, 1)), True),
    (dict(start=date(2025, 3, 31), end=date(2025, 4, 3)), True),
    (dict(start=date(2025, 2, 20), end=date(2025, 2, 28)), False),
    (dict(start=date(2025, 4, 1), end=date(2025, 4, 3)), False),
    (dict(approved=False), False),
], ids=["inside", "last_day_is_the_first_of_the_period", "first_day_is_the_last_of_the_period", "ended_before",
        "starts_after", "not_approved"])
def test_a_notice_of_the_days_of_the_answer(noticed, over, shown):
    """BEN-40 BEN-41, BEN-T9."""
    seen = noticed(event(**over))
    assert ("In this period: Harvest fair" in seen.text) is shown, seen.text
    assert seen.row(1550)


@pytest.mark.parametrize("over, shown", [
    (dict(dims=[REGION]), True), (dict(filters=[eq(REGION, "North")]), True), (dict(), False),
    (dict(filters=[eq(REGION, "South")]), False),
], ids=["split", "filter", "whole_company", "another_region"])
def test_a_notice_of_a_place(noticed, over, shown):
    """BEN-42."""
    seen = noticed(event(place="North"), **over)
    assert ("In this period: Harvest fair" in seen.text) is shown, seen.text
    assert not shown or re.search(r"In this period: Harvest fair, [^\n]+ in North\.", seen.text)


def test_a_place_that_the_user_may_not_see(noticed):
    """BEN-43: nothing says that one was left out."""
    seen = noticed(event("Open day", place="North"), event("Harvest fair", place="South"), role="north_clerk",
                   dims=[REGION])
    assert "In this period: Open day" in seen.text
    assert not any(t in seen.said for t in ("Harvest fair", "South")) and not re.search(r"and \d+ more", seen.said)


def test_a_notice_does_not_say_what_the_event_did(noticed):
    """BEN-44: the expected effect is not shown and not given to the writer."""
    seen = noticed(event(expected_effect="decrease"))
    assert "In this period: Harvest fair" in seen.text
    assert not re.search(r"decrease|expected_effect", seen.said)


def test_at_most_three_notices(noticed):
    """BEN-45: by start date, then by name."""
    seen = noticed(event("Echo day", start=date(2025, 3, 11)), event("Delta day", start=date(2025, 3, 10)),
                   event("Bravo day", start=date(2025, 3, 2)), event("Charlie day", start=date(2025, 3, 2)),
                   event("Alpha day", start=date(2025, 3, 11)))
    assert re.findall(r"In this period: (\w+ day)", seen.text) == ["Bravo day", "Charlie day", "Delta day"]
    assert "and 2 more" in seen.text


def test_an_event_with_an_unknown_place_is_not_stored(shop):
    """BEN-40, CHK-21: nothing is written."""
    world = shop("notices")
    bad = Event(name="Fair", kind="festival", start=date(2025, 3, 1), end=date(2025, 3, 2), source="owner",
                approved=True, place={"member": "shop_orders2.nothing", "value": "x"})
    with pytest.raises(LoaderRefusal) as e:
        _store(world, event(), bad)
    assert e.value.code == "member_not_found"


def test_events_of_one_client_are_not_read_by_another(shop, keys):
    """BEN-40: a table for each client, with forced row level security."""
    one, other = shop("notices"), shop("base")
    _store(one, event("Private fair"))
    try:
        assert "Private fair" not in answered(ask(other, keys, plan(use=None))).said
        with connect.connect_app(one.pb_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM phase_b.events").fetchone()[0] == 0
            conn.rollback()
            with connect.tenant_scope(conn, other.pub.tenant):
                assert conn.execute("SELECT COUNT(*) FROM phase_b.events").fetchone()[0] == 0
    finally:
        _store(one)


# ================================================================ lead review 02, A: rights of every table of the area
ALPHA_SALES, ALPHA_REGION = "events_a.measure_a", "events_a.region_code"


def _alpha_doc():
    """F-alpha: the area view_a holds four tables. Role seg_deny has all rows, but a deny rule on segments_a.tier: a
    column of ANOTHER table of the area, not a split. The engine applies it (rls.view_policies)."""
    from pathlib import Path
    doc = h.clone(h.read_doc(Path(__file__).parent / "fixtures" / "alpha" / "model.yaml"))
    tenant = h.tenant(doc)
    tenant["roles"].append({"name": "seg_deny", "access_scope": "all_rows",
                            "deny_rules": [{"role": "seg_deny", "dataset": {"parts": ["wh_a", "segments_a"]},
                                            "column": "tier", "op": "eq", "value_source": "literal",
                                            "values": ["gold"]}]})
    ext = h.ext_data(h.metric(doc, "events_a", "measure_a"))
    ext.update(desired_direction="increase", usual_change=0.2, usual_change_source="analyst", benchmarks=[
        {"name": "alpha target", "kind": "target", "source": "owner", "measure": "event_items_a.measure_c",
         "per": "month", "splits": [ALPHA_REGION]},
        {"name": "alpha limits", "kind": "threshold", "source": "owner", "per": "month", "warn": 5, "bad": 1}])
    return doc


class _NoEngine:
    """The comparison must stop before any extra statement."""
    calls = 0

    async def run(self, *a, **k):
        self.calls += 1
        from phase_b.engine.base import EngineResult
        return EngineResult([("code_1", 3)], [ALPHA_REGION, "event_items_a.measure_c"], "ok")


@pytest.mark.parametrize("use, dims, text", [(TARGET, [ALPHA_REGION], T3_TARGET), (THRESHOLD, [], T3), (USUAL, [], T3)],
                         ids=["target", "threshold", "usual_change"])
def test_a_right_on_another_table_of_the_area_stops_the_judgement(use, dims, text):
    """BEN-30 BEN-32 (lead review 02, A): every table of the area counts, for the number and for the target."""
    from phase_b.contracts.user import UserContext
    from phase_b.contracts.run import QueryRun
    doc = _alpha_doc()
    user = UserContext(tenant_id="t", user_id="u", roles=["seg_deny"], attributes={})
    ctx = SimpleNamespace(manifest=doc, user=user)
    ir = IRv1(view="view_a", measures=[ALPHA_SALES], dimensions=dims, time=month(3), benchmark=use)
    resolved = SimpleNamespace(time=SimpleNamespace(start=date(2025, 3, 1), end=date(2025, 4, 1)),
                               today=date(2025, 4, 6))
    run = QueryRun(run_id="r0", sub_question_id="q", purpose="headline_kpi", ir=ir, sql=None, params=None,
                   statements=1, rows_meta=None, shape=None, status="ok")
    sr = SimpleNamespace(run=run, rows=[{ALPHA_REGION: "code_1", ALPHA_SALES: 4}] if dims else [{ALPHA_SALES: 4}])
    engine = _NoEngine()
    got = asyncio.run(benchmarks.judge(engine, ctx, None, ir, resolved, sr))
    assert got.texts == [text] and got.table is None and engine.calls == 0, got


# ================================================================ lead review 02, B: an open period up to today
class _Spy:
    """Records the periods of the queries that the turn sends (the number, then the earlier period)."""
    def __init__(self, engine):
        self.engine, self.periods = engine, []

    async def run(self, ir, *a, **k):
        if ir.time is not None and ir.time.kind == "absolute":
            self.periods.append((ir.time.start, ir.time.end))
        return await self.engine.run(ir, *a, **k)


# "this month to date" as B6 resolves it: up to today + 1 (b6_resolve._relative_span); written as that range, so the
# open-period question of the detectors (4b) does not come first
@pytest.mark.parametrize("time, now, before", [
    (span(date(2025, 4, 1), date(2025, 4, 7)), APRIL_6, (date(2025, 3, 1), date(2025, 3, 7))),
    (span(date(2025, 4, 1), date(2025, 4, 6)), APRIL_6, (date(2025, 3, 1), date(2025, 3, 6))),
    (span(date(2025, 3, 1), date(2025, 3, 31)), datetime(2025, 3, 30, 12, tzinfo=timezone.utc),
     (date(2025, 2, 1), date(2025, 3, 1))),
], ids=["month_to_date_on_6_april", "spec_1_to_5_april", "february_is_never_passed"])
def test_an_open_period_counts_today(shop, keys, monkeypatch, time, now, before):
    """BEN-12 (lead review 02, B): a period up to today ends at today + 1, so today is in the number and the earlier
    part has as many days; it never goes past its own period."""
    world = shop(*earlier())
    spy = _Spy(world.engine)
    answered(ask(SimpleNamespace(pub=world.pub, engine=spy, pb_db=world.pb_db), keys, plan(time=time), now=now))
    assert before in spy.periods, spy.periods


# ================================================================ lead review 02, C: the number is always given
class _FailSecond:
    """The query of the number runs; the next one (target, earlier period, month before) raises."""
    def __init__(self, engine):
        self.engine, self.calls = engine, 0

    async def run(self, ir, *a, **k):
        self.calls += 1
        if self.calls > 1:
            raise RuntimeError("secret detail of the warehouse")
        return await self.engine.run(ir, *a, **k)


@pytest.mark.parametrize("key, changes, ir, value, text", [
    ("base", (), plan(dims=[REGION], use=TARGET), 1300, T3_TARGET),
    ("earlier", (bench(SALES, LAST_MONTH),), plan(), 1550, T3),
    ("usual", (usual(),), plan(time=month(2, 2024), use=USUAL), 120, T3),
], ids=["target", "earlier_period", "usual_change"])
def test_a_failing_benchmark_query_keeps_the_number(shop, keys, monkeypatch, key, changes, ir, value, text):
    """BEN-10 (lead review 02, C): the card keeps its number and shows BEN-T3; the trace holds only the class."""
    world = shop(key, *changes)
    sinks, real_sink = [], ListTraceSink

    def sink():
        sinks.append(real_sink())
        return sinks[-1]

    monkeypatch.setitem(globals(), "ListTraceSink", sink)
    seen = ask(SimpleNamespace(pub=world.pub, engine=_FailSecond(world.engine), pb_db=world.pb_db), keys, ir)
    not_judged(seen, text)
    assert seen.row(value) and "secret detail" not in seen.said
    traced = repr(sinks[0].events)
    assert "RuntimeError" in traced and "secret detail" not in traced


# ================================================================ lead review 02, D: small groups (step 3)
def _hidden_case(use, rows, engine_rows):
    from phase_b.contracts.run import QueryRun
    from phase_b.contracts.user import UserContext
    from phase_b.engine.base import EngineResult
    doc = _alpha_doc()
    user = UserContext(tenant_id="t", user_id="u", roles=["role_all"], attributes={})
    dims = [ALPHA_REGION] if rows and ALPHA_REGION in rows[0] else []
    ir = IRv1(view="view_a", measures=[ALPHA_SALES], dimensions=dims, time=month(3), benchmark=use)
    resolved = SimpleNamespace(time=SimpleNamespace(start=date(2025, 3, 1), end=date(2025, 4, 1)),
                               today=date(2025, 4, 6))
    run = QueryRun(run_id="r0", sub_question_id="q", purpose="headline_kpi", ir=ir, sql=None, params=None,
                   statements=1, rows_meta=None, shape=None, status="ok")

    class Engine:
        async def run(self, query, *a, **k):
            m = query.measures[0]
            return EngineResult(list(engine_rows), [*query.dimensions, m], "ok")

    return asyncio.run(benchmarks.judge(Engine(), SimpleNamespace(manifest=doc, user=user), None, ir, resolved,
                                        SimpleNamespace(run=run, rows=rows)))


@pytest.mark.parametrize("side", ["number", "target"])
def test_a_hidden_small_group_is_never_compared(side):
    """Step 3 + BEN-28 (lead review 02, D): no difference, percentage, judging word or fact from a hidden count, on
    either side; the other group is still compared."""
    from phase_b.engine.hidden import Fewer
    few = Fewer("fewer than 5")
    rows = [{ALPHA_REGION: "code_1", ALPHA_SALES: few if side == "number" else 7},
            {ALPHA_REGION: "code_2", ALPHA_SALES: 9}]
    targets = [("code_1", 6 if side == "number" else few), ("code_2", 8)]
    got = _hidden_case(TARGET, rows, targets)
    by = {r[0]: r for r in got.table.data.rows}
    assert by["code_1"][3:] == [None, None, None], by["code_1"]
    assert by["code_2"][3:5] == [1, 0.125] and "above" in by["code_2"][5]
    assert not any("code_1" in f for f in got.facts), got.facts


@pytest.mark.parametrize("use", [THRESHOLD, USUAL], ids=["threshold", "usual_change"])
def test_a_hidden_single_number_is_not_judged(use):
    from phase_b.engine.hidden import Fewer
    got = _hidden_case(use, [{ALPHA_SALES: Fewer("fewer than 5")}], [(3,)])
    assert got.texts == [T3] and not any(w in " ".join(got.facts) for w in ("limit", "usual monthly change"))
