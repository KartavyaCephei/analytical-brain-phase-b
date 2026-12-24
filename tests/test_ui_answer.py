"""Step 11 "Ask and Answer" (spec block EF 2.1, 2.2, 4.2, 5.1): GET /me, the headline, the follow-ups, the shown
texts and colours, the card fields and POST /verdict.

The served app and the real shape, visuals, writer and number-check steps run on the invented model of fixture alpha.
Only the engine (rows written here) and the two LLM calls are fakes. Expected texts are written by hand from the spec.
Synthetic names only."""
from __future__ import annotations

import asyncio
import dataclasses
import re
import time
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.admin import delete_tenant
from phase_b.api import routes_me
from phase_b.contracts.beside import DataProblem, Event
from phase_b.contracts.ir import Compare, Filter, Share, TimeRange
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun, TableSpec, VisualData, VisualSpec
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.contracts.user import UserContext
from phase_b.db import connect, user_scope
from phase_b.engine.base import EngineResult
from phase_b.engine.crossview import CrossViewResult
from phase_b.flow import card_view, notices, number_text, turn
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.real_steps import real_steps
from phase_b.flow.step_narrate import B12Narrate
from phase_b.flow.steps import ShapedRun
from phase_b.index import policy
from phase_b.offline import data_problems
from tests import ui_common as ui
from tests.conftest import admin_conn_to
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.meta import META
from tests.fixtures.world4e_narrate import SeqLLM

FACT = "events_a."
SALES, UNITS, RATIO = FACT + "measure_a", FACT + "measure_b", FACT + "ratio_a"
ITEMS = "event_items_a.measure_c"
REGION = FACT + "region_code"
DATE = FACT + "date_a"
SEG_NAME, TIER, SITE_NAME = "segments_a.seg_name", "segments_a.tier", "sites_a.site_name"
TWO_REGIONS = [("code_1", 1234.25), ("code_2", 987.48)]
FRESH, OLD = "2025-03-14", "2025-01-01"                  # ui.NOW is 15 March 2025; the model allows 48 hours


@pytest.fixture(autouse=True)
def _auth(monkeypatch):
    ui.auth_env(monkeypatch)
    set_onboarding_url(monkeypatch, None)


def set_onboarding_url(monkeypatch, url: str | None) -> None:
    """config reads the setting once, at import: set both."""
    monkeypatch.setattr(config, "ONBOARDING_URL", url)
    if url:
        monkeypatch.setenv("PHASE_B_ONBOARDING_URL", url)
    else:
        monkeypatch.delenv("PHASE_B_ONBOARDING_URL", raising=False)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


# ---------------------------------------------------------------- the model
def labelled(doc) -> None:
    """Approved names, so that every expected text can be written by hand."""
    h.tenant(doc)["display_name"] = "Client Alpha"
    view = h.views(doc)[0]["ext"]
    view["label"] = "Area One"
    view["default_kpis"] = [SALES, UNITS]
    view["page"] = {"ranking_dimension": REGION}
    for name, label in (("measure_a", "Sales A"), ("measure_b", "Units B"), ("ratio_a", "Rate A")):
        h.metric(doc, "events_a", name)["display_name"] = label
    h.metric(doc, "events_a", "measure_a")["description"] = "Total of the sales amount."
    h.ext_data(h.metric(doc, "events_a", "measure_a"))["unit"] = "USD"
    h.field(doc, "events_a", "region_code")["label"] = "Region"
    h.field(doc, "segments_a", "tier")["label"] = "Tier"
    h.field(doc, "segments_a", "seg_name")["label"] = "Segment"
    h.field(doc, "sites_a", "site_name")["label"] = "Site"


def comma_euro(doc) -> None:
    """The second locale: decimal comma, currency after the number."""
    labelled(doc)
    h.tenant(doc)["locale"].update(babel_locale="de_DE", currency_placement="suffix")
    h.ext_data(h.metric(doc, "events_a", "measure_a"))["unit"] = "EUR"


def decrease_is_good(doc) -> None:
    labelled(doc)
    h.ext_data(h.metric(doc, "events_a", "measure_a")).update(higher_is_better=False, desired_direction="decrease")


def no_direction(doc) -> None:
    labelled(doc)
    h.ext_data(h.metric(doc, "events_a", "measure_a")).pop("higher_is_better")


@pytest.fixture(scope="module")
def make(pb_db, fixture_alpha):
    """One published model per (mutation, role), built once."""
    made: dict = {}

    def world(mutate=labelled, role=None):
        key = (mutate.__name__, role)
        if key not in made:
            made[key] = ui.make_world(fixture_alpha, pb_db, mutate=mutate, role=role)
        return made[key]
    return world


# ---------------------------------------------------------------- the engine and the turn
class Engine:
    """Rows written by the test. `rows`: (region, value) pairs of a split; a total is their sum. `base`: the values of
    the period before February 2025 (a comparison runs one plan per period)."""
    dialect = "postgres"

    def __init__(self, rows=TWO_REGIONS, *, base=None, status="ok", newest=FRESH, truncated=False,
                 fail_measure=None):
        self.rows, self.base, self.status, self.newest = list(rows), base, status, newest
        self.truncated, self.fail_measure = truncated, fail_measure

    manifest: dict = {}                     # set by deps_of

    def _manifest(self, ctx, user):         # a comparison reads the model through its engine
        return self.manifest

    async def read(self, sql, gctx):
        return self.newest

    async def run(self, ir, user, gctx, today=None, slice_filters=True):
        columns = [*ir.dimensions, *ir.measures]
        status = "error" if self.fail_measure in ir.measures else self.status
        if status != "ok":
            return EngineResult([], columns, status, None if status == "empty" else "refused_here")
        rows = self.rows
        if self.base and ir.time is not None and ir.time.start is not None and ir.time.start < date(2025, 2, 1):
            rows = list(self.base.items())
        if not ir.dimensions:
            values = [v for _, v in rows if v is not None]
            rows = [(None, sum(values) if values else None)]
        out = [tuple([name] * len(ir.dimensions) + [value] * len(ir.measures)) for name, value in rows]
        return EngineResult(out, columns, "ok" if out else "empty", None, "SELECT fake WHERE x = %s", ["p"],
                            truncated=self.truncated)


