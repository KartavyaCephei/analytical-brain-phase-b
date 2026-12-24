"""Onboarding items, block C, step 5: the date of a number (item 17), SRP-40 to SRP-52. Spec table 1.6. Company shop
with model_items.yaml: `order_count` is dated by the order date (also the default of the area), `delivery_count` by the
delivery date. The refusals and the plans that B6 makes are read at the card pipeline of turn.py, with no database and
no query. The numbers run through whole turns on a Cube and are written by hand from data.py. No live model."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, Share, TimeRange
from phase_b.contracts.plan import CombineRequest, PlanOutput
from phase_b.engine import capabilities as cap
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b7_gates, dates, followup, plan_build, turn
from phase_b.flow import b7_validate as b7
from phase_b.flow import disclosures as D
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4b_validate as w
from tests.fixtures.companies import load_company, warehouse
from tests.step3b_common import engine_for
from tests.test_step4c_turn_e2e import Harness, sq
from tests.test_v11_followup import Conversation

pytest_plugins = ("tests.test_step4c_turn_e2e",)

ORDERS, DELIVERIES = "shop_orders2.order_count", "shop_orders2.delivery_count"
VALUE = "shop_orders2.order_value_total"
ORDER_DATE, DELIVERY_DATE = "shop_orders2.order_date", "shop_orders2.delivery_date"
REGION = "shop_orders2.region"
ROLE_X = "role_items"
CODE = "declared_date_not_supported"
SPLIT_TEXT = ("Orders and Deliveries use different dates and cannot be calculated together in this way. "
              "Please ask for them separately.")
OWN_DATE_TEXT = "Deliveries has its own date, Delivery date. A calculation by that date is not supported yet."
NOW = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)


def month(n: int, time_dim: str | None = None) -> TimeRange:
    return TimeRange(kind="absolute", start=date(2025, n, 1), end=date(2025, n + 1, 1), time_dim=time_dim)


MARCH, APRIL = month(3), month(4)
ALL_TIME = TimeRange(kind="all_time")


def ir(*measures: str, **kw) -> IRv1:
    return IRv1(**{"view": "shopping", "measures": list(measures), "time": APRIL, **kw})


def shop_model() -> dict:
    return load_company("shop", None, items=True).model


@pytest.fixture(scope="module")
def shop_doc() -> dict:
    return shop_model()


@pytest.fixture
def doc(shop_doc) -> dict:
    return deepcopy(shop_doc)


def block(doc: dict, *members: str) -> str:
    h.tenant(doc)["roles"].append({"name": ROLE_X, "access_scope": "all_rows", "column_blocks": list(members)})
    return ROLE_X


# ================================================================ the card pipeline, without a database
@pytest.fixture
def pipeline(monkeypatch):
    """One card through dates.split, B6 and B7 of turn.py. What would run is caught: (card, ran or None, audit rows)."""
    audit: list = []
    caught: list = []
    monkeypatch.setattr(b7, "connect", SimpleNamespace(tenant_scope=lambda *a: nullcontext()))       # b7 only
    monkeypatch.setattr(b7.security_audit, "write_event", lambda *a: audit.append(a))

    async def run_plans(t, card, irs, resolved, **kw):
        caught.append(SimpleNamespace(sq=card, irs=irs, resolved=resolved))
        return turn._status_card(card, "ok"), []

    async def why_card(t, card, base, today):
        caught.append(SimpleNamespace(sq=card, irs=[base], resolved=[]))
        return turn._status_card(card, "ok"), []

    monkeypatch.setattr(turn, "_run_plans", run_plans)
    monkeypatch.setattr(turn, "_why_card", why_card)

    def run(doc: dict, *plans: IRv1, role: str = "store_owner", route: str = "data", **kw):
        card = sq(1, route, plans=plans, span="how many", **kw)
        [card] = plan_build.build(PlanOutput(sub_questions=[card]), policy.get_model(doc)).sub_questions

        async def db(fn, *args, **kwargs):
            return fn(None, *args, **kwargs)

        async def span(*args, **kwargs):
            pass

        ctx = w.ctx_of(doc, role)
        fake = SimpleNamespace(ctx=ctx, reruns={}, turn_id="turn_dates", question="how many", spans=("how many",), now=NOW,
                               db=db, span=span, live=None, choice_notes={}, bases={})
        caught.clear()
        answer, _ = asyncio.run(turn._card_pipeline(fake, card, detect=False))
        return answer, (caught[0] if caught else None), audit

    return run


def dated(info, ran) -> list[tuple[list[str], set[str]]]:
    """(measures, the date columns of every period) of each plan that would run."""
    return [(list(i.measures), b7_gates._dates_used(info, i)) for i in ran.irs]


def notes_of(resolved) -> list[str]:
    found = getattr(resolved, "date_notes", None)
    assert found is not None, "SRP-43: ResolvedIR.date_notes is missing"
    return list(found)


def the_plan(pipeline, doc, *plans, **kw):
    card, ran, _ = pipeline(doc, *plans, **kw)
    assert ran is not None, (card.status, card.not_covered_detail, card.narrative_notice)
    return ran


def refused(pipeline, doc, *plans, **kw) -> tuple[str, str]:
    card, ran, audit = pipeline(doc, *plans, **kw)
    assert ran is None and audit == [], ran
    assert (card.status, card.not_covered_reason, card.not_covered_detail) == \
        ("not_covered", "deferred_feature", f"deferred_feature:{CODE}"), card
    return card.not_covered_detail, card.narrative_notice


def test_the_date_of_a_measure_is_built():
    """SRP-49: only the features that are built are declared as built."""
    assert cap.DECLARATIONS == {"measure.date": None, "calculated_rules": None,
                                "dimension.dirty_value_map": "value_meaning_not_supported",
                                "measure.benchmarks": None}             # step 9 is built


@pytest.mark.parametrize("case", ["period", "default_period", "all_time_with_grain", "previous_period",
                                  "arbitrary_periods"])
def test_b6_dates_every_period_by_the_date_of_the_measure(pipeline, doc, case):
    """SRP-40."""
    plans = {
        "period": {},
        "default_period": {"time": None},
        "all_time_with_grain": {"time": ALL_TIME, "time_grain": "month"},
        "previous_period": {"compare": Compare(kind="previous_period")},
        "arbitrary_periods": {"compare": Compare(kind="arbitrary_periods", period_a=APRIL, period_b=MARCH)},
    }
    if case == "default_period":
        next(v for v in h.views(doc) if v["name"] == "shopping")["ext"]["default_time_range"] = \
            {"kind": "relative", "unit": "month", "n": 1, "anchor": "completed"}
    ran = the_plan(pipeline, doc, ir(DELIVERIES, **plans[case]))
    assert ran.irs[0].time.time_dim == DELIVERY_DATE
    assert dated(policy.get_model(doc), ran) == [([DELIVERIES], {DELIVERY_DATE})]


def test_a_date_filter_on_the_date_of_the_measure_is_its_period(pipeline, doc):
    """SRP-40: dates_of_filters reads the declared date as the main date."""
    since = Filter(member=DELIVERY_DATE, op="gte", values=["2025-04-01"])
    ran = the_plan(pipeline, doc, ir(DELIVERIES, time=None, filters=[since]))
    assert ran.resolved[0].time.source == "date_filter" and ran.irs[0].time.time_dim == DELIVERY_DATE


def test_the_area_default_set_by_the_planner_is_not_asked(pipeline, doc):
    """SRP-41 SRP-43 REL-5."""
    ran = the_plan(pipeline, doc, ir(DELIVERIES, time=month(4, ORDER_DATE)))
    assert ran.irs[0].time.time_dim == DELIVERY_DATE
    assert notes_of(ran.resolved[0]) == ["Deliveries is dated by Delivery date."]


@pytest.mark.parametrize("case", ["rank", "no_rank", "filtered"])
def test_all_time_without_grain_or_comparison_is_not_split(pipeline, doc, case):
    """SRP-41 (guard): no date matters, so both measures stay in one plan."""
    plans = {"rank": {"dimensions": [REGION], "rank": Rank(by=ORDERS, n=1)}, "no_rank": {},
             "filtered": {"filters": [Filter(member=REGION, op="is_not_null")]}}
    ran = the_plan(pipeline, doc, ir(ORDERS, DELIVERIES, time=ALL_TIME, **plans[case]))
    assert [i.measures for i in ran.irs] == [[ORDERS, DELIVERIES]]


@pytest.mark.parametrize("measures, sentences", [
    ([ORDERS], ["Orders is normally dated by Order date. As asked, Delivery date was used."]),
    ([ORDERS, VALUE], ["Orders is normally dated by Order date. As asked, Delivery date was used.",
                       "Order value is normally dated by Order date. As asked, Delivery date was used."]),
], ids=["one_measure", "used_for_all"])
def test_a_date_that_the_user_asked_is_used_and_disclosed(pipeline, doc, measures, sentences):
    """SRP-42."""
    ran = the_plan(pipeline, doc, ir(*measures, time=month(4, DELIVERY_DATE)))
    assert dated(policy.get_model(doc), ran) == [(measures, {DELIVERY_DATE})]
    found = notes_of(ran.resolved[0])
    assert all(s in found for s in sentences), found


def test_the_date_of_another_measure_of_the_plan_is_not_asked(pipeline, doc):
    """SRP-42 SRP-44: each measure keeps its own date."""
    ran = the_plan(pipeline, doc, ir(ORDERS, DELIVERIES, time=month(4, DELIVERY_DATE)))
    assert dated(policy.get_model(doc), ran) == [([ORDERS], {ORDER_DATE}), ([DELIVERIES], {DELIVERY_DATE})]
    assert not any("As asked" in s for r in ran.resolved for s in notes_of(r))


@pytest.mark.parametrize("time, sentences", [
    (APRIL, ["Deliveries is dated by Delivery date."]), (ALL_TIME, []),
], ids=["period", "no_period"])
def test_a_card_with_a_declared_date_and_a_period_says_it(pipeline, doc, time, sentences):
    """SRP-43."""
    ran = the_plan(pipeline, doc, ir(DELIVERIES, time=time))
    assert notes_of(ran.resolved[0]) == sentences


@pytest.mark.parametrize("measures, expected", [
    ([ORDERS, DELIVERIES], [[ORDERS], [DELIVERIES]]),
    ([DELIVERIES, ORDERS], [[DELIVERIES], [ORDERS]]),
    ([ORDERS, DELIVERIES, VALUE], [[ORDERS, VALUE], [DELIVERIES]]),
], ids=["orders_first", "deliveries_first", "two_of_one_date"])
def test_one_plan_for_each_date(pipeline, doc, measures, expected):
    """SRP-44: in the order of the first measure of each date; everything else is copied."""
    keep = {"dimensions": [REGION], "filters": [Filter(member=REGION, op="is_not_null")], "time_grain": "week",
            "compare": None}
    ran = the_plan(pipeline, doc, ir(*measures, **keep))
    assert [i.measures for i in ran.irs] == expected
    for plan in ran.irs:
        assert (plan.view, plan.dimensions, plan.filters, plan.time_grain) == \
            ("shopping", [REGION], keep["filters"], "week")
        assert (plan.time.start, plan.time.end) == (APRIL.start, APRIL.end)
    assert ran.sq.purposes == plan_build.purposes_for(ran.sq.query_plans, None)
    assert (ran.sq.combine, ran.sq.plan_names, ran.sq.combine_request) == (None, [], None)


def test_the_comparison_is_copied_to_each_date(pipeline, doc):
    """SRP-44 SRP-40."""
    ran = the_plan(pipeline, doc, ir(ORDERS, DELIVERIES, compare=Compare(kind="previous_period")))
    assert [i.compare.kind for i in ran.irs] == ["previous_period", "previous_period"]
    assert dated(policy.get_model(doc), ran) == [([ORDERS], {ORDER_DATE}), ([DELIVERIES], {DELIVERY_DATE})]


NAMES_OF_A_SPLIT = {
    "rank": {"dimensions": [REGION], "rank": Rank(by=ORDERS, n=1)},
    "share": {"dimensions": [REGION], "share": Share(measure=ORDERS, by=REGION)},
    "having": {"dimensions": [REGION], "having": [Having(measure=ORDERS, op="gt", values=[1])]},
    "order_with_limit": {"dimensions": [REGION], "order_by": [(ORDERS, "desc")], "limit": 1},
}


@pytest.mark.parametrize("case", NAMES_OF_A_SPLIT)
def test_a_plan_that_cannot_be_split_is_refused(pipeline, doc, case):
    """SRP-45."""
    _, text = refused(pipeline, doc, ir(ORDERS, DELIVERIES, **NAMES_OF_A_SPLIT[case]))
    assert text == SPLIT_TEXT


def test_a_measure_that_is_only_ranked_by_counts_as_used(pipeline, doc):
    """SRP-45 SRP-40: the used measures are not only the selected ones."""
    _, text = refused(pipeline, doc, ir(DELIVERIES, dimensions=[REGION], rank=Rank(by=ORDERS, n=1)))
    assert text == SPLIT_TEXT.replace("Orders and Deliveries", "Deliveries and Orders")     # selected first


@pytest.mark.parametrize("case", ["combine", "too_many_plans"])
def test_a_card_that_cannot_take_the_split_is_refused(pipeline, doc, case):
    """SRP-45."""
    if case == "combine":
        plans = [ir(ORDERS, DELIVERIES), ir(ORDERS, time=MARCH)]
        kw = {"plan_names": ["april", "march"],
              "combine_request": CombineRequest(sides=["april", "march"], baseline="march")}
    else:
        assert config.LIMITS.max_planned_queries_per_card == 4
        plans, kw = [ir(ORDERS, time=month(n)) for n in (1, 2, 3)] + [ir(ORDERS, DELIVERIES)], {}
    _, text = refused(pipeline, doc, *plans, **kw)
    assert text == SPLIT_TEXT


def test_a_combine_of_plans_with_one_date_each_dates_each_side(pipeline, doc):
    """SRP-52."""
    ran = the_plan(pipeline, doc, ir(ORDERS, time=MARCH), ir(DELIVERIES, time=MARCH),
                   plan_names=["orders", "deliveries"],
                   combine_request=CombineRequest(sides=["orders", "deliveries"], baseline="orders"))
    assert ran.sq.combine is not None
    assert [i.time.time_dim for i in ran.irs] == [ORDER_DATE, DELIVERY_DATE]


@pytest.mark.parametrize("measure, text", [(DELIVERIES, OWN_DATE_TEXT), (ORDERS, None)],
                         ids=["another_date", "the_default_date"])
def test_why_by_another_date_is_still_refused(pipeline, doc, measure, text):
    """SRP-46 (guard)."""
    plan = ir(measure, compare=Compare(kind="previous_period"))
    if text is None:
        assert the_plan(pipeline, doc, plan, route="why").sq.route == "why"
    else:
        assert refused(pipeline, doc, plan, route="why")[1] == text


@pytest.mark.parametrize("plan", [ir("shop_orders2.invented"), ir(DELIVERIES, view="invented")],
                         ids=["unknown_measure", "unknown_area"])
def test_split_leaves_a_plan_with_an_unknown_id_for_b7(doc, plan):
    """The dates are read before B7: an invented id is no error here."""
    info = policy.get_model(doc)
    user = w.ctx_of(doc, "store_owner").user
    card = w.card(plans=[plan])
    assert dates.split(info, user, card) is card
    assert dates.of_plan(info, plan) == (None, [])


def test_why_by_another_date_is_refused_without_a_period_too(pipeline, doc):
    """SRP-46."""
    assert refused(pipeline, doc, ir(DELIVERIES, time=ALL_TIME), route="why")[1] == OWN_DATE_TEXT


@pytest.mark.parametrize("measures, extra", [
    ([DELIVERIES], {}), ([ORDERS, DELIVERIES], {"dimensions": [REGION], "rank": Rank(by=ORDERS, n=1)}),
], ids=["one_measure", "refused_split"])
def test_a_hidden_date_gives_the_general_refusal(pipeline, doc, measures, extra):
    """SRP-47 GEN-6 (guard): no name, no audit row."""
    card, ran, audit = pipeline(doc, ir(*measures, **extra), role=block(doc, DELIVERY_DATE))
    assert ran is None and audit == []
    assert (card.status, card.not_covered_reason, card.not_covered_detail, card.narrative_notice) == \
        ("not_covered", "deferred_feature", "deferred_feature", cap.SENTENCES["deferred_feature"])
    assert not any(s in card.model_dump_json() for s in ("Delivery date", "delivery_date", "Deliveries is"))


def test_the_policy_answer_of_a_hidden_measure_comes_first(pipeline, doc):
    """SRP-47 (guard)."""
    card, ran, audit = pipeline(doc, ir(DELIVERIES), role=block(doc, DELIVERY_DATE, DELIVERIES))
    assert ran is None and card.status == "policy_denied" and len(audit) == 1


def test_a_hidden_date_that_does_not_matter_is_not_put_in_the_plan(pipeline, doc):
    """SRP-47 (guard): all time without grain runs, with no policy refusal."""
    card, ran, audit = pipeline(doc, ir(DELIVERIES, time=ALL_TIME), role=block(doc, DELIVERY_DATE))
    assert ran is not None and audit == [] and ran.irs[0].time.time_dim != DELIVERY_DATE


IN_MARCH = Filter(member=ORDER_DATE, op="between", values=["2025-03-01", "2025-03-31"])


def test_a_filter_on_another_date_without_a_period_is_refused(pipeline, doc):
    """SRP-48 (guard)."""
    assert refused(pipeline, doc, ir(DELIVERIES, time=None, filters=[IN_MARCH]))[1] == OWN_DATE_TEXT


def test_a_filter_on_another_date_next_to_a_period_is_a_condition(pipeline, doc):
    """SRP-48: the period uses the declared date."""
    ran = the_plan(pipeline, doc, ir(DELIVERIES, filters=[IN_MARCH]))
    assert ran.irs[0].time.time_dim == DELIVERY_DATE and ran.irs[0].filters == [IN_MARCH]


# ================================================================ SRP-51: the search brings the declared date
@pytest.mark.parametrize("blocked", [False, True], ids=["allowed", "date_hidden"])
def test_a_found_measure_brings_its_declared_date(monkeypatch, blocked):
    """SRP-51. A large made-up catalog; the hit is in the fourth area, so the three best areas do not bring its date."""
    from phase_b.flow import b3_retrieve
    from phase_b.flow.b2_normalize import normalize
    from phase_b.index import cards, s2, s3
    from tests.fixtures.fake_embed import fake_embed
    from tests.fixtures.items4_search import catalog_of, context, model_of

    big = model_of(catalog_of())
    own = "area_14.date_b"
    fields = h.dataset(big, "area_14")["fields"]
    new = h.clone(h.field(big, "area_14", "date_a"))
    new.update(name="date_b", expression={"sql": "date_b"}, label="Second date")
    fields.append(new)
    view = next(v for v in h.views(big) if v["name"] == "area_14")
    view["time_dimensions"].append(own)
    view["ext"]["alternate_time_dims"] = [own]
    h.ext_data(h.metric(big, "area_14", "metric_00"))["date"] = own
    role = block(big, own) if blocked else "all"

    ranked = ["area_00.metric_00", "area_01.metric_00", "area_02.metric_00", "area_14.metric_00"]
    monkeypatch.setattr(config, "CATALOG_MODE", "always_search")
    monkeypatch.setattr(s2, "scan", lambda *a, **k: [])
    monkeypatch.setattr(s3, "search", lambda *a, **k: [])
    for name in ("short_name_search", "fuzzy_search", "fts_search", "exact_search"):
        monkeypatch.setattr(cards, name, lambda *a, **k: [])
    monkeypatch.setattr(cards, "vector_search",
                        lambda c, t, v, q, allowed, k: [(m, 0.95 - i / 100) for i, m in enumerate(ranked)
                                                        if m in allowed])
    ctx = context(big, role)
    question = "compare aggregate changes across business periods and divisions"
    pack = b3_retrieve.retrieve(None, ctx.tenant_id, 1, big, ctx.user, normalize(question), fake_embed)
    found = {m.member_id for m in pack.members}
    assert "area_14.metric_00" in found and pack.signals["selected_areas"] == ["area_00", "area_01", "area_02"]
    assert (own in found) is not blocked


# ================================================================ the numbers, through whole turns
@pytest.fixture(scope="module")
def shop_world(pb_db):
    with warehouse("shop", config.ADMIN_DSN) as dsn:
        model = shop_model()
        pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, model, index=True)
        proc = CubeProcess(dsn).start()
        try:
            engine, runner = engine_for(proc, dsn, pb_db)
            try:
                engine.register(pub.tenant, pub.version, pub.manifest)
                yield SimpleNamespace(name="shop", dsn=dsn, pub=pub, tenant=pub.tenant, eng=engine,
                                      role="store_owner", w=SimpleNamespace(view="shopping", measure=ORDERS))
            finally:
                runner.close()
        finally:
            proc.stop()


class AnsweringHarness(Harness):
    """The harness with the real answer step, which writes "how made"."""

    def deps(self, *args, **kwargs):
        return replace(super().deps(*args, **kwargs), answer=AnswerBuilder())


@pytest.fixture
def shop(shop_world, monkeypatch, pb_db, keys):
    return AnsweringHarness(shop_world, monkeypatch, pb_db, keys)


def ask(shop, *plans: IRv1, **kw):
    """(the card, the rows of each run as (columns, rows))."""
    resp = shop.run(sq(1, plans=plans, span="how many", **kw), question="how many")
    [card] = resp.answers
    return card, [(cols, rows) for _, rows, cols in shop.shape.of("sq_1")]


def by_measure(card, runs, *members: str) -> dict:
    """{measure: the rows of the run that has it, picked as (grouping..., value)}."""
    assert card.status == "ok", (card.status, card.not_covered_detail, card.narrative_notice)
    out = {}
    for cols, rows in runs:
        for m in (ORDERS, DELIVERIES):
            if m in cols:
                at = [cols.index(c) for c in (*members, m)]
                out[m] = sorted(tuple(r[i] if i < at[-1] else int(r[i]) for i in at) for r in rows)
    return out


def says_both_dates(card):
    shown = " ".join(D.shown(card.how_made))
    assert "Orders is dated by Order date." in shown, shown
    assert "Deliveries is dated by Delivery date." in shown, shown


@pytest.mark.parametrize("period, orders, deliveries", [(MARCH, 8, 7), (APRIL, 3, 4)], ids=["march", "april"])
def test_orders_and_deliveries_of_a_month(shop, period, orders, deliveries):
    """SRP-40 SRP-43 SRP-44: two runs (March: orders_vs_deliveries_march of expected_items.sql)."""
    card, runs = ask(shop, ir(ORDERS, DELIVERIES, time=period))
    assert by_measure(card, runs) == {ORDERS: [(orders,)], DELIVERIES: [(deliveries,)]}
    assert len(runs) == 2
    says_both_dates(card)


def test_both_measures_by_region(shop):
    """SRP-44."""
    card, runs = ask(shop, ir(ORDERS, DELIVERIES, dimensions=[REGION]))
    assert by_measure(card, runs, REGION) == {ORDERS: [("North", 3)], DELIVERIES: [("North", 4)]}


@pytest.mark.parametrize("measure, asked, sentence", [
    (DELIVERIES, ORDER_DATE, "Deliveries is dated by Delivery date."),
    (ORDERS, DELIVERY_DATE, "Orders is normally dated by Order date. As asked, Delivery date was used."),
], ids=["SRP-41", "SRP-42"])
def test_the_answer_says_which_date_it_used(shop, measure, asked, sentence):
    """SRP-41 SRP-42 SRP-43 REL-5: 4 deliveries in April, 4 orders delivered in April."""
    card, runs = ask(shop, ir(measure, time=month(4, asked)))
    assert by_measure(card, runs) == {measure: [(4,)]}
    assert sentence in " ".join(D.shown(card.how_made))


def test_an_order_date_filter_next_to_a_period_of_deliveries(shop):
    """SRP-48: ordered in March and delivered in April: order 109 only."""
    card, runs = ask(shop, ir(DELIVERIES, filters=[IN_MARCH]))
    assert by_measure(card, runs) == {DELIVERIES: [(1,)]}


@pytest.mark.parametrize("grain", [None, "month"], ids=["total", "by_month"])
def test_two_named_plans_of_orders_and_deliveries_are_compared(shop, grain):
    """SRP-52."""
    card, runs = ask(shop, ir(ORDERS, time=MARCH, time_grain=grain), ir(DELIVERIES, time=MARCH, time_grain=grain),
                     plan_names=["orders", "deliveries"],
                     combine_request=CombineRequest(sides=["orders", "deliveries"], baseline="orders"))
    assert card.status == "ok", (card.status, card.not_covered_detail, card.narrative_notice)
    [(cols, rows)] = runs
    [row] = rows
    values = {c.split(":", 1)[-1]: row[i] for i, c in enumerate(cols) if c.split(":", 1)[-1] in (ORDERS, DELIVERIES)}
    assert {k: int(v) for k, v in values.items()} == {ORDERS: 8, DELIVERIES: 7}, (cols, rows)
    if grain is None:
        says_both_dates(card)                                       # SRP-43


def test_both_periods_of_a_comparison_use_the_date_of_the_measure(shop):
    """SRP-40: 4 deliveries in April against 7 in March (by the order date: 3 and 8)."""
    card, runs = ask(shop, ir(DELIVERIES, compare=Compare(kind="arbitrary_periods", period_a=APRIL, period_b=MARCH)))
    assert card.status == "ok", (card.status, card.not_covered_detail, card.narrative_notice)
    [(cols, [row])] = runs
    assert (int(row[cols.index(DELIVERIES)]), int(row[cols.index(f"{DELIVERIES}__baseline")])) == (4, 7)


def test_a_follow_up_takes_the_date_of_the_new_measure(shop):
    """SRP-03 SRP-40: 3 orders in April, then 4 deliveries."""
    talk = Conversation(shop)
    talk.start(ir(ORDERS), label="how many orders in April 2025")
    assert int(shop.shape.calls[-1][1][0][0]) == 3
    answer = talk.edit("and deliveries?", {"op": "set_measure", "measure": DELIVERIES})
    [card] = answer.answers
    assert card.status == "ok", (card.status, card.not_covered_detail, card.narrative_notice)
    assert int(shop.shape.calls[-1][1][0][0]) == 4


def test_a_split_card_has_no_follow_up_base(shop):
    """SRP-44, the limit of spec 1.4."""
    talk = Conversation(shop)
    talk.start(ir(ORDERS, DELIVERIES), label="orders and deliveries in April 2025")
    answer = talk.edit("and by region?", {"op": "set_grouping", "dimensions": [REGION]})
    assert [(c.status, c.clarify_question) for c in answer.answers] == [("clarify", followup.Q_FULL)]
