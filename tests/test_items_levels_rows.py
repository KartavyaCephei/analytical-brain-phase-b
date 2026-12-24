"""Onboarding items, one level down with real rows (spec block C, section 3: LEV-29, LEV-30, LEV-31). Companies "shop"
(a copy with the list region -> customer) and "bank", a real Cube process and test database, a recorded planner and
writer. Expected rows are written by hand from the spec and the fixture rows. Synthetic data only."""
from __future__ import annotations

import asyncio
import dataclasses
from contextlib import contextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from phase_b import config
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.db import connect
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b0_auth, turn
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.flow.steps import ListTraceSink
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from tests.fixtures import world4a as w4
from tests.fixtures.companies import load_company, warehouse
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.world4e_narrate import SeqLLM
from tests.step3b_common import engine_for
from tests.test_step4c_turn_e2e import AUD, ISS, FakeDistinct, script, sq

pytest_plugins = ("tests.test_step4c_turn_e2e",)

NOW = datetime(2025, 4, 6, 12, tzinfo=timezone.utc)
MARCH = TimeRange(kind="absolute", start=date(2025, 3, 1), end=date(2025, 4, 1))
REGION, CUSTOMER = "shop_orders2.region", "shop_orders2.customer_ref"
CUSTOMERS, SALES = "shop_orders2.customer_count", "shop_orders2.order_value_total"
B_REGION, B_STATE, B_CITY = "bank_locations.region", "bank_locations.state", "bank_locations.city"
OVERDUE = "bank_locations.overdue_amount_total"


def shop_doc() -> dict:
    """The shop items model plus the list (region, customer) of LEV-29."""
    doc = load_company("shop", None, items=True).model
    doc["nonportable_extensions"][0]["data"]["levels"] = [
        {"name": "shop_customers", "kind": "geography", "members": [REGION, CUSTOMER]}]
    return doc


@contextmanager
def published(company: str, doc: dict, pb_db: str):
    with warehouse(company, config.ADMIN_DSN) as dsn:
        proc = CubeProcess(dsn).start()
        engine, runner = engine_for(proc, dsn, pb_db)
        try:
            pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, doc, index=True)
            engine.register(pub.tenant, pub.version, pub.manifest)
            yield SimpleNamespace(pub=pub, engine=engine, pb_db=pb_db)
        finally:
            runner.close()
            proc.stop()


@pytest.fixture(scope="module")
def shop(pb_db):
    with published("shop", shop_doc(), pb_db) as world:
        yield world


@pytest.fixture(scope="module")
def bank(pb_db):
    with published("bank", load_company("bank", None, items=True).model, pb_db) as world:
        yield world


class Conversation:
    """Turns of one session on the real steps and the real session store. `runs`: (IR, rows) of every shaped run; `shaped`: what B10 made of it."""

    def __init__(self, world, keys, role):
        self.world, self.session_id, self.runs, self.shaped = world, str(uuid4()), [], []
        self.token = b0_auth.mint_test_token(private_key=keys.priv, tenant_id=world.pub.tenant, user_id="user_1",
                                             roles=[role], audience=AUD, issuer=ISS)
        self.pub_key = keys.pub

    def ask(self, question: str, reply: dict):
        world, runs, shaped = self.world, self.runs, self.shaped
        store = lambda: connect.connect_app(world.pb_db)                               # noqa: E731
        steps = real_steps(engine=world.engine, llm=SeqLLM([{"narrative": "Done.", "headline": ""}]),
                           store_connect=store)
        inner = steps["shape"]

        class Spy:
            async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
                runs.append((run.ir, [dict(zip(columns, r)) for r in rows]))
                shaped.append(await inner.shape(ctx, gctx, run, rows, columns, resolved))
                return shaped[-1]

        deps = turn.TurnDeps(
            public_key=self.pub_key, store_connect=store, engine=world.engine, llm=RecordedLLM(reply),
            embed_fn=fake_embed, live_for=lambda ctx, gctx: StubLiveLookup(),
            distinct_for=lambda ctx, gctx: FakeDistinct([]), answer=AnswerBuilder(now=lambda: NOW),
            session=SessionStoreImpl(store, now=lambda: NOW), trace=ListTraceSink(), now=lambda: NOW,
            **{**steps, "shape": Spy()})
        response = asyncio.run(turn.run_turn(self.token, question, self.session_id, deps=deps))
        (card,) = response.answers
        assert (card.status, card.not_covered_detail) == ("ok", None), (card.status, card.narrative_notice)
        return card

    def start(self, question: str, ir: IRv1):
        return self.ask(question, script(sq(1, plans=[ir], span=question)))

    def follow(self, question: str, *edits):
        return self.ask(question, {"tool_calls": [], "output": {
            "sub_questions": [], "overflow_clauses": [], "follow_up": {"edits": list(edits)}}})

    def last(self, *members) -> list[tuple]:
        """The rows of the last run, sorted; labels as they are, numbers as int."""
        _, rows = self.runs[-1]
        return sorted(tuple(v if isinstance(v := r[m], str) else int(v) for m in members) for r in rows)


LEVEL_DOWN = {"op": "level_down"}


def fix(member: str, value: str) -> dict:
    return {"op": "replace_filter", "filter": {"member": member, "op": "eq", "values": [value]}}