def deps_of(world, pb_db, keys, plans, *, engine=None, narrative="", headline="", ids=(), markers=False):
    engine = engine or Engine()
    engine.manifest = world.manifest
    writer = SeqLLM([{"narrative": narrative, "headline": headline, "follow_up_member_ids": list(ids)}])
    script = ui.plan_script(*plans)
    deps = ui.make_deps(world, pb_db, keys.pub, script, engine=engine)
    steps = real_steps(engine=engine, llm=writer, store_connect=deps.store_connect)
    if markers:
        steps["narrate"] = B12Narrate(writer, number_style="markers")
    return dataclasses.replace(deps, answer=AnswerBuilder(now=lambda: ui.NOW), **steps)


def cards_of(world, pb_db, keys, *plans, **kw):
    deps = deps_of(world, pb_db, keys, plans, **kw)
    return ui.ask(deps, ui.token(world, keys)).answers


def card_of(world, pb_db, keys, *irs, **kw):
    (card,) = cards_of(world, pb_db, keys, ui.sq(1, plans=list(irs)), **kw)
    return card


def ok(card):
    assert card.status == "ok", (card.status, card.not_covered_detail, card.narrative_notice)
    return card


def visuals(card) -> list:
    return [*card.kpi_cards, *card.charts, *card.tables]


def with_data(card) -> list:
    found = [v for v in visuals(card) if v.data is not None]
    assert found, "control: the card has values"
    return found


def list_and_total(card) -> tuple[list, object]:
    """LEV-29: a complete list has the total of the engine on its own card, before the chart and the table."""
    total, = [v for v in with_data(card) if v.kind == "kpi_card"]
    return [*(v for v in card.charts if v.data is not None), *(t for t in card.tables if t.data is not None)], total


def feb(**kw):
    return TimeRange(kind="absolute", start=date(2025, 2, 1), end=date(2025, 3, 1), time_dim=DATE, **kw)


def compared(world):
    """February 2025 against the period before it, as one total (no split: the engine of this test runs one plan per
    period)."""
    return world.ir(time=feb(), compare=Compare(kind="previous_period", ops=["diff", "pct_diff"]))


# ================================================================ 1. GET /me
def get_me(world, pb_db, keys, *, tok=None, newest=FRESH):
    deps = deps_of(world, pb_db, keys, [ui.sq(1, plans=[world.ir()])], engine=Engine(newest=newest))
    client = ui.served(pb_db, keys.pub, deps)
    tok = ui.token(world, keys) if tok is None else tok
    return client.get("/me", headers={"authorization": f"Bearer {tok}"} if tok else {})


def me_of(world, pb_db, keys, **kw) -> dict:
    reply = get_me(world, pb_db, keys, **kw)
    assert reply.status_code == 200, (reply.status_code, reply.json())
    return reply.json()


def onboarder(doc) -> None:
    labelled(doc)
    next(r for r in h.tenant(doc)["roles"] if r["name"] == "role_all")["can_open_onboarding"] = True


def bare(doc) -> None:
    """No client name, no area label, no page settings, no freshness date."""
    doc_view = h.views(doc)[0]["ext"]
    doc_view.pop("page", None)
    doc_view.pop("label", None)
    h.tenant(doc).pop("display_name", None)
    h.ext_data(h.dataset(doc, "events_a"))["freshness_source"] = "none"
    for name, label in (("measure_a", "Sales A"), ("measure_b", "Units B")):
        h.metric(doc, "events_a", name)["display_name"] = label


def blocked_role(doc) -> None:
    labelled(doc)
    w4.m_role_blk(doc, SimpleNamespace(name="alpha", meta=META["alpha"]))      # hides Sales A and Region


def no_grant_role(doc) -> None:
    labelled(doc)
    w4.m_role_none(doc, None)


def test_me_gives_every_field(make, pb_db, keys, monkeypatch):
    """ASK-101, ASK-115, PAGE-1, PAGE-7: all fields of GET /me."""
    set_onboarding_url(monkeypatch, "https://onboarding.invalid/start")
    world = make(onboarder)
    me = me_of(world, pb_db, keys)
    assert me["user_id"] == "user_1"
    assert (me["client_name"], me["area_label"]) == ("Client Alpha", "Area One")
    assert me["onboarding_url"] == "https://onboarding.invalid/start"
    assert (me["locale"], me["timezone"], me["can_view_sql"]) == ("en_US", "UTC", True)
    assert me["default_area"] == "view_a"
    assert me["areas"] == [{"name": "view_a", "label": "Area One"}]
    assert re.search(r"Mar(ch)? 15, 2025", me["today_text"]), me["today_text"]
    assert re.search(r"Mar(ch)? 14, 2025", me["data_as_of_text"] or ""), me["data_as_of_text"]


def test_me_example_questions(make, pb_db, keys):
    """ASK-104: at most three, "<measure> by <ranking label>" and "<measure> over time"; no why and no forecast."""
    world = make()
    asked = [e["question"] for e in me_of(world, pb_db, keys)["examples"]]
    allowed = {f"{m} {tail}".casefold() for m in ("Sales A", "Units B") for tail in ("by Region", "over time")}
    assert 1 <= len(asked) <= 3, asked
    assert {q.casefold() for q in asked} <= allowed, asked
    assert any(q.casefold().endswith("by region") for q in asked), asked
    assert any(q.casefold().endswith("over time") for q in asked), asked


def test_me_leaves_out_each_absent_part(make, pb_db, keys):
    """ASK-101, ASK-115, PAGE-7: a part without its value is null; no ranking dimension gives no "by" example."""
    me = me_of(make(bare), pb_db, keys)
    assert [me[k] for k in ("client_name", "area_label", "onboarding_url", "data_as_of_text")] == [None] * 4, me
    asked = [e["question"].casefold() for e in me["examples"]]
    assert asked and all(q.endswith(" over time") for q in asked), asked


