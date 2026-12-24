"""Task T2: the release conversation from start to end (spec block D, D.5; REL-1 to REL-5), company "shop".

The four turns of tests/fixtures/companies/shop/conversation.yaml run one after the other in ONE session through
`run_turn`: real steps, real session store and answer builder, a real Cube process and test database, the real
capability gates. Only the planner and the writer are recorded. A follow-up sends its one edit and nothing else, so
period, filters and rule must come from the session (REL-4). Turn 4 is a fresh plan; with a recorded planner it shows
that code carries nothing over, not that a planner reads the question as a fresh one.

Expected numbers are written by hand from conversation.sql and the rows of data.py. Synthetic data only."""
from __future__ import annotations

import asyncio
import dataclasses
import re
from datetime import date

import pytest

from phase_b import config
from phase_b.contracts.ir import BenchmarkUse, Filter, IRv1, RuleUse
from phase_b.db import connect
from phase_b.flow import turn
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.flow.steps import ListTraceSink
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from tests.fixtures import helpers as h
from tests.fixtures.companies import ROOT
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.world4e_narrate import SeqLLM
from tests.test_items_benchmarks import MARCH, T3_TARGET, Seen, shop_doc
from tests.test_items_levels_rows import NOW, Conversation, published
from tests.test_step4c_turn_e2e import FakeDistinct, script, sq

pytest_plugins = ("tests.test_step4c_turn_e2e",)

S = "shop_orders2."
CUSTOMERS, DELIVERIES = S + "customer_count", S + "delivery_count"
REGION, STATUS = S + "region", S + "status_code"
CANCELLED = [Filter(member=STATUS, op="eq", values=["Cancelled"])]
ACTIVE = [RuleUse(name="active customers")]
RULE_TEXT = "active customers: at least 2"
TARGET_NAME = "cancelled active customers target"
FIRST = IRv1(view="shopping", measures=[CUSTOMERS], time=MARCH, rules=ACTIVE, filters=CANCELLED)
FRESH = IRv1(view="shopping", measures=[DELIVERIES], time=MARCH)          # no time_dim: code must take the delivery date

EXPECTED = {t["turn"]: t for t in h.read_doc(ROOT / "shop" / "conversation.yaml")["conversation"]}
Q1, Q2, Q3, Q4 = (EXPECTED[n]["question"] for n in (1, 2, 3, 4))

# Turn 1 as conversation.yaml words it, and the same request without the word "orders". The second wording exists only
# so that the turns 2 to 4 are still checked while the first one is asked back ("Which measure do you mean?").
FIRST_WORDS = pytest.mark.parametrize("first_question", [Q1, "How many active customers had a cancellation in March 2025?"],
                                      ids=["as_in_conversation_yaml", "without_the_word_orders"])

BY_REGION = {"op": "set_grouping", "dimensions": [REGION]}
BELOW_TARGET = {"op": "set_benchmark", "benchmark": BenchmarkUse(asked="target").model_dump(mode="json")}


@pytest.fixture(scope="module")
def world(pb_db):
    """model_items.yaml with the shared region id of the targets and the role north_clerk; the company rows only."""
    with published("shop", shop_doc(), pb_db) as made:
        yield made


class Talk(Conversation):
    """The session of `Conversation`; a turn gives back the card and all that stands on it or reaches the writer."""

    def ask(self, question: str, reply: dict) -> Seen:
        world, runs = self.world, self.runs
        store = lambda: connect.connect_app(world.pb_db)                                      # noqa: E731
        writer = SeqLLM([{"narrative": "Done.", "headline": ""}])
        steps = real_steps(engine=world.engine, llm=writer, store_connect=store)
        inner = steps["shape"]

        class Spy:
            async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
                runs.append((run.ir, [dict(zip(columns, r)) for r in rows]))
                made = await inner.shape(ctx, gctx, run, rows, columns, resolved)
                self_shaped.append(made)
                return made

        self_shaped = self.shaped
        deps = turn.TurnDeps(
            public_key=self.pub_key, store_connect=store, engine=world.engine, llm=RecordedLLM(reply),
            embed_fn=fake_embed, live_for=lambda ctx, gctx: StubLiveLookup(),
            distinct_for=lambda ctx, gctx: FakeDistinct([]), answer=AnswerBuilder(now=lambda: NOW),
            session=SessionStoreImpl(store, now=lambda: NOW), trace=ListTraceSink(), now=lambda: NOW,
            **{**steps, "shape": Spy()})
        seen = Seen(asyncio.run(turn.run_turn(self.token, question, self.session_id, deps=deps)), writer)
        assert (seen.card.status, seen.card.not_covered_detail) == ("ok", None), \
            (seen.card.status, seen.card.clarify_question, [o.label for o in seen.card.clarify_options],
             seen.card.not_covered_detail, seen.card.narrative_notice)
        return seen

    def turn(self, step) -> tuple[Seen, IRv1, list[dict]]:
        """One turn; the IR and the rows of the one run of the question's own measure in this turn."""
        before = len(self.runs)
        seen = step()
        (run,) = [r for r in self.runs[before:] if r[0].measures[0] in (CUSTOMERS, DELIVERIES)]
        return seen, run[0], run[1]


