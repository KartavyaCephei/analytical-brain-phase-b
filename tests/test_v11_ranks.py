"""v1.1 Task 22 (MEA-7, MEA-8): every ranking is made on a complete result, or refused.

Made-up companies and synthetic fixtures only. Expected rows are written by hand, or come from hand-written SQL."""
from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Having, IRv1, Rank, Share, TimeRange
from phase_b.contracts.plan import FollowUpEdit
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.engine import capabilities as cap
from phase_b.engine.base import CompiledQuery
from phase_b.engine.cube.engine import CubeEngine
from phase_b.flow import disclosures
from phase_b.flow.b10_shape import TIME_KEY, Shaper
from phase_b.flow.b14_answer import _notes_of
from phase_b.flow.facts import build_facts
from phase_b.flow.followup import EditRefused, apply_edits
from phase_b.flow.step_shape import _GatewaySource
from phase_b.flow.turn import _not_covered_fields
from phase_b.flow.visuals import build_card_visuals
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures import world4d_shape as w
from tests.fixtures.companies import load_company
from tests.step3b_common import ctx, ref
from tests.test_step4d_shape_step import FakeEngine, _ok, go, make
from tests.test_v11_companies import engine_of, normal, published, warehouses  # noqa: F401 - fixtures
from tests.test_v1_engine import FakeProcess

RUN = asyncio.run
ALL = TimeRange(kind="all_time")
SALES, UNITS, REFUNDED = "order_lines.sales_value", "order_lines.units_sold", "order_lines.refunded_total"
PRODUCT, CHANNEL, PLACED = "products.product_title", "orders.sales_channel", "orders.placed_on"
CAP = LIMITS.gateway_row_limit


def shop_ir(**kw) -> IRv1:
    return IRv1(**{"view": "sales", "measures": [SALES], "dimensions": [CHANNEL, PRODUCT], "time": ALL, **kw})


# the rankings that need a complete result: name -> what is added to the question
KINDS = {"inside_groups": dict(rank=Rank(by=SALES, n=2, partition_by=[CHANNEL])),
         "not_shown": dict(rank=Rank(by=UNITS, n=2)),
         "time_bucket": dict(dimensions=[], time_grain="month", rank=Rank(by=SALES, n=2))}


# ================================================================ the engine: a stub for Cube and for the gateway
def shop_engine(rows=(), model=None):
    """(run, the Cube queries). `rows`: what the warehouse gives, or a function of the query."""
    queries: list[dict] = []

    class Gateway:
        async def run(self, sql, params, context, **kw):
            found = rows(queries[-1]) if callable(rows) else rows
            return SimpleNamespace(rows=list(found), from_cache=False, executed_sql=sql)

    company = load_company("shop", None)
    engine = CubeEngine(FakeProcess(), lambda: Gateway())
    engine.register("t1", 1, model or company.model)

    def _compile(query, view, user, context, plan=None):
        queries.append(query)
        members = [*query["dimensions"], *query["measures"]]
        ids = tuple(m.split(".", 1)[1].replace("__", ".", 1) for m in members)
        return CompiledQuery("SELECT 1", [], "postgres", [view], ids)

    engine._compile = _compile
    usr = company.users["all"].model_copy(update={"tenant_id": "t1"})
    return (lambda ir: RUN(engine.run(ir, usr, ctx("t1")))), queries


def test_a_measure_that_is_not_shown_is_added_to_the_query_and_orders_it():
    run, queries = shop_engine([("web", "Camp mug", 5, 3)])
    res = run(shop_ir(rank=Rank(by=UNITS, n=2)))
    assert (res.status, res.columns) == ("ok", [CHANNEL, PRODUCT, SALES, UNITS])        # B10 ranks, then removes it
    assert queries[0]["measures"] == ["sales.order_lines__sales_value", "sales.order_lines__units_sold"]
    assert queries[0]["order"][0] == ["sales.order_lines__units_sold", "desc"]
    run(shop_ir(measures=[SALES, UNITS], rank=Rank(by=UNITS, n=2)))
    assert queries[1]["measures"] == queries[0]["measures"]                                     # not added twice