def test_me_onboarding_link_only_for_the_role_that_may(make, pb_db, keys, monkeypatch):
    """ASK-101, PAGE-7: the address is set, but the role may not open onboarding."""
    set_onboarding_url(monkeypatch, "https://onboarding.invalid/start")
    assert me_of(make(), pb_db, keys)["onboarding_url"] is None


def test_me_example_names_no_member_the_user_may_not_see(make, pb_db, keys):
    """ASK-104: a blocked measure and a blocked ranking dimension are in no example."""
    world = make(blocked_role, w4.ROLE_BLK)
    me = me_of(world, pb_db, keys)
    asked = " | ".join(e["question"] for e in me["examples"])
    assert "Units B" in asked, asked
    assert "Sales A" not in asked and "Region" not in asked and "region_code" not in str(me), me


@pytest.mark.parametrize("tok", ["", "not.a.token"], ids=["no_token", "bad_token"])
def test_me_401(make, pb_db, keys, tok):
    """API 2.2: no or bad token is 401 unauthorized; the good token of the same world gets 200."""
    world = make()
    reply = get_me(world, pb_db, keys, tok=tok)
    assert (reply.status_code, reply.json()) == (401, {"detail": "unauthorized"})
    me_of(world, pb_db, keys)


def test_me_403_zero_grants(make, pb_db, keys):
    """API 2.2: zero grants is 403 no_access; another role of the same model gets 200."""
    world = make(no_grant_role)
    reply = get_me(world, pb_db, keys, tok=ui.token(world, keys, role=w4.ROLE_NONE))
    assert (reply.status_code, reply.json()) == (403, {"detail": "no_access"})
    me_of(world, pb_db, keys)


def test_me_503_no_published_model(make, pb_db, keys):
    """API 2.2: a tenant without a published model is 503 no_published_model."""
    world = make()
    stranger = dataclasses.replace(world, tenant="t_without_model")
    reply = get_me(world, pb_db, keys, tok=ui.token(stranger, keys))
    assert (reply.status_code, reply.json()) == (503, {"detail": "no_published_model"})
    me_of(world, pb_db, keys)


# ================================================================ 2. headline
SENTENCE = "The total is 2,221.73 USD."


def total_card(make, pb_db, keys, headline):
    world = make()
    card = ok(card_of(world, pb_db, keys, world.ir(), narrative=SENTENCE, headline=headline))
    assert card.narrative == SENTENCE, (card.narrative, card.narrative_notice)
    assert visuals(card), "control: there is a first visual"
    return card


def test_headline_that_passes_the_check_is_shown(make, pb_db, keys):
    """ASK-105, ASK-106: the headline of B12 reaches the card."""
    card = total_card(make, pb_db, keys, "Sales A reached 2,221.73 USD.")
    assert card.headline == "Sales A reached 2,221.73 USD."


@pytest.mark.parametrize("headline", ["Sales A reached 9,999 USD.", ""], ids=["wrong_number", "none_written"])
def test_headline_falls_back_to_the_title_of_the_first_visual(make, pb_db, keys, headline):
    """ASK-105, ASK-106: a headline that fails the number check, or none, gives the title of the first visual."""
    card = total_card(make, pb_db, keys, headline)
    assert card.headline == visuals(card)[0].title, (card.headline, visuals(card)[0].title)


# ================================================================ 3. follow_ups
def protected(doc) -> None:
    """Segment is masked (with a person key, so a split on it is allowed); Site is hidden (as in the model)."""
    labelled(doc)
    h.dim_ext(doc, "segments_a", "seg_name").update(pii="mask", person_key="seg_id")
    h.dim_ext(doc, "sites_a", "area").update(pii="allow_aggregate_only")
    h.tenant(doc)["roles"].append({"name": "role_no_items", "access_scope": "all_rows", "column_blocks": [ITEMS]})


WRITER_IDS = [UNITS, TIER, SEG_NAME, SITE_NAME, "sites_a.area", ITEMS, "events_a.no_such_member"]


def follow_ups(make, pb_db, keys, ir_kw, *, mutate=protected, engine=None):
    world = make(mutate, "role_no_items")        # this role may not see the item measure
    return ok(card_of(world, pb_db, keys, world.ir(**ir_kw), engine=engine, ids=WRITER_IDS,
                      narrative="The values are shown.")).follow_ups


def test_follow_ups_hold_suggestions_and_chips(make, pb_db, keys):
    """ASK-107: the writer's suggestions (no hidden, masked, count-only, blocked
    or unknown member), "Same for the previous period" and
    "Only <value>" for the first row of a split without a filter."""
    got = follow_ups(make, pb_db, keys, {"dimensions": [REGION], "time": feb()})
    assert sorted(got) == sorted(["Tell me more about Units B.", "Break the answer down by Tier.",
                                  "Same for the previous period", "Only code_1"]), got


def test_follow_ups_no_only_chip_for_a_filtered_split(make, pb_db, keys):
    """ASK-107: the split is already filtered: no "Only <value>"; the other chip stays."""
    got = follow_ups(make, pb_db, keys, {"dimensions": [REGION], "time": feb(),
                                         "filters": [Filter(member=REGION, op="eq", values=["code_1"])]},
                     engine=Engine([("code_1", 1234.25)]))
    assert "Same for the previous period" in got, got
    assert not [t for t in got if t.startswith("Only ")], got


def test_follow_ups_name_no_masked_value(make, pb_db, keys):
    """ASK-107: a split on a masked member gives no "Only" chip and no chip with the masked value."""
    got = follow_ups(make, pb_db, keys, {"dimensions": [SEG_NAME], "time": feb()},
                     engine=Engine([("q•••", 1234.25), ("r•••", 987.48)]))
    assert "Same for the previous period" in got, got
    assert not [t for t in got if t.startswith("Only ") or "•" in t or "Segment" in t or "Site" in t or "Measure c" in t], got


# ================================================================ 4. text, tone, axis_ticks, share_text, totals
LOCALES = {"point_prefix": (labelled, "$1,234.25", "$987.48", "$2,221.73", "$"),
           "comma_suffix": (comma_euro, "1.234,25 EUR", "987,48 EUR", "2.221,73 EUR", "EUR")}