def table(rows: list[dict], *members: str) -> list[tuple]:
    return sorted(tuple(v if isinstance(v := r[m], str) else int(v) for m in members) for r in rows)


def assert_march(ir: IRv1, seen: Seen) -> None:
    assert (ir.time.start, ir.time.end) == (date(2025, 3, 1), date(2025, 4, 1)), ir.time
    assert seen.card.how_made.date_ranges, seen.card.how_made
    shown = " ".join([*seen.card.how_made.date_ranges, seen.card.scope_line or "", *seen.card.scope_chips])
    assert re.search(r"Mar(ch)?\b.*2025|2025-03|2025, 3, 1", shown), shown


def assert_cancelled_active(ir: IRv1, seen: Seen) -> None:
    """Period, filters and rule of turns 1 to 3 (REL-4), in the plan that ran and on the card."""
    assert_march(ir, seen)
    assert ir.filters == CANCELLED, ir.filters
    assert [(r.name, r.keep) for r in ir.rules] == [("active customers", "yes")], ir.rules
    assert any("Order status" in t and "Cancelled" in t for t in seen.card.how_made.filters_applied), \
        seen.card.how_made.filters_applied
    assert RULE_TEXT in seen.text, seen.text


def assert_no_comparison_asked(ir: IRv1, seen: Seen) -> None:
    assert ir.benchmark is None and seen.card.benchmark is None, (ir.benchmark, seen.card.benchmark)
    assert TARGET_NAME not in seen.said, seen.said


@FIRST_WORDS
def test_the_release_conversation_in_one_session(world, keys, first_question):
    """REL-1 REL-2 REL-3 REL-4 REL-5, D.5. Wrong builds on these rows (conversation.sql and data.py):
    turn 1: filter before the rule 1, no rule 3. Turn 2: rule per region North 1 and no South, only code C no South.
    Turn 3: North 2 of 3 is below, South 1 of 1 is equal, not below. Turn 4: order date 8, rule kept 5 (A1 2, B2 2,
    E5 delivered in March 1: orders 101 102 103 104 110), "cancelled" kept 3 (101 102 105), both kept 2 (101 102)."""
    talk = Talk(world, keys, "store_owner")

    seen, ir, rows = talk.turn(lambda: talk.start(first_question, FIRST))
    assert table(rows, CUSTOMERS) == [(2,)], rows                                              # A1, E5
    assert seen.row(2) and not seen.row(1) and not seen.row(3), seen.rows
    assert ir.dimensions == [], ir.dimensions
    assert_cancelled_active(ir, seen)
    assert_no_comparison_asked(ir, seen)

    seen, ir, rows = talk.turn(lambda: talk.follow(Q2, BY_REGION))
    assert table(rows, REGION, CUSTOMERS) == [("North", 2), ("South", 1)], rows
    assert seen.row("North", 2) and seen.row("South", 1) and not seen.row(3), seen.rows
    assert ir.dimensions == [REGION] and ir.measures == [CUSTOMERS], ir
    assert_cancelled_active(ir, seen)
    assert_no_comparison_asked(ir, seen)
    assert not any(3 == c for row in seen.rows for c in row), seen.rows             # never the added regions

    seen, ir, rows = talk.turn(lambda: talk.follow(Q3, BELOW_TARGET))
    assert table(rows, REGION, CUSTOMERS) == [("North", 2), ("South", 1)], rows
    assert seen.row("North", 2, 3) and seen.row("South", 1, 1), seen.rows
    assert ir.dimensions == [REGION] and ir.benchmark == BenchmarkUse(asked="target"), ir
    assert_cancelled_active(ir, seen)
    note = seen.card.benchmark
    assert note is not None and (note.status, note.name) == ("compared", TARGET_NAME), note
    assert f'Compared with "{TARGET_NAME}" (approved by: commercial).' in seen.text, seen.text
    by_region = {region: " ".join(str(v) for row in seen.rows if region in row for v in row)     # the judged table
                 for region in ("North", "South")}
    assert "below" in by_region["North"] and "equal to" not in by_region["North"], seen.rows
    assert "equal to" in by_region["South"] and "below" not in by_region["South"], seen.rows
    assert not re.search(r"better than|worse than", seen.text), seen.text          # no direction on this measure
    assert T3_TARGET not in seen.text

    seen, ir, rows = talk.turn(lambda: talk.start(Q4, FRESH))
    assert table(rows, DELIVERIES) == [(7,)], rows                  # 101 102 103 104 105 106 110, by delivery date
    assert seen.row(7) and not any(seen.row(n) for n in (8, 5, 3, 2)), seen.rows
    assert (ir.dimensions, ir.filters, ir.rules) == ([], [], []), ir
    assert_march(ir, seen)
    assert_no_comparison_asked(ir, seen)
    assert seen.card.how_made.filters_applied == [], seen.card.how_made.filters_applied
    assert seen.card.rules == [] and RULE_TEXT not in seen.said and "Cancelled" not in seen.text, seen.text