@pytest.mark.parametrize("kind", KINDS)
def test_a_cut_result_is_refused_never_ranked_wrong(kind):
    ir = shop_ir(**KINDS[kind])
    width = len(ir.dimensions) + (2 if kind == "not_shown" else 1)
    run, _ = shop_engine([("x",) * width] * CAP)
    res = run(ir)
    assert (res.status, res.error_code, res.rows, res.columns) == ("not_covered", "rank_incomplete", [], [])
    assert res.sql                                                                      # the statement did run
    run, _ = shop_engine([("x",) * width] * (CAP - 1))
    assert run(ir).status == "ok"                                                       # exactly full is complete
    assert disclosures.NOT_SUPPORTED["rank_incomplete"]
    assert _not_covered_fields("rank_incomplete", None)["not_covered_reason"] == "rank_incomplete"      # on the card


def test_a_plain_top_n_of_a_cut_result_stays_as_it_was():
    run, _ = shop_engine([("web", "x", 1)] * CAP)
    res = run(shop_ir(rank=Rank(by=SALES, n=2)))
    assert res.status == "ok" and res.truncated


def test_the_currency_of_a_measure_that_is_not_shown_is_guarded_and_removed():
    """Only the hidden measure has a currency column. The group filter hides a second currency from the first result."""
    model = h.clone(load_company("shop", None).model)
    h.ext_data(h.metric(model, "order_lines", "refunded_total"))["currency_column"] = "sku"
    hidden = Rank(by=REFUNDED, n=1)

    def rows(currencies):
        return lambda query: [("web", "a", 5, 1, currencies[0], currencies[0], 0),
                              ("web", "b", 4, 2, currencies[1], currencies[1], 0)]

    res = shop_engine(rows(("AUD", "AUD")), model)[0](shop_ir(rank=hidden))
    assert res.columns == [CHANNEL, PRODUCT, SALES, REFUNDED] and res.rows[0] == ("web", "a", 5, 1)
    res = shop_engine(rows(("AUD", "NZD")), model)[0](shop_ir(rank=hidden))
    assert (res.status, res.error_code, res.rows, res.columns) == ("not_covered", "mixed_currency", [], [])

    run, queries = shop_engine(
        lambda query: [("web", "a", 5, 1, "AUD", "AUD", 0)] if query["dimensions"] else [(9, 3, "AUD", "NZD", 0)], model)
    res = run(shop_ir(rank=hidden, having=[Having(measure=SALES, op="gt", values=[4])]))
    assert (res.status, res.error_code, len(queries)) == ("not_covered", "mixed_currency", 2)


SHARE = Share(measure=SALES, by=PRODUCT)
REFUSED = [(dict(rank=Rank(by=SALES, n=2, partition_by=["products.category_code"])), cap.RANK_GROUP_NOT_SHOWN),
           (dict(rank=Rank(by=SALES, n=2, partition_by=[PLACED])), cap.RANK_GROUP_NOT_SHOWN),       # no bucket
           (dict(rank=Rank(by=SALES, n=2, partition_by=[CHANNEL]), share=SHARE), cap.RANK_WITH_SHARE),
           (dict(rank=Rank(by=SALES, n=2), share=SHARE, time_grain="month"), cap.RANK_WITH_SHARE),
           (dict(rank=Rank(by="diff", n=2)), cap.RANK_BY_DERIVED)]


@pytest.mark.parametrize("extra,code", REFUSED)
def test_a_ranking_that_is_not_built_is_refused_before_any_request(extra, code):
    run, queries = shop_engine()
    res = run(shop_ir(**extra))
    assert (res.status, res.error_code, queries) == ("not_covered", code, [])
    assert disclosures.NOT_SUPPORTED[code]


def test_a_ranking_by_something_that_is_no_measure_is_an_error():
    run, queries = shop_engine()
    res = run(shop_ir(rank=Rank(by=PRODUCT, n=2)))
    assert (res.status, res.error_code, queries) == ("error", "rank_by_unknown", [])


def test_the_month_of_the_grouping_is_a_group_to_rank_in():
    run, queries = shop_engine([("2025-02-01", "a", 1)])
    assert run(shop_ir(time_grain="month", rank=Rank(by=SALES, n=1, partition_by=[PLACED]))).status == "ok"


# ================================================================ B10: the cut, on synthetic rows
D, D2, M, M2 = w.dim_of("alpha"), w.W["alpha"].other_dim, w.measure("alpha"), "events_a.measure_b"
T = w.W["alpha"].fact + "." + w.W["alpha"].time_field