@pytest.mark.parametrize("locale", list(LOCALES))
def test_text_of_cells_and_series_total(make, pb_db, keys, locale):
    """UI-1, UI-2, 4.2: each value of a chart and table comes as ready text, and the total of an additive measure."""
    mutate, north, south, total, _ = LOCALES[locale]
    world = make(mutate)
    card = ok(card_of(world, pb_db, keys, world.ir(dimensions=[REGION])))
    listed, whole = list_and_total(card)
    assert whole.data.text == [[total]], whole.data.text
    for v in listed:
        assert v.data.rows == [["code_1", 1234.25], ["code_2", 987.48]], v.data.rows       # raw values stay
        assert v.data.text == [["code_1", north], ["code_2", south]], v.data.text
    assert card.charts, "control: a chart"
    for chart in card.charts:
        assert chart.data.series_total_text == {chart.data.columns[-1]: total}, chart.data.series_total_text


@pytest.mark.parametrize("locale", list(LOCALES))
def test_same_number_same_text_in_sentence_and_kpi(make, pb_db, keys, locale):
    """UI-2: the sentence (marker {f1}), and the KPI card, show the total with the same text."""
    mutate, _, _, total, _ = LOCALES[locale]
    world = make(mutate)
    card = ok(card_of(world, pb_db, keys, world.ir(), narrative="The total is {f1}.", markers=True))
    assert card.narrative == f"The total is {total}.", (card.narrative, card.narrative_notice)
    assert card.kpi_cards, "control: a KPI card"
    assert card.kpi_cards[0].data.text == [[total]], card.kpi_cards[0].data.text
    assert card.kpi_cards[0].axis_ticks is None                                          # no number axis


LARGE = {"point_prefix": "$1.25 M", "comma_suffix": "1,25 M EUR"}


@pytest.mark.parametrize("locale", list(LOCALES))
def test_large_number_has_the_scale_of_the_sentence(make, pb_db, keys, locale):
    """UI-2: from 10,000 on the sentence writes a number with the model's scale; table, chart and KPI do the same."""
    world = make(LOCALES[locale][0])
    large = Engine([("code_1", 1250000.0)])
    card = ok(card_of(world, pb_db, keys, world.ir(), engine=large, narrative="The total is {f1}.", markers=True))
    assert card.narrative == f"The total is {LARGE[locale]}.", (card.narrative, card.narrative_notice)
    assert card.kpi_cards, "control: a KPI card"
    assert card.kpi_cards[0].data.text == [[LARGE[locale]]], card.kpi_cards[0].data.text


@pytest.mark.parametrize("locale", list(LOCALES))
def test_axis_ticks_are_ready_text(make, pb_db, keys, locale):
    """UI-1, 4.2: a chart with a number axis has its ticks, each with value and text in the client's locale."""
    mutate, *_, symbol = LOCALES[locale]
    world = make(mutate)
    card = ok(card_of(world, pb_db, keys, world.ir(dimensions=[REGION])))
    assert card.charts, "control: a chart"
    ticks = (card.charts[0].axis_ticks or {}).get("value")
    assert ticks and len(ticks) >= 2, card.charts[0].axis_ticks
    assert len({t.value for t in ticks}) == len(ticks) == len({t.text for t in ticks}), ticks
    assert all(symbol in t.text for t in ticks if t.value), ticks


@pytest.mark.parametrize("case", ["not_additive", "cut"])
def test_no_series_total_when_it_cannot_be_added(make, pb_db, keys, case):
    """4.2, UI-3: no series total for a measure that cannot be added, or a cut result; the texts are there."""
    world = make()
    measures = [RATIO] if case == "not_additive" else [SALES]
    card = ok(card_of(world, pb_db, keys, world.ir(measures=measures, dimensions=[REGION]),
                      engine=Engine(truncated=case == "cut")))
    for v in with_data(card):
        assert v.data.text is not None and len(v.data.text) == len(v.data.rows), v.data.text
        assert not v.data.series_total_text, v.data.series_total_text


@pytest.mark.parametrize("locale", list(LOCALES))
def test_null_value_has_the_null_label(make, pb_db, keys, locale):
    """UI-4: a value that is not known has the null label, never 0."""
    mutate, north, *_ = LOCALES[locale]
    world = make(mutate)
    card = ok(card_of(world, pb_db, keys, world.ir(dimensions=[REGION]),
                      engine=Engine([("code_1", 1234.25), ("code_2", None)])))
    listed, whole = list_and_total(card)
    assert listed and whole.data.text == [[north]], whole.data.text
    for v in listed:
        assert v.data.text == [["code_1", north], ["code_2", "(no value)"]], v.data.text


@pytest.mark.parametrize("locale", list(LOCALES))
def test_share_text_of_a_donut(make, pb_db, keys, locale):
    """4.2, UI-1: one share text for each row of a donut; 75 and 25 percent."""
    mutate = LOCALES[locale][0]
    world = make(mutate)
    card = ok(card_of(world, pb_db, keys, world.ir(dimensions=[REGION], share=Share(measure=SALES, by=REGION)),
                      engine=Engine([("code_1", 1500.45), ("code_2", 500.15)])))
    donuts = [c for c in card.charts if c.kind == "donut"]
    assert donuts, "control: a donut"
    got = donuts[0].data.share_text
    assert got is not None and [re.sub(r"\s", "", t) for t in got] == ["75%", "25%"], got


TONES = {"decrease_is_good": (decrease_is_good, "worse", "better"),
         "higher_is_better": (labelled, "better", "worse"),
         "no_direction": (no_direction, "neutral", "neutral")}


