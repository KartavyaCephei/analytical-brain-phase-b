"""Step 14 "Conversations", the store and the access record without the routes (handoff/step14-answers.md): the order of
turns that are saved at the same time, the list order, the pages, the search, clarify cards, damaged records.
Expected values are written by hand. Synthetic names only."""
from __future__ import annotations

import threading
import uuid
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest

from phase_b.contracts.plan import (ClarifyOption, CrossFactCombine, DistinctValuesRequest, PlannedSubQuestion)
from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import QueryRun
from phase_b.contracts.ui import TurnRecord
from phase_b.db import connect
from phase_b.db.conversations import DbConversationStore
from phase_b.db.user_scope import user_scope
from phase_b.flow.access import ModelAccess
from tests import ui_common as ui
from tests.fixtures import helpers as h
from tests.test_ui_conversations import (  # noqa: F401
    BLK, BLK_B, ONE_AREA, REGION, TIER, _env, ctx_of, keys, route_card, world)

MEASURE_A, MEASURE_B, MEASURE_C = "events_a.measure_a", "events_a.measure_b", "event_items_a.measure_c"


# ================================================================ harness
def store_of(pb_db):
    return DbConversationStore(lambda: connect.connect_app(pb_db), ModelAccess())


def card_dict(**kw) -> dict:
    return {"sub_question_id": "sq_1", "question_span": "span", "route": "data", "status": "ok", **kw}


def record_of(cid: str, question: str = "q", *, at=ui.NOW, cards=None, **kw) -> TurnRecord:
    return TurnRecord(turn_id=uuid.uuid4().hex, conversation_id=cid, question=question, created_at=at,
                      response={"answers": cards if cards is not None else [card_dict()]}, **kw)


def answer(*cards: AnswerCard) -> TurnResponse:
    zero = dict(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0, warehouse_statements=0,
                cache_hits=0, latency_ms=0, per_step_ms={})
    return TurnResponse(turn_id="t", trace_id="r", turn_summary=None, answers=list(cards),
                        metrics=TurnMetrics(**zero))


def card(route: str = "data", status: str = "ok", **kw) -> AnswerCard:
    return AnswerCard(sub_question_id="sq_1", question_span="span", route=route, status=status, narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="sq_1", **kw)


def planned_of(*irs, **kw) -> dict:
    return {"sq_1": PlannedSubQuestion(sub_question_id="sq_1", question_span="span", route="data",
                                       query_plans=list(irs), purposes=["headline_kpi"] * len(irs), **kw)}


def run_of(ir) -> QueryRun:
    return QueryRun(run_id="r1", sub_question_id="sq_1", purpose="headline_kpi", ir=ir, sql=None, params=None,
                    statements=1, rows_meta=None, shape=None, status="ok")


def changed(ctx, mutate):
    """The same user with a changed model."""
    doc = h.clone(ctx.manifest)
    mutate(doc)
    return replace(ctx, manifest=doc)


# ================================================================ seq: never equal for two turns at the same time
def test_two_connections_never_get_the_same_seq(world, pb_db):
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_same_time")
    start, errors = threading.Barrier(8), []

    def work(i):
        try:
            start.wait()
            store.save(ctx, record_of("c_race", f"q{i}"))
        except Exception as e:      # noqa: BLE001 - shown by the assertion
            errors.append(type(e).__name__)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    page = store.turns_page(ctx, "c_race")
    assert [t["seq"] for t in page["turns"]] == [1, 2, 3, 4, 5, 6, 7, 8]
    (row,), _ = store.list_page(ctx)
    assert (row["turn_count"], row["title"]) == (8, page["turns"][0]["record"]["question"])