def shaped(ir, rows, columns, total=None):
    step, context, gctx = make(FakeEngine(results=[_ok([(total,)], [M])] if total is not None else []))
    return RUN(go(step, context, gctx, ir, rows, columns))


def values(out, *keys):
    return [tuple(r[k] for k in keys) for r in out.rows]


def ranked(**kw):
    """Two groups; "south" has fewer rows than n and comes first in the engine order."""
    rank = Rank(**{"by": M, "n": 2, "partition_by": [D2], **kw.pop("rank", {})})
    rows = [("a", "south", 9.0), ("b", "north", 8.0), ("c", "north", 7.0), ("d", "north", 7.0), ("e", "north", 1.0)]
    return shaped(w.make_ir("alpha", dimensions=[D, D2], rank=rank, **kw), rows, [D, D2, M])


@pytest.mark.parametrize("mode,n,direction,kept,ties", [
    ("rank", 2, "desc", ["b", "c", "d", "a"], True), ("rank", 3, "desc", ["b", "c", "d", "a"], False),
    ("dense_rank", 2, "desc", ["b", "c", "d", "a"], True), ("row_number", 2, "desc", ["b", "c", "a"], False),
    ("rank", 1, "asc", ["e", "a"], False)])
def test_the_top_n_of_each_group(mode, n, direction, kept, ties):
    out = ranked(rank=dict(rank_mode=mode, n=n, direction=direction))
    assert [r[D] for r in out.rows] == kept                                     # one group after the other
    meta = out.run.rows_meta
    assert (meta.row_count, meta.ties_extend_beyond_n) == (len(kept), ties)     # counted in each group
    says = disclosures.TEXTS["rank_ties"].format(v=n)
    assert (says in _notes_of([out.run], w.ctx("alpha"))) is ties


def test_the_groups_follow_the_asked_order():
    assert [r[D] for r in ranked(order_by=[(D2, "desc")]).rows] == ["a", "b", "c", "d"]


def test_blanks_fill_free_places_only():
    ir = w.make_ir("alpha", dimensions=[D], rank=Rank(by=M, n=2))
    out = shaped(ir, [("x", None), ("y", None), ("a", 5.0)], [D, M])
    assert values(out, D) == [("a",), ("x",)] and not out.run.rows_meta.ties_extend_beyond_n


def test_blanks_left_out_do_not_prove_that_a_cut_result_was_complete():
    """The database may put blanks first: a value that ties with the last one can be behind the cut."""
    ir = w.make_ir("alpha", dimensions=[D], rank=Rank(by=M, n=2))
    run = w.run_for(ir, [{}] * 3, truncated=True)
    step, context, gctx = make(FakeEngine())
    out = RUN(step.shape(context, gctx, run, [("x", None), ("a", 5.0), ("b", 4.0)], [D, M], w.resolved_of(ir)))
    assert out.run.rows_meta.truncated is True


def test_the_measure_that_is_not_shown_ranks_and_is_removed():
    ir = w.make_ir("alpha", dimensions=[D], rank=Rank(by=M2, n=2))
    out = shaped(ir, [("c", 1.0, 9), ("a", 7.0, 8), ("b", 3.0, 2)], [D, M, M2])
    assert out.rows == [{D: "c", M: 1.0}, {D: "a", M: 7.0}]
    assert M2 not in {c.key for c in out.columns}
    info = policy.get_model(w.ctx("alpha").manifest)
    assert not {f.kind for f in build_facts(info, [out], limit=100)} & {"rank", "largest"}      # not the order of M
    all_rows = shaped(ir.model_copy(update={"rank": Rank(by=M2, n=5)}), [("c", 1.0, 9), ("a", 7.0, 8)], [D, M, M2])
    assert "rank" not in {f.kind for f in build_facts(info, [all_rows], limit=100)}             # nothing was cut


def test_a_missing_rank_column_is_an_error_not_an_uncut_result():
    out = shaped(w.make_ir("alpha", dimensions=[D], rank=Rank(by=M2, n=1)), [("a", 1.0), ("b", 2.0)], [D, M])
    assert (out.run.status, out.run.error_code, out.rows) == ("error", "rank_by_not_in_rows", [])