@pytest.mark.parametrize("moved", ["rose", "fell"])
@pytest.mark.parametrize("case", list(TONES))
def test_tone_of_a_change(make, pb_db, keys, case, moved):
    """UI-5, 4.2: the total (2,221.73) rose from 2,000 or fell from 2,500. The change columns have the tone of the
    measure's direction, the other columns none. The text of a fall keeps its minus sign (ASK-111)."""
    mutate, up, down = TONES[case]
    world = make(mutate)
    before = {"rose": 2000.00, "fell": 2500.00}[moved]
    card = ok(card_of(world, pb_db, keys, compared(world), engine=Engine(base={"code_1": before})))
    seen = 0
    for v in with_data(card):
        changes = [i for i, c in enumerate(v.data.columns) if c.startswith(("diff:", "pct_diff:"))]
        if not changes:
            continue
        seen += 1
        assert v.data.tone is not None, "no tone"
        assert v.data.text is not None, "no text"
        assert [len(r) for r in v.data.tone] == [len(r) for r in v.data.rows]
        for tones, texts in zip(v.data.tone, v.data.text):
            want = up if moved == "rose" else down
            assert [tones[i] for i in changes] == [want] * len(changes), tones
            assert [t for i, t in enumerate(tones) if i not in changes] == [None] * (len(tones) - len(changes))
            for i in changes:
                assert ("-" in texts[i] or "\u2212" in texts[i]) == (moved == "fell"), texts
    assert seen, "control: a visual with a change column"


def test_tone_of_each_row_of_a_split_comparison(make, pb_db, keys, monkeypatch):
    """UI-5, 4.2: a row that rose is "worse" and a row that fell is "better" for "decrease is good", in chart and
    table. The joined rows of the two periods are written here (the real join needs the engine's SQL)."""
    async def joined(engine, sides, combine, *a, **k):
        return CrossViewResult(status="ok", case=2, columns=[REGION, f"a:{SALES}", f"b:{SALES}", "diff", "pct_diff"],
                               rows=[("code_1", 1234.25, 1000.0, 234.25, 0.23425),
                                     ("code_2", 987.48, 1200.0, -212.52, -0.1771)], sql="SELECT fake")
    monkeypatch.setattr(turn, "run_crossview", joined)
    world = make(decrease_is_good)
    card = ok(card_of(world, pb_db, keys, world.ir(dimensions=[REGION], time=feb(),
                                                   compare=Compare(kind="previous_period", ops=["diff", "pct_diff"]))))
    changed = [v for v in with_data(card) if any(c.startswith(("diff:", "pct_diff:")) for c in v.data.columns)]
    assert changed and card.tables, "control: a chart or table with a change, and a table"
    for v in changed:
        assert v.data.tone is not None, "no tone"
        assert [len(r) for r in v.data.tone] == [len(r) for r in v.data.rows]
        for row, tones in zip(v.data.rows, v.data.tone):
            want = "worse" if row[0] == "code_1" else "better"
            assert [t for c, t in zip(v.data.columns, tones)] == \
                [want if c.startswith(("diff:", "pct_diff:")) else None for c in v.data.columns], tones
    for table in card.tables:
        at = table.data.columns.index(SALES)
        assert table.data.text is not None, "no table text"
        assert [r[at] for r in table.data.text] == ["$1,234.25", "$987.48"], table.data.text


def test_no_tone_without_a_change_column(make, pb_db, keys):
    """4.2: no change column: no tone (the texts are there)."""
    world = make()
    card = ok(card_of(world, pb_db, keys, world.ir(dimensions=[REGION])))
    for v in with_data(card):
        assert v.data.text is not None, "no text"
        assert not v.data.tone or all(x is None for row in v.data.tone for x in row), v.data.tone


# ================================================================ 5. card fields
CODE = re.compile(r"[a-z]+_[a-z]+|events_a|segments_a|SELECT ")


def status_card(make, pb_db, keys, status):
    world = make()
    plan = ui.sq(1, plans=[world.ir(dimensions=[REGION])])
    engine = Engine()
    if status in ("empty", "error", "policy_denied", "not_covered"):
        engine = Engine(status=status)
    if status == "partial":
        engine = Engine(fail_measure=UNITS)
        plan = ui.sq(1, plans=[world.ir(), world.ir(measures=[UNITS])])
    (card,) = cards_of(world, pb_db, keys, plan, engine=engine)
    assert card.status == status, (card.status, card.not_covered_detail, card.narrative_notice)
    return card


@pytest.mark.parametrize("status", ["not_covered", "empty", "partial", "error", "policy_denied"])
def test_message_for_each_status(make, pb_db, keys, status):
    """Cases 2 to 6 of section 8, UI-6: the server writes the sentence of the screen; no code and no id in it."""
    card = status_card(make, pb_db, keys, status)
    assert card.message and " " in card.message.strip() and not CODE.search(card.message), card.message


def test_no_message_on_a_good_answer_and_one_on_each_other(make, pb_db, keys):
    """5.1.2: an ok card has no message; the error card of the same model has one."""
    assert status_card(make, pb_db, keys, "ok").message is None
    assert status_card(make, pb_db, keys, "error").message


def test_scope_line_and_chips(make, pb_db, keys):
    """ASK-103, ASK-105: the scope of the answer in words (filter value and period), without internal ids."""
    world = make()
    card = ok(card_of(world, pb_db, keys, world.ir(time=feb(), filters=[Filter(member=REGION, op="eq",
                                                                              values=["code_1"])]),
                      engine=Engine([("code_1", 1234.25)])))
    for text in (card.scope_line or "", " ".join(card.scope_chips)):
        assert "code_1" in text and "2025" in text and re.search(r"Feb", text), (card.scope_line, card.scope_chips)
        assert not CODE.search(text), text
    plain = ok(card_of(world, pb_db, keys, world.ir()))
    assert "code_1" not in f"{plain.scope_line} {plain.scope_chips}"


def test_definitions_are_name_and_text(make, pb_db, keys):
    """ASK-110: each used measure with its display name and its description; no raw id and no disclosure key."""
    world = make()
    card = ok(card_of(world, pb_db, keys, world.ir()))
    assert card.how_made.definitions, "control: how it was calculated"
    assert [(d.name, d.text) for d in card.definitions] == [("Sales A", "Total of the sales amount.")], \
        card.definitions