@FIRST_WORDS
def test_the_total_by_region_is_two_and_not_the_sum_of_the_regions(world, keys, monkeypatch, first_question):
    """REL-2, D.5 turn 2. An answer that is not cut has no total. So the turns 1 and 2 run again with a row limit of 2,
    which cuts the two regions, and the total query of the engine runs: A1 and E5 are 2; North 2 + South 1 is 3."""
    from phase_b.engine.cube import engine as engine_module
    from phase_b.gateway import gateway as gateway_module
    small = dataclasses.replace(config.LIMITS, gateway_row_limit=2)
    monkeypatch.setattr(engine_module, "LIMITS", small)
    monkeypatch.setattr(gateway_module, "LIMITS", small)
    talk = Talk(world, keys, "store_owner")
    talk.start(first_question, FIRST)
    talk.follow(Q2, BY_REGION)
    made = talk.shaped[-1]
    assert made.run.rows_meta.truncated, made.run.rows_meta
    assert made.run.rows_meta.grand_total == {CUSTOMERS: EXPECTED[2]["expected_total"]} == {CUSTOMERS: 2}


@FIRST_WORDS
def test_the_release_conversation_for_a_user_of_the_north_only(world, keys, first_question):
    """REL-1 REL-4 REL-5, RUL-4, BEN-31, BEN-33. Role north_clerk: rows of shop_orders2 and shop_targets of North only.

    Expected rows by hand from data.py. North orders dated or delivered in March 2025:
        101 A1 C  ordered 03-05 delivered 03-08     103 B2 D  03-03 / 03-05     104 B2 D  03-10 / 03-12
        106 D4 D  03-15 / 03-18                     109 E5 C  03-29 / 04-01     110 E5 D  03-22 / 03-25
    Turn 1: active by order date with North rows only (at least 2 orders): B2, E5 (A1 has one, its other order is in
            the South). With a cancelled order: E5. So 1. (2 = the rule saw hidden rows, or the rule was left out.)
    Turn 2: North 1. No South row.
    Turn 3: North 1. The rule was calculated from a part of the rows, so nothing is compared (BEN-31): no target 3.
    Turn 4: delivered in March: 101, 103, 104, 106, 110 = 5. (Order date 6, rule kept 3, cancelled kept 1, both 0.)"""
    talk = Talk(world, keys, "north_clerk")

    def north_only(seen: Seen) -> None:
        assert "South" not in seen.said, seen.said

    seen, ir, rows = talk.turn(lambda: talk.start(first_question, FIRST))
    assert table(rows, CUSTOMERS) == [(1,)], rows
    assert seen.row(1) and not seen.row(2), seen.rows
    assert_cancelled_active(ir, seen)
    assert_no_comparison_asked(ir, seen)
    north_only(seen)

    seen, ir, rows = talk.turn(lambda: talk.follow(Q2, BY_REGION))
    assert table(rows, REGION, CUSTOMERS) == [("North", 1)], rows
    assert seen.row(1) and not seen.row(2), seen.rows
    assert ir.dimensions == [REGION], ir
    assert_cancelled_active(ir, seen)
    assert_no_comparison_asked(ir, seen)
    north_only(seen)

    seen, ir, rows = talk.turn(lambda: talk.follow(Q3, BELOW_TARGET))
    assert table(rows, REGION, CUSTOMERS) == [("North", 1)], rows
    assert seen.row(1) and not seen.row(3), seen.rows                        # no target value
    assert ir.benchmark == BenchmarkUse(asked="target"), ir
    assert_cancelled_active(ir, seen)
    note = seen.card.benchmark
    assert (note.status, note.name, note.rows, note.target_text, note.words) == ("no_match", None, [], None, T3_TARGET), note
    assert TARGET_NAME not in seen.said, seen.said
    assert not re.search(r"(?i)\b(rights?|access|permission)\b", seen.text), seen.text
    north_only(seen)

    seen, ir, rows = talk.turn(lambda: talk.start(Q4, FRESH))
    assert table(rows, DELIVERIES) == [(5,)], rows
    assert seen.row(5) and not any(seen.row(n) for n in (6, 3, 1)), seen.rows
    assert (ir.dimensions, ir.filters, ir.rules) == ([], [], []), ir
    assert_march(ir, seen)
    assert_no_comparison_asked(ir, seen)
    assert seen.card.how_made.filters_applied == [] and seen.card.rules == [], seen.card.how_made.filters_applied
    assert RULE_TEXT not in seen.said and "Cancelled" not in seen.text, seen.text
    north_only(seen)