def shop_plan(measure: str) -> IRv1:
    return IRv1(view="shopping", measures=[measure], dimensions=[REGION], time=MARCH)


BEFORE = [("North", 4), ("South", 2)]
AFTER = [("North", "A1", 1), ("North", "B2", 1), ("North", "D4", 1), ("North", "E5", 1),
         ("South", "A1", 1), ("South", "C3", 1)]


def test_lev29_rows_before_and_after_one_level_down(shop, keys):
    """LEV-29: the distinct count by region, then by region and customer."""
    talk = Conversation(shop, keys, "store_owner")
    talk.start("customers by region in March 2025", shop_plan(CUSTOMERS))
    assert talk.last(REGION, CUSTOMERS) == BEFORE
    talk.follow("one level down", LEVEL_DOWN)
    assert talk.runs[-1][0].dimensions == [REGION, CUSTOMER]
    assert talk.last(REGION, CUSTOMER, CUSTOMERS) == AFTER


def test_lev29_total_is_from_the_total_query_not_a_sum(shop, keys, monkeypatch):
    """LEV-29: total 5 before and after (the rows add up to 6). A row limit of 2 cuts both results, so that the total
    query of the engine runs; the one row that is left does not add up to 5."""
    from phase_b.engine.cube import engine as engine_module
    from phase_b.gateway import gateway as gateway_module
    small = dataclasses.replace(config.LIMITS, gateway_row_limit=2)
    monkeypatch.setattr(engine_module, "LIMITS", small)
    monkeypatch.setattr(gateway_module, "LIMITS", small)
    talk = Conversation(shop, keys, "store_owner")
    talk.start("customers by region in March 2025", shop_plan(CUSTOMERS))
    talk.follow("one level down", LEVEL_DOWN)
    assert len(talk.shaped) == 2
    for made in talk.shaped:
        assert len(made.rows) == 1 and made.run.rows_meta.truncated
        assert made.run.rows_meta.grand_total == {CUSTOMERS: 5}
        assert [a.purpose for a in made.aux_runs] == ["grand_total"]


def test_lev30_one_value_under_two_upper_values_stays_two_rows(shop, keys):
    """LEV-30: customer A1 ordered in North (200) and in South (150): two rows, the region stays in the grouping."""
    talk = Conversation(shop, keys, "store_owner")
    talk.start("order value by region in March 2025", shop_plan(SALES))
    talk.follow("one level down", LEVEL_DOWN)
    assert talk.runs[-1][0].dimensions == [REGION, CUSTOMER]
    assert [r for r in talk.last(REGION, CUSTOMER, SALES) if r[1] == "A1"] == [("North", "A1", 200),
                                                                               ("South", "A1", 150)]


def test_lev30_springfield_in_two_states_stays_two_rows(bank, keys):
    """LEV-28, LEV-30: two levels down from region; Springfield is in S1 and in S2."""
    talk = Conversation(bank, keys, "treasury")
    talk.start("overdue amount by region", IRv1(view="arrears", measures=[OVERDUE], dimensions=[B_REGION]))
    talk.follow("one level down", LEVEL_DOWN)
    talk.follow("one level down", LEVEL_DOWN)
    assert talk.last(B_REGION, B_STATE, B_CITY, OVERDUE) == [
        ("Bergland", "S3", "Hilltop", 300), ("Seeland", "S1", "Rivertown", 500),
        ("Seeland", "S1", "Springfield", 1000), ("Seeland", "S2", "Springfield", 2000)]


def test_lev30_a_fixed_upper_level_leaves_the_grouping_and_the_card_shows_the_filter(shop, keys):
    """LEV-30: region fixed to North: grouped by customer only."""
    talk = Conversation(shop, keys, "store_owner")
    talk.start("order value by region in March 2025", shop_plan(SALES))
    card = talk.follow("one level down in North", fix(REGION, "North"), LEVEL_DOWN)
    assert talk.runs[-1][0].dimensions == [CUSTOMER]
    assert talk.last(CUSTOMER, SALES) == [("A1", 200), ("B2", 600), ("D4", 250), ("E5", 250)]
    shown = card.how_made.filters_applied
    assert any("Region" in t and "North" in t for t in shown), shown


def test_lev31_go_deeper_in_a_value_from_question_to_answer(bank, keys):
    """LEV-31, the row of the test table: "overdue amount by region", then "go deeper in Seeland"."""
    talk = Conversation(bank, keys, "treasury")
    talk.start("overdue amount by region", IRv1(view="arrears", measures=[OVERDUE], dimensions=[B_REGION]))
    assert talk.last(B_REGION, OVERDUE) == [("Bergland", 300), ("Seeland", 3500)]
    card = talk.follow("go deeper in Seeland", fix(B_REGION, "Seeland"), LEVEL_DOWN)
    assert talk.runs[-1][0].dimensions == [B_STATE]
    assert talk.last(B_STATE, OVERDUE) == [("S1", 1500), ("S2", 2000)]
    visuals = [*card.kpi_cards, *card.charts, *card.tables, *card.overflow_tables]
    cells = [c for v in visuals if v.data for row in v.data.rows for c in row]
    assert {"S1", "S2"} <= set(cells) and "Bergland" not in cells, cells