def with_rule(doc) -> None:
    labelled(doc)
    h.ext_data(h.metric(doc, "events_a", "measure_a"))["rules"] = ["Gift cards count."]


def test_disclosures_reach_the_card_without_raw_keys(make, pb_db, keys):
    """ASK-110: every disclosure text of the answer is in `notes` (or `rules`); no raw "disclosure:" key."""
    world = make(with_rule)
    card = ok(card_of(world, pb_db, keys, world.ir()))
    texts = [v for k, v in card.how_made.definitions.items() if k.startswith("disclosure:")]
    assert texts and any("Gift cards count." in t for t in texts), "control: there is a disclosure"
    shown = " | ".join([*card.notes, *card.rules])
    assert all(t in shown or "Gift cards count." in t and "Gift cards count." in shown for t in texts), (texts, shown)
    assert not [t for t in [*card.notes, *card.rules, *(d.name for d in card.definitions)] if "disclosure:" in t]


def test_stale_text_for_old_data_only(make, pb_db, keys):
    """Case 10: old data has a warning sentence with the date of the data; fresh data has none."""
    world = make()
    fresh = ok(card_of(world, pb_db, keys, world.ir(), engine=Engine(newest=FRESH)))
    old = ok(card_of(world, pb_db, keys, world.ir(), engine=Engine(newest=OLD)))
    assert (fresh.how_made.stale, old.how_made.stale) == (False, True), "control"
    assert fresh.stale_text is None
    assert old.stale_text and "2025" in old.stale_text and re.search(r"Jan", old.stale_text), old.stale_text


def test_clarify_card_says_when_it_expires(make, pb_db, keys):
    """ASK-112: the buttons are disabled after clarify_expires_at (30 minutes after the question)."""
    world = make()
    plan = ui.sq(1, route="clarify", clarify_question="Which one do you mean?",
                 clarify_options=[{"label": "Sales A", "ir_patch": world.ir().model_dump(mode="json")},
                                  {"label": "Units B", "ir_patch": world.ir(measures=[UNITS]).model_dump(mode="json")}])
    (card,) = cards_of(world, pb_db, keys, plan)
    assert card.status == "clarify" and card.clarify_state_id, (card.status, card.narrative_notice)
    assert card.clarify_expires_at == datetime(2025, 3, 15, 12, 30, tzinfo=timezone.utc), card.clarify_expires_at


def post_ask(make, pb_db, keys, session_id):
    world = make()
    deps = deps_of(world, pb_db, keys, [ui.sq(1, plans=[world.ir()])])
    return ui.served(pb_db, keys.pub, deps).post(
        "/ask", json={"question": ui.QUESTION, "session_id": session_id},
        headers={"authorization": f"Bearer {ui.token(world, keys)}"})


def test_reply_has_conversation_id_and_created_at(make, pb_db, keys):
    """5.1.2: the reply names its conversation and its time."""
    reply = post_ask(make, pb_db, keys, "chat-1_a")
    assert reply.status_code == 200, reply.json()
    body = reply.json()
    assert body["conversation_id"] == "chat-1_a" and str(body["created_at"]).startswith("2025-03-15"), \
        (body["conversation_id"], body["created_at"])


@pytest.mark.parametrize("session_id", ["has space", "a" * 65], ids=["character", "too_long"])
def test_bad_session_id_is_refused(make, pb_db, keys, session_id):
    """5.1.2: session_id matches ^[A-Za-z0-9_-]{1,64}$; 64 good characters are accepted."""
    assert post_ask(make, pb_db, keys, "a" * 64).status_code == 200
    reply = post_ask(make, pb_db, keys, session_id)
    assert (reply.status_code, reply.json()) == (422, {"detail": "invalid_request"}), reply.status_code


# ================================================================ 6. POST /verdict
class Verdicts:
    def __init__(self, make, pb_db, keys, card: str):
        self.world, self.pb_db, self.keys = make(), pb_db, keys
        self.turn, self.target = f"turn_{card}", f"turn_{card}:sq_1"
        deps = deps_of(self.world, pb_db, keys, [ui.sq(1, plans=[self.world.ir()])])
        self.client = ui.served(pb_db, keys.pub, deps)

    def send(self, verdict, *, uid="user_1", note=None):
        reply = self.client.post(
            "/verdict", json={"turn_id": self.turn, "verdict_target_id": self.target, "verdict": verdict,
                              "note": note},
            headers={"authorization": f"Bearer {ui.token(self.world, self.keys, uid=uid)}"})
        return reply.status_code, reply.json()

    def rows(self) -> list[tuple]:
        with admin_conn_to(self.pb_db) as c:
            return c.execute("SELECT user_id, verdict, note FROM phase_b.verdicts WHERE tenant_id = %s "
                             "AND verdict_target_id = %s", (self.world.tenant, self.target)).fetchall()


DONE = (200, {"ok": True})
REFUSED = (403, {"detail": "verdict_refused"})


def test_verdict_wrong_is_stored_and_the_user_may_change_his_mind(make, pb_db, keys):
    """ASK-114, 5.1.3: correct, then wrong, then correct again: one row with the last choice."""
    v = Verdicts(make, pb_db, keys, "change")
    assert v.send("correct") == DONE                      # control: the request is valid
    assert v.send("wrong", note="not my number") == DONE
    assert v.rows() == [("user_1", "wrong", "not my number")]
    assert v.send("correct") == DONE
    assert v.rows() == [("user_1", "correct", None)]


def test_verdict_clear_deletes_the_own_row(make, pb_db, keys):
    """ASK-114, 5.1.2: a second click sends clear; the row is deleted and can be set again."""
    v = Verdicts(make, pb_db, keys, "clear")
    assert v.send("correct") == DONE
    assert v.send("clear") == DONE
    assert v.rows() == []
    assert v.send("correct") == DONE and len(v.rows()) == 1


def test_verdict_note_at_most_500_characters(make, pb_db, keys):
    """5.1.2: 500 characters are accepted, 501 are refused and nothing changes."""
    v = Verdicts(make, pb_db, keys, "note")
    assert v.send("correct", note="x" * 500) == DONE
    assert v.send("correct", note="y" * 501) == (422, {"detail": "invalid_request"})
    assert v.rows() == [("user_1", "correct", "x" * 500)]