MONTHS = [date(2025, 1, 1), date(2025, 3, 1), date(2025, 5, 1)]


@pytest.mark.parametrize("time_dim", [T, None])
def test_the_best_months_keep_their_bucket_and_no_month_comes_back_as_zero(time_dim):
    time = TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 6, 1), time_dim=time_dim)
    ir = w.make_ir("alpha", time=time, time_grain="month", rank=Rank(by=M2, n=2))
    out = shaped(ir, list(zip(MONTHS, (1.0, 2.0, 3.0), (5, 9, 7))), [T, M, M2])
    assert out.rows == [{TIME_KEY: "2025-03-01", M: 2.0}, {TIME_KEY: "2025-05-01", M: 3.0}]
    assert out.run.rows_meta.gap_filled_buckets == [] and out.run.rows_meta.partial_period_buckets == ["2025-05-01"]
    assert disclosures.TEXTS["rank_periods"] in _notes_of([out.run], w.ctx("alpha"))


def test_the_best_of_each_month():
    time = TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 6, 1), time_dim=T)
    ir = w.make_ir("alpha", dimensions=[D], time=time, time_grain="month", rank=Rank(by=M, n=1, partition_by=[T]))
    out = shaped(ir, [("a", MONTHS[1], 9.0), ("b", MONTHS[1], 8.0), ("b", MONTHS[0], 7.0), ("a", MONTHS[0], 2.0)],
                 [D, T, M])
    assert values(out, TIME_KEY, D) == [("2025-01-01", "b"), ("2025-03-01", "a")]
    card = build_card_visuals([out])
    assert card.charts == [] and card.tables[0].columns == [D, TIME_KEY, M]     # one bar for each row would repeat names


def test_a_share_keeps_the_ties_and_divides_by_the_total_before_the_cut():
    ir = w.make_ir("alpha", dimensions=[D], rank=Rank(by=M2, n=2), share=Share(measure=M, by=D))
    rows = [("a", 40.0, 9), ("b", 20.0, 7), ("c", 10.0, 7), ("d", 30.0, 1)]
    out = shaped(ir, rows, [D, M, M2], total=100.0)
    others = policy.get_model(w.ctx("alpha").manifest).tenant.locale.remainder_label
    assert out.rows == [{D: "a", M: 40.0, "share": 0.4}, {D: "b", M: 20.0, "share": 0.2},
                        {D: "c", M: 10.0, "share": 0.1}, {D: others, M: 30.0, "share": 0.3}]
    assert out.run.rows_meta.ties_extend_beyond_n is True
    found = build_facts(policy.get_model(w.ctx("alpha").manifest), [out], limit=100)
    assert [f.subject[0][1] for f in found if f.kind == "value" and f.label == "remainder"] == [others]
    row_number = ir.model_copy(update={"rank": Rank(by=M2, n=2, rank_mode="row_number")})
    assert values(shaped(row_number, rows, [D, M, M2], total=100.0), D, M) == [("a", 40.0), ("b", 20.0), (others, 40.0)]


def test_a_rank_inside_groups_gives_no_rank_over_all_groups():
    ir = w.make_ir("alpha", dimensions=[D, D2], rank=Rank(by=M, n=5, partition_by=[D2]))
    out = shaped(ir, [("a", "south", 9.0), ("b", "north", 8.0)], [D, D2, M])
    kinds = {f.kind for f in build_facts(policy.get_model(w.ctx("alpha").manifest), [out], limit=100)}
    assert "value" in kinds and not kinds & {"rank", "gap_to_next"}


def test_a_ranked_joined_result_is_not_cut_again_and_says_that_ties_gave_more_rows():
    ir = w.make_ir("alpha", dimensions=[D], rank=Rank(by=M, n=1))
    out = shaped(ir, [("a", 1.0, 5.0, 1), ("b", 1.0, 6.0, 1)], [D, f"a:{M}", f"b:{M}", "rank"])
    assert len(out.rows) == 2 and out.run.rows_meta.ties_extend_beyond_n is True


def test_a_follow_up_cannot_change_what_is_ranked():
    with pytest.raises(EditRefused):
        apply_edits(shop_ir(rank=Rank(by=SALES, n=5)), [FollowUpEdit(op="set_time_grain", grain="month")])