def test_the_second_connection_waits_for_the_first(world, pb_db):
    """The first turn is not committed yet when the second one is saved."""
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_wait")
    store.save(ctx, record_of("c_wait", "one"))
    done = threading.Event()

    def second():
        store.save(ctx, record_of("c_wait", "three"))
        done.set()

    with connect.connect_app(pb_db) as conn:
        with user_scope(conn, ctx.tenant_id, "s_wait"):
            conn.execute("UPDATE phase_b.conversations SET turn_count = turn_count + 1 WHERE tenant_id = %s "
                         "AND user_id = %s AND conversation_id = 'c_wait'", (ctx.tenant_id, "s_wait"))
            thread = threading.Thread(target=second)
            thread.start()
            assert not done.wait(0.5)
    thread.join(10)
    assert done.is_set()
    assert [t["seq"] for t in store.turns_page(ctx, "c_wait")["turns"]] == [1, 3]


def test_the_database_refuses_an_equal_seq(world, pb_db, admin_conn):
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_unique")
    store.save(ctx, record_of("c_unique", "one"))
    store.save(ctx, record_of("c_unique", "two"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin_conn.execute("UPDATE phase_b.conversation_turns SET seq = 1 WHERE tenant_id = %s AND user_id = %s",
                           (ctx.tenant_id, "s_unique"))


def test_a_turn_that_is_not_stored_changes_nothing(world, pb_db):
    """The chat row and the turn row are one transaction."""
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_atomic")
    first = record_of("c_atomic", "one")
    store.save(ctx, first)
    with pytest.raises(psycopg.Error):
        store.save(ctx, first)
    (row,), _ = store.list_page(ctx)
    assert row["turn_count"] == 1


# ================================================================ list and pages
def test_the_list_order_is_stable_at_equal_times(world, pb_db):
    """Newest first, then conversation_id; the cursor neither repeats nor skips a chat."""
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_order")
    for cid in ("c_3", "c_1", "c_4", "c_2"):
        store.save(ctx, record_of(cid))
    store.save(ctx, record_of("c_9", at=ui.NOW + timedelta(microseconds=1)))
    store.save(ctx, record_of("c_0", at=ui.NOW - timedelta(days=1)))
    pages, cursor = [], None
    for _ in range(3):
        rows, cursor = store.list_page(ctx, cursor=cursor, limit=2)
        pages.append([r["conversation_id"] for r in rows])
    assert pages == [["c_9", "c_1"], ["c_2", "c_3"], ["c_4", "c_0"]]
    assert cursor is None


@pytest.mark.parametrize("cursor", ["", "x", "é", "bnVsbA", "WzEsMl0", "WyJub3QgYSBkYXRlIiwiYyJd",
                                    "WyIyMDI1LTAxLTAxVDAwOjAwOjAwIiwiYyJd"])
def test_a_bad_cursor_raises_value_error(world, pb_db, cursor):
    """Not base64, null, two numbers, no date, a date without a time zone."""
    with pytest.raises(ValueError) as e:
        store_of(pb_db).list_page(ctx_of(world, pb_db, "s_cursor"), cursor=cursor)
    assert str(e.value) == "bad_cursor"


def test_the_list_row_has_the_last_access_record_and_the_summary(world, pb_db):
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_row")
    store.save(ctx, record_of("c_row", "first", access={"n": 1}))
    store.save(ctx, record_of("c_row", "second", access={"n": 2}, at=ui.NOW + timedelta(hours=1),
                              cards=[card_dict(status="error")]))
    (row,), cursor = store.list_page(ctx)
    assert cursor is None
    assert row == {"conversation_id": "c_row", "title": "first", "saved": False, "turn_count": 2,
                   "last_at": ui.NOW + timedelta(hours=1), "last_access": {"n": 2},
                   "last_summary": {"kind_label": "No answer", "scope_line": None, "value_text": None, "spark": None}}


def test_an_older_page_and_a_chat_that_does_not_exist(world, pb_db):
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_pages")
    for i in range(1, 4):
        store.save(ctx, record_of("c_p", f"q{i}"))
    page = store.turns_page(ctx, "c_p", limit=2)
    assert ([t["seq"] for t in page["turns"]], page["older_before_seq"]) == ([2, 3], 2)
    page = store.turns_page(ctx, "c_p", before_seq=2, limit=2)
    assert ([t["seq"] for t in page["turns"]], page["older_before_seq"]) == ([1], None)
    assert store.turns_page(ctx, "c_p", before_seq=1)["turns"] == []
    assert len(store.turns_page(ctx, "c_p", before_seq=10 ** 30)["turns"]) == 3
    for cid in ("c_none", "c_\x00"):
        assert store.turns_page(ctx, cid) is None and store.set_saved(ctx, cid, True) is None
    assert store.list_page(ctx, q="\x00") == ([], None)
    assert store.set_saved(ctx, "c_p", True) is True and store.set_saved(ctx, "c_p", False) is False


# ================================================================ the summary of the last answer
KPI = {"data": {"columns": ["m"], "rows": [[5]], "text": [["five"]]}}
LINE = {"kind": "line", "measure": "m", "series": [],
        "data": {"columns": ["t", "m", "z"], "rows": [["a", 1, 9], ["b", 2.5, 9]]}}


def _plans(ir, **kw) -> dict:
    return {"sq_1": {"base": None, "rerun": planned_of(ir, **kw)["sq_1"].model_dump(mode="json")}}


@pytest.mark.parametrize("cards, change, label", [
    ([card_dict()], {}, "Number"),
    ([card_dict()], {"time_grain": "month", "dimensions": [REGION]}, "Trend"),
    ([card_dict()], {"dimensions": [REGION]}, "Breakdown"),
    ([card_dict()], {"compare": {"kind": "previous_period"}, "time_grain": "month"}, "Comparison"),
    ([card_dict(route="explain")], None, "Explanation"),
    ([card_dict(route="why")], None, "Explanation"),
    ([card_dict(route="distinct_values")], None, "Values"),
    ([card_dict(route="catalog_overview")], None, "Overview"),
    ([card_dict(status="clarify")], None, "Question back"),
    ([card_dict(status="not_covered")], None, "No answer"),
    ([card_dict(route="acknowledge")], None, "No answer"),
    ([card_dict(status="error"), card_dict(sub_question_id="sq_2", route="explain")], None, "Explanation"),
    ([], None, "No answer")])
def test_kind_label(world, pb_db, cards, change, label):
    uid = "s_" + uuid.uuid4().hex
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, uid)
    plans = _plans(world.ir(**change)) if change is not None else {}
    store.save(ctx, record_of("c", cards=cards, plans=plans))
    (row,), _ = store.list_page(ctx)
    assert row["last_summary"]["kind_label"] == label


@pytest.mark.parametrize("rows, spark", [([["a", 1, 9], ["b", 2.5, 9]], [1.0, 2.5]),
                                         ([["a", 1, 9], ["b", "fewer than 5", 9]], None),
                                         ([["a", 1, 9], ["b", None, 9]], None), ([["a", 1, 9]], None)])
def test_number_and_small_chart(world, pb_db, rows, spark):
    """The text is taken as stored; a chart with a hidden or an unknown point is not drawn."""
    store, ctx = store_of(pb_db), ctx_of(world, pb_db, "s_" + uuid.uuid4().hex)
    line = {**LINE, "data": {**LINE["data"], "rows": rows}}
    store.save(ctx, record_of("c", cards=[card_dict(scope_line="scope", kpi_cards=[KPI], charts=[line])]))
    (row,), _ = store.list_page(ctx)
    got = row["last_summary"]
    assert (got["scope_line"], got["value_text"], got["spark"]) == ("scope", "five", spark)


# ================================================================ the access record
def test_clarify_cards_record_the_members_of_their_options(world, pb_db):
    """Complete plans (route clarify) and partial patches on the plan of the card (route data)."""
    ctx, lost, access = ctx_of(world, pb_db), ctx_of(world, pb_db, roles=[BLK]), ModelAccess()
    whole = ClarifyOption(label="a", ir_patch=world.ir(dimensions=[TIER]).model_dump(mode="json"))
    part = ClarifyOption(label="b", ir_patch={"filters": [{"member": TIER, "op": "eq", "values": ["tier_1"]}]})
    cases = [(card("clarify", "clarify", clarify_options=[whole]), None),
             (card("data", "clarify", clarify_options=[part]), planned_of(world.ir()))]
    for asked, planned in cases:
        record = access.record(ctx, answer(asked), {}, planned)
        assert access.allowed(ctx, record) is True and access.allowed(lost, record) is False
        assert access.allowed(ctx_of(world, pb_db, roles=["role_a"]), record) is False       # labels can be row values
    record = access.record(ctx, answer(card("clarify", "clarify")), {}, {})                  # "ask the full question"
    assert record != {} and access.allowed(lost, record) is True


def test_every_side_of_a_comparison_is_recorded(world, pb_db):
    ctx, access = ctx_of(world, pb_db), ModelAccess()
    one, two = world.ir(), world.ir(measures=[MEASURE_B])
    planned = planned_of(one, two, combine=CrossFactCombine(side_indices=[0, 1]))
    record = access.record(ctx, answer(card()), {"sq_1": [run_of(one)]}, planned)
    assert access.allowed(ctx, record) is True
    assert access.allowed(ctx_of(world, pb_db, roles=[BLK_B]), record) is False


def test_an_explained_word_is_hidden_when_no_linked_member_is_visible(world, pb_db):
    def with_word(doc):
        h.ext_data(doc)["glossary"] = [{"term": "Level", "meaning": "m", "linked": [TIER]}]

    ctx, access = changed(ctx_of(world, pb_db), with_word), ModelAccess()
    lost = changed(ctx_of(world, pb_db, roles=[BLK]), with_word)
    planned = {"sq_1": route_card("explain", explain_members=["term:level"])}
    record = access.record(ctx, answer(card("explain")), {}, planned)
    assert access.allowed(ctx, record) is True and access.allowed(lost, record) is False


def test_an_answer_whose_members_are_not_known_is_hidden(world, pb_db):
    ctx, access = ctx_of(world, pb_db), ModelAccess()
    for route in ("data", "why", "explain", "distinct_values"):
        assert access.allowed(ctx, access.record(ctx, answer(card(route)), {}, {})) is False, route


def test_a_damaged_empty_or_other_version_record_is_hidden(world, pb_db):
    ctx, access = ctx_of(world, pb_db), ModelAccess()
    good = access.record(ctx, answer(card()), {}, planned_of(world.ir(dimensions=[TIER])))
    assert access.allowed(ctx, good) is True
    for key in good:
        assert access.allowed(ctx, {k: v for k, v in good.items() if k != key}) is False, key
    for bad in (None, {}, [], "x", {**good, "version": 2}, {**good, "extra": 1}, {**good, "rows": {}},
                {**good, "areas": []}, {**good, "members": [{"area": "view_a"}]}):
        assert access.allowed(ctx, bad) is False, bad
    nothing = access.record(ctx, answer(card("acknowledge")), {}, {})
    assert nothing["version"] == good["version"] and access.allowed(ctx, nothing) is True


def test_no_role_name_and_no_rule_value_in_the_record(world, pb_db):
    ctx = ctx_of(world, pb_db, roles=["role_a"])
    text = repr(ModelAccess().record(ctx, answer(card()), {}, planned_of(world.ir())))
    assert "events_a" in text
    assert [x for x in ("role_a", "code_1", "code_2") if x in text] == []


def _grant(**kw) -> dict:
    return {"role": "role_a", "dataset": {"parts": ["wh_a", "events_a"]}, "column": "region_code", "op": "in",
            "value_source": "literal", "values": ["code_1", "code_2"], **kw}


def test_the_fingerprint_follows_the_effective_row_rules(world, pb_db):
    """Any table of the area; attributes of the user; not the order or the way a rule is written."""
    access = ModelAccess()

    def with_attribute(doc):
        h.tenant(doc)["row_grants"][0].update(value_source="user_attribute", values=[], attribute="codes")

    def user(ctx, *codes, **more):
        return replace(ctx, user=ctx.user.model_copy(update={"attributes": {"codes": list(codes), **more}}))

    ctx = user(changed(ctx_of(world, pb_db, roles=["role_a"]), with_attribute), "code_1", "code_2")
    record = access.record(ctx, answer(card()), {}, planned_of(world.ir()))
    assert access.allowed(user(ctx, "code_2", "code_1", other=["x"]), record) is True
    assert access.allowed(user(ctx, "code_1"), record) is False
    # the same values, now written in the model
    assert access.allowed(ctx_of(world, pb_db, roles=["role_a"]), record) is True

    # a rule on a table of the area that the answer did not name
    full = ctx_of(world, pb_db)
    record = access.record(full, answer(card()), {}, planned_of(world.ir()))
    deny = _grant(role="role_all", dataset={"parts": ["wh_a", "segments_a"]}, column="tier", op="eq", values=["tier_1"])
    limited = changed(full, lambda d: next(r for r in h.tenant(d)["roles"] if r["name"] == "role_all").update(
        deny_rules=[deny]))
    assert access.allowed(full, record) is True and access.allowed(limited, record) is False


def test_an_open_table_that_leaves_or_joins_the_area_hides_nothing(world, pb_db):
    """CNV-10."""
    ctx, access = ctx_of(world, pb_db), ModelAccess()

    def smaller(doc):
        view = h.views(doc)[0]
        view["datasets"].remove("event_items_a")
        view["measures"].remove(MEASURE_C)

    small = changed(ctx, smaller)
    for before, after in ((ctx, small), (small, ctx)):
        record = access.record(before, answer(card()), {}, planned_of(world.ir()))
        assert access.allowed(after, record) is True


def test_a_limited_table_that_joins_the_area_hides(world, pb_db):
    """CNV-9: the user now has a row limit in this area that the old answer did not have."""
    ctx, access = ctx_of(world, pb_db), ModelAccess()

    def without_items(doc):
        view = h.views(doc)[0]
        view["datasets"].remove("event_items_a")
        view["measures"].remove(MEASURE_C)

    deny = _grant(role="role_all", dataset={"parts": ["wh_a", "event_items_a"]}, column="item_qty", op="eq", values=["1"])
    limited = changed(ctx, lambda d: next(r for r in h.tenant(d)["roles"] if r["name"] == "role_all").update(
        deny_rules=[deny]))
    own = access.record(limited, answer(card()), {}, planned_of(world.ir()))
    assert own and access.allowed(limited, own) is True                     # control: the changed model is valid
    record = access.record(changed(ctx, without_items), answer(card()), {}, planned_of(world.ir()))
    assert access.allowed(ctx, record) is True and access.allowed(limited, record) is False


def test_more_protection_hides_and_less_does_not(world, pb_db):
    access, base = ModelAccess(), ctx_of(world, pb_db)

    def with_pii(**kw):
        return changed(base, lambda d: h.dim_ext(d, "segments_a", "tier").update(**kw))

    levels = [base, with_pii(pii="mask", mask_form="first_letter"), with_pii(pii="mask"),
              with_pii(pii="allow_aggregate_only"), with_pii(pii="hide")]
    for i, before in enumerate(levels):
        record = access.record(before, answer(card()), {}, planned_of(world.ir(dimensions=[TIER])))
        assert [access.allowed(after, record) for after in levels] == [j <= i for j in range(5)], i


def test_a_value_list_and_a_catalog(world, pb_db):
    ctx, access = ctx_of(world, pb_db), ModelAccess()
    asked = DistinctValuesRequest(view="view_a2", dimension=TIER)
    planned = {"sq_1": route_card("distinct_values", distinct_values=asked)}
    record = access.record(ctx, answer(card("distinct_values")), {}, planned)
    assert access.allowed(ctx, record) is True
    assert access.allowed(ctx_of(world, pb_db, roles=[ONE_AREA]), record) is False
    assert access.allowed(ctx_of(world, pb_db, roles=["role_a"]), record) is False
    record = access.record(ctx, answer(card("catalog_overview")), {}, {"sq_1": route_card("catalog_overview")})
    assert access.allowed(ctx_of(world, pb_db, roles=[BLK]), record) is True                 # areas only
    assert access.allowed(ctx_of(world, pb_db, roles=[ONE_AREA]), record) is False


def test_a_filter_on_a_plain_column(world, pb_db):
    """A column that is no member of the area: recorded when the plan names it, not when a default filter adds it."""
    column = "events_a.amount_a"
    flt = {"member": column, "op": "gte", "values": [0]}

    def with_default(doc):
        h.views(doc)[0]["ext"]["default_filters"] = [{"filter": flt, "overridable": False}]

    def blocked(doc):
        with_default(doc)
        next(r for r in h.tenant(doc)["roles"] if r["name"] == "role_all")["column_blocks"] = [column]

    ctx, access = changed(ctx_of(world, pb_db), with_default), ModelAccess()
    lost, ran = changed(ctx, blocked), run_of(world.ir(filters=[flt], measures=["events_a.measure_b"]))
    named = access.record(ctx, answer(card()), {"sq_1": [ran]},
                          planned_of(world.ir(filters=[flt], measures=["events_a.measure_b"])))
    added = access.record(ctx, answer(card()), {"sq_1": [ran]}, planned_of(world.ir(measures=["events_a.measure_b"])))
    assert column in repr(named) and column not in repr(added)
    assert access.allowed(ctx, named) is True and access.allowed(ctx, added) is True
    assert access.allowed(lost, named) is False


# ================================================================ the base of a follow-up
def test_base_turns_have_the_form_of_session_turns(world, pb_db):
    store, access, ctx = store_of(pb_db), ModelAccess(), ctx_of(world, pb_db, "s_base")
    planned = planned_of(world.ir())
    record = access.record(ctx, answer(card()), {}, planned)
    base = world.ir().model_dump(mode="json")
    good = record_of("c", access=record, plans={"sq_1": {"base": base, "rerun": None}})
    store.save(ctx, good)
    store.save(ctx, record_of("c", access=record, cards=[card_dict(status="error")]))        # no data card that ran
    store.save(ctx, record_of("c", access={}))                                               # no access
    (turn,) = store.base_turns(ctx, "c")
    assert (turn["turn_id"], turn["saved_at"]) == (good.turn_id, ui.NOW.isoformat())
    assert (turn["model_version"], turn["policy_hash"]) == (ctx.model_version, ctx.user.policy_hash)
    assert turn["cards"] == [{"sub_question_id": "sq_1", "route": "data", "status": "ok", "label": "span",
                              "base": base, "irs": [base], "runs": []}]
    assert store.base_turns(ctx, "c_none") == [] and store.base_turns(ctx_of(world, pb_db, "s_base2"), "c") == []


def test_a_comparison_is_the_base_without_a_plan(world, pb_db):
    """CNV-14: no older answer takes its place."""
    store, access, ctx = store_of(pb_db), ModelAccess(), ctx_of(world, pb_db, "s_compare")
    record = access.record(ctx, answer(card()), {}, planned_of(world.ir()))
    store.save(ctx, record_of("c", access=record, plans={"sq_1": {"base": world.ir().model_dump(mode="json")}}))
    ir = world.ir(compare={"kind": "previous_period"})
    store.save(ctx, record_of("c", access=record, plans=_plans(ir)))
    (turn,) = store.base_turns(ctx, "c")
    assert turn["cards"][0]["base"] is None and [i["view"] for i in turn["cards"][0]["irs"]] == ["view_a"]