@pytest.mark.parametrize("verdict", ["wrong", "clear"])
def test_verdict_of_another_user_cannot_be_changed_or_cleared(make, pb_db, keys, verdict):
    """5.1.3: a user changes and deletes only the own verdict (403, as today)."""
    v = Verdicts(make, pb_db, keys, f"other_{verdict}")
    assert v.send("correct") == DONE
    assert v.send(verdict, uid="user_2") == REFUSED
    assert v.rows() == [("user_1", "correct", None)]


def test_database_refuses_to_delete_another_users_verdict(make, pb_db, keys):
    """5.1.3: the app role may delete, and the database itself keeps the row of another user (no user in the SQL)."""
    mine = Verdicts(make, pb_db, keys, "db_mine")
    other = Verdicts(make, pb_db, keys, "db_other")
    assert mine.send("correct") == DONE and other.send("correct", uid="user_2") == DONE
    with admin_conn_to(pb_db) as c:
        assert c.execute("SELECT has_table_privilege('phase_b_app', 'phase_b.verdicts', 'DELETE')").fetchone()[0], \
            "the app role has no DELETE grant on phase_b.verdicts"
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, mine.world.tenant):
            conn.execute("SELECT set_config('app.user_id', 'user_1', true)")
            gone = conn.execute("DELETE FROM phase_b.verdicts WHERE verdict_target_id = %s",
                                (other.target,)).rowcount
            own = conn.execute("DELETE FROM phase_b.verdicts WHERE verdict_target_id = %s", (mine.target,)).rowcount
        conn.commit()
    finally:
        conn.close()
    assert (gone, own) == (0, 1)
    assert [r[0] for r in other.rows()] == ["user_2"] and mine.rows() == []


# ================================================================ 7. warnings stay empty; delete-tenant
def test_warnings_stay_empty_beside_a_data_problem(make, pb_db, keys):
    """Lead e: `data_problems` is the field for data problems; `warnings` would show each one twice."""
    def with_data_problem(doc) -> None:          # its own tenant: the problem stays out of the other tests
        labelled(doc)
    world = make(with_data_problem)
    conn = connect.connect_app(pb_db)
    try:
        data_problems.replace(conn, world.tenant, [DataProblem(
            target=UNITS, kind="gap", severity="critical", text="One day is missing", state="open",
            repaired=False, source="owner", as_of=date(2025, 3, 1))])
    finally:
        conn.close()
    card = ok(card_of(world, pb_db, keys, world.ir(measures=[UNITS])))
    assert ["One day is missing" in p.text for p in card.data_problems] == [True], "control"
    assert card.warnings == []


def own_tenant(doc) -> None:
    labelled(doc)


def test_delete_tenant_removes_the_verdicts_of_all_users(make, pb_db, keys):
    """The restrictive delete policy is for the app role only: the admin command still removes every row."""
    world = make(own_tenant)
    deps = deps_of(world, pb_db, keys, [ui.sq(1, plans=[world.ir()])])
    client = ui.served(pb_db, keys.pub, deps)
    for uid in ("user_1", "user_2"):
        reply = client.post("/verdict", json={"turn_id": uid, "verdict_target_id": f"{uid}:sq_1", "verdict": "correct"},
                            headers={"authorization": f"Bearer {ui.token(world, keys, uid=uid)}"})
        assert reply.status_code == 200, reply.json()

    def left() -> int:
        with admin_conn_to(pb_db) as c:
            return c.execute("SELECT count(*) FROM phase_b.verdicts WHERE tenant_id = %s",
                             (world.tenant,)).fetchone()[0]

    conn = connect.connect_app(pb_db)
    try:
        with user_scope.user_scope(conn, world.tenant, "user_1"):          # control: the policy is there
            assert conn.execute("DELETE FROM phase_b.verdicts WHERE user_id = 'user_2'").rowcount == 0
        conn.commit()
    finally:
        conn.close()
    assert left() == 2
    with admin_conn_to(pb_db) as admin:
        delete_tenant.delete_tenant(admin, world.tenant, langfuse_delete=lambda tenant: None)
    assert left() == 0


def test_second_user_of_the_same_tenant_cannot_clear_the_first_users_verdict(make, pb_db, keys):
    """5.1.3: the route refuses it, and the delete policy of the database checks the tenant and the user."""
    v = Verdicts(make, pb_db, keys, "second_user")
    assert v.send("correct") == DONE
    assert v.send("clear", uid="user_2") == REFUSED
    assert v.rows() == [("user_1", "correct", None)]
    with admin_conn_to(pb_db) as c:
        mode, rule = c.execute("SELECT permissive, qual FROM pg_policies WHERE schemaname = 'phase_b' "
                               "AND tablename = 'verdicts' AND policyname = 'own_delete'").fetchone()
    assert mode == "RESTRICTIVE" and "app.tenant_id" in rule and "app.user_id" in rule, rule


@pytest.mark.parametrize("mutate, first, last", [(labelled, "Feb 3, 2025", "Feb 5, 2025"),
                                                 (comma_euro, "03.02.2025", "05.02.2025")],
                         ids=["point_prefix", "comma_suffix"])
def test_notice_period_has_the_date_format_of_the_client(make, mutate, first, last):
    """Lead e, UI-1: `notices[].period_text` is ready text in the client's locale."""
    world = make(mutate)
    info = policy.get_model(world.manifest)
    user = UserContext(tenant_id=world.tenant, user_id="user_1", roles=[world.role], attributes={})
    event = Event(name="Festival A", kind="festival", start=date(2025, 2, 3), end=date(2025, 2, 5),
                  source="owner", approved=True)
    shown, _ = notices.chosen([event], info, user, world.ir(), date(2025, 2, 1), date(2025, 3, 1))
    assert [n.period_text for n in shown] == [f"{first} to {last}"]