# ================================================================ the real engine against RANK() in hand-written SQL
LINES = ("wh_shop.order_lines l JOIN wh_shop.orders o ON o.order_no = l.order_no "
         "JOIN wh_shop.products p ON p.sku = l.sku")
MONTH = "date_trunc('month', o.placed_on)::date::text"
YEAR = TimeRange(kind="absolute", start=date(2025, 2, 1), end=date(2025, 6, 1))      # every order of the shop
RANK_SQL = {     # case -> question, columns, SQL
    "inside_groups": (
        dict(rank=Rank(by=SALES, n=2, partition_by=[CHANNEL])), [CHANNEL, PRODUCT, SALES],
        "SELECT c, p, v FROM (SELECT o.sales_channel c, p.product_title p, SUM(l.line_value) v, RANK() OVER (PARTITION BY "
        f"o.sales_channel ORDER BY SUM(l.line_value) DESC) r FROM {LINES} GROUP BY 1, 2) q WHERE r <= 2"),
    "after_a_group_filter": (
        dict(rank=Rank(by=SALES, n=1, direction="asc", partition_by=[CHANNEL]),
             having=[Having(measure=SALES, op="gt", values=[100])]), [CHANNEL, PRODUCT, SALES],
        "SELECT c, p, v FROM (SELECT o.sales_channel c, p.product_title p, SUM(l.line_value) v, RANK() OVER (PARTITION BY "
        f"o.sales_channel ORDER BY SUM(l.line_value)) r FROM {LINES} GROUP BY 1, 2 HAVING SUM(l.line_value) > 100) q "
        "WHERE r <= 1"),
    "not_shown": (
        dict(dimensions=[PRODUCT], rank=Rank(by=UNITS, n=3)), [PRODUCT, SALES],
        "SELECT p, v FROM (SELECT p.product_title p, SUM(l.line_value) v, RANK() OVER (ORDER BY SUM(l.units) DESC) r "
        f"FROM {LINES} GROUP BY 1) q WHERE r <= 3"),
    "each_month": (
        dict(dimensions=[PRODUCT], time=YEAR, time_grain="month", rank=Rank(by=UNITS, n=1, partition_by=[PLACED])),
        [TIME_KEY, PRODUCT, SALES],
        f"SELECT m, p, v FROM (SELECT {MONTH} m, p.product_title p, SUM(l.line_value) v, RANK() OVER (PARTITION BY {MONTH} "
        f"ORDER BY SUM(l.units) DESC) r FROM {LINES} GROUP BY 1, 2) q WHERE r <= 1"),
    "months": (
        dict(dimensions=[], time=YEAR, time_grain="month", rank=Rank(by=SALES, n=2, direction="asc")), [TIME_KEY, SALES],
        f"SELECT m, v FROM (SELECT {MONTH} m, SUM(l.line_value) v, RANK() OVER (ORDER BY SUM(l.line_value)) r "
        f"FROM {LINES} GROUP BY 1) q WHERE r <= 2"),
}


@pytest.mark.parametrize("case", RANK_SQL)
def test_the_ranked_rows_equal_the_hand_written_sql(warehouses, published, pb_db, case):               # noqa: F811
    dsn, pub = warehouses("shop"), published("shop")
    extra, columns, sql = RANK_SQL[case]
    ir, usr = shop_ir(**extra), load_company("shop", None).users["all"]
    with engine_of(dsn, pb_db, pub) as engine:
        res = RUN(engine.run(ir, usr, ctx(pub.tenant, pub.version)))
    assert res.status == "ok", res
    context, resolved = SimpleNamespace(manifest=pub.manifest, user=usr), w.resolved_of(ir)
    run = QueryRun(run_id="r1", sub_question_id="q1", purpose="breakdown", ir=ir, sql=None, params=None, statements=1,
                   shape=None, status="ok", rows_meta=RowsMeta(row_count=len(res.rows), truncated=False, grand_total=None))
    out = Shaper(context, _GatewaySource(engine, context, None, None, resolved, res.rows, res.columns)).shape(run, resolved)
    expected = normal(ref(dsn, sql))
    assert expected and normal(values(out, *columns)) == expected
    assert set(out.rows[0]) == set(columns)                                     # no hidden column