# ================================================================ 8. cases of the review
def test_scope_of_a_relative_period(make, pb_db, keys):
    """ASK-103, ASK-107: "last month" is a bounded period: it is in the scope and gives the previous-period chip."""
    world = make()
    last = TimeRange(kind="relative", unit="month", n=1, anchor="completed", time_dim=DATE)
    card = ok(card_of(world, pb_db, keys, world.ir(time=last)))
    assert "February 2025" in (card.scope_line or ""), (card.scope_line, card.scope_chips)
    assert "February 2025" in card.scope_chips, card.scope_chips
    assert "Same for the previous period" in card.follow_ups, card.follow_ups


@pytest.mark.parametrize("label", ["1234-56-78", "2024-01-01 Promo"])
def test_a_label_that_only_looks_like_a_date_stays(label):
    """UI-1: a category that is no date is shown as it is, and never breaks the answer."""
    assert number_text.date_text(label, None, LocaleConfig()) == label
    assert number_text.date_text("2024-01-01T00:00:00+00:00", None, LocaleConfig()) == "Jan 1, 2024"


def no_grant_no_kpis(doc) -> None:
    no_grant_role(doc)
    h.views(doc)[0]["ext"].pop("default_kpis", None)


def test_me_without_default_measures_lets_in_a_role_with_open_tables(make, pb_db, keys):
    """A role without row grants still asks about the tables without row rules; /me does not refuse it."""
    world = make(no_grant_no_kpis)
    reply = get_me(world, pb_db, keys, tok=ui.token(world, keys, role=w4.ROLE_NONE))
    assert reply.status_code == 200, reply.json()


class SlowOrBroken(Engine):
    def __init__(self, seconds: float):
        super().__init__()
        self.seconds = seconds

    async def read(self, sql, gctx):
        if not self.seconds:
            raise RuntimeError("the warehouse is away")
        await asyncio.sleep(self.seconds)
        return self.newest


@pytest.mark.parametrize("seconds", [0.0, 3.0], ids=["failed_read", "long_read"])
def test_me_answers_without_the_date_when_it_cannot_be_read(make, pb_db, keys, monkeypatch, seconds):
    """Lead f: a failure or a long wait gives null, never an error of /me."""
    monkeypatch.setattr(routes_me, "DATE_WAIT_SECONDS", 0.3)
    world = make()
    deps = deps_of(world, pb_db, keys, [ui.sq(1, plans=[world.ir()])], engine=SlowOrBroken(seconds))
    client = ui.served(pb_db, keys.pub, deps)
    started = time.monotonic()
    reply = client.get("/me", headers={"authorization": f"Bearer {ui.token(world, keys)}"})
    assert (reply.status_code, reply.json()["data_as_of_text"]) == (200, None), reply.json()
    assert time.monotonic() - started < 2.5


def test_alternatives_get_texts_ticks_and_shares(make):
    """4.2, step 18: each other kind of a chart is filled like the chart."""
    world = make()
    info = policy.get_model(world.manifest)

    def spec(kind, columns, rows, **kw):
        return VisualSpec(kind=kind, run_ids=["r"], title="t", subtitle="s", measure=SALES, priority=1,
                          data=VisualData(columns=columns, rows=rows), **kw)

    both, one = [REGION, SALES, UNITS], [REGION, SALES]
    main = spec("bar_h", one, [["code_1", 750.0], ["code_2", 250.0]], dimension=REGION, alternatives=[
        spec("scatter", both, [["code_1", 750.0, 3.0], ["code_2", 250.0, 9.0]], dimension=REGION,
             series=[SALES, UNITS]),
        spec("stacked_bar", [REGION, f"a:{SALES}", f"b:{SALES}"], [["code_1", 900.0, 800.0]], dimension=REGION,
             series=[f"a:{SALES}", f"b:{SALES}"]),
        spec("treemap", one, [["code_1", 750.0], ["code_2", 250.0]], dimension=REGION)])
    run = QueryRun(run_id="r", sub_question_id="sq_1", purpose="breakdown",
                   ir=world.ir(dimensions=[REGION]), sql=None, params=None, statements=1, rows_meta=None,
                   shape="category_breakdown", status="ok")
    shaped = {"r": ShapedRun(run=run, rows=[{REGION: "code_1", SALES: 750.0}, {REGION: "code_2", SALES: 250.0}],
                             subtitle="s", measure_label="Sales A", unit="USD", dimension_label="Region")}
    scatter, stacked, treemap = card_view.visual(info, main, shaped).alternatives
    assert set(scatter.axis_ticks) == {"x", "y"} and scatter.data.text[0][1] == "$750"
    assert max(t.value for t in stacked.axis_ticks["value"]) >= 1700
    assert treemap.data.share_text == ["75%", "25%"]


def test_the_numbers_of_a_benchmark_table_have_ready_texts(make):
    """UI-1, UI-2: the value, the target and the difference have the unit of the measure, the change is a percent."""
    world = make()
    columns = [REGION, SALES, "events_a.target_x", "difference", "difference_pct", "against_target"]
    data = VisualData(columns=columns, rows=[["code_1", 1234.25, 1000, 234.25, 0.23425, "above the target"]])
    card = AnswerCard(sub_question_id="sq_1", question_span="q", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="t:sq_1",
                      tables=[TableSpec(run_id="r_bm", title="t", columns=columns, truncated=False, grand_total=None,
                                        data=data)])
    run = QueryRun(run_id="r", sub_question_id="sq_1", purpose="breakdown", ir=world.ir(dimensions=[REGION]),
                   sql=None, params=None, statements=1, rows_meta=None, shape="category_breakdown", status="ok")
    shaped = {"r": ShapedRun(run=run, rows=[], subtitle="s", measure_label="Sales A", unit="USD",
                             dimension_label="Region")}
    user = UserContext(tenant_id=world.tenant, user_id="user_1", roles=[world.role], attributes={})
    ctx = SimpleNamespace(manifest=world.manifest, user=user)
    (table,) = card_view.fill(ctx, card, [run], shaped).tables
    assert table.data.text == [["code_1", "$1,234.25", "$1,000", "$234.25", "23.43%", "above the target"]]
