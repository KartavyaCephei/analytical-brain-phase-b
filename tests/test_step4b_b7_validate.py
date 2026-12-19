"""Step 4b, B7 validate (plan "Step 4b detailed plan" section 5; spec 3.1 B7, 1.4, 4.4, 7A,
8.2, SEC-8, SEC-14, L9). All data tests run on F-alpha and F-beta. No LLM call, no warehouse:
the context is built from the fixture model documents; only security_audit rows touch the
throw-away test database."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import typing

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Compare, Filter, Having, Rank, TimeRange
from phase_b.contracts.plan import (ClarifyOption, CrossFactCombine, DistinctValuesRequest,
                                    NotCoveredReason)
from phase_b.db import connect
from phase_b.flow import b7_validate as b7
from tests.fixtures import world4b_validate as w

TURN = "turn_4b7"
AUDIT_KEYS = {"code", "turn_id", "sub_question_id_sha256", "denied_sides", "members", "views"}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _audit(app_conn, ctx) -> list[tuple]:
    with connect.tenant_scope(app_conn, ctx.tenant_id):
        return app_conn.execute(
            "SELECT event, user_id, payload FROM phase_b.security_audit ORDER BY id").fetchall()


def _run(app_conn, ctx, sq):
    return b7.validate(app_conn, ctx, sq, turn_id=TURN)


def _base(name, *mutations):
    doc = w.doc_of(name)
    out = [m(doc, name) for m in mutations]
    return doc, out


def _ctx(doc, name, *roles, **kw):
    return w.ctx_of(doc, *(roles or (w.W[name].all_rows_role,)), **kw)


def _two_side(name, ops, *, m0=None, m1=None, d0=(), d1=(), g0=None, g1=None, v1=None,
              row_level=False, extra=None, extra_purposes=None, shared=()):
    x = w.W[name]
    plans = [w.ir(x.view, [m0 or x.measure], dimensions=list(d0), time_grain=g0),
             w.ir(v1 or x.view + w.SECOND, [m1 or x.measure], dimensions=list(d1),
                  time_grain=g1)]
    purposes = ["cross_view_side", "cross_view_side"]
    if extra:
        plans += extra
        purposes += extra_purposes
    return w.card(plans=plans, purposes=purposes,
                  combine=CrossFactCombine(side_indices=[0, 1], ops=ops,
                                           shared_dimensions=list(shared),
                                           row_level_requested=row_level))


# ====================== baseline ok ======================
def test_ok_single_plan(app_conn, name):
    doc, _ = _base(name)
    ctx = _ctx(doc, name)
    x = w.W[name]
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.dim])]))
    assert (r.status, r.code, r.statements, r.dispatch) == ("ok", None, 1, None)
    assert _audit(app_conn, ctx) == []


def test_zero_statement_routes_ok(app_conn, name):
    doc, _ = _base(name)
    ctx = _ctx(doc, name)
    for route in ("catalog_overview", "acknowledge"):
        r = _run(app_conn, ctx, w.card(route=route))
        assert (r.status, r.statements) == ("ok", 0)
    x = w.W[name]
    r = _run(app_conn, ctx, w.card(route="explain", explain_members=[x.measure, "view:" + x.view]))
    assert (r.status, r.statements) == ("ok", 0)


# ====================== 1. policy ======================
def test_policy_unknown_view_denied_with_one_audit_row(app_conn, name):
    doc, _ = _base(name)
    ctx = _ctx(doc, name)
    x = w.W[name]
    r = _run(app_conn, ctx, w.card(plans=[w.ir("view_missing", [x.measure])]))
    assert r.status == "policy_denied" and r.code == "view_not_allowed"
    assert r.detail == b7.POLICY_TEXT and r.dispatch is None
    rows = _audit(app_conn, ctx)
    assert [(e, u) for e, u, _ in rows] == [("policy_denied", "user_1")]
    assert rows[0][2]["code"] == "view_not_allowed"
    assert rows[0][2]["views"] == []          # an unknown view name is not echoed


def test_policy_column_blocked_member(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    ok = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.other_dim])]))
    assert ok.status == "ok"
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.dim])]))
    assert (r.status, r.code) == ("policy_denied", "member_not_allowed")
    rows = _audit(app_conn, ctx)
    assert len(rows) == 1 and rows[0][2]["members"] == [x.dim]


@pytest.mark.parametrize("where", ["filter", "having_rank", "order_by", "share", "compare_right",
                                   "time_dim", "distinct_values", "distinct_filter", "explain"])
def test_policy_blocked_member_everywhere(app_conn, name, where):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    blocked_f = Filter(member=x.dim, op="eq", values=["v_1"])
    if where == "filter":
        sq = w.card(plans=[w.ir(x.view, [x.measure], filters=[blocked_f])])
    elif where == "having_rank":
        sq = w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.other_dim],
                                rank=Rank(by=x.measure, n=5, partition_by=[x.dim]))])
    elif where == "order_by":
        sq = w.card(plans=[w.ir(x.view, [x.measure], order_by=[(x.dim, "asc")])])
    elif where == "share":
        sq = w.card(plans=[w.ir(x.view, [x.measure],
                                share={"measure": x.measure, "by": x.dim})])
    elif where == "compare_right":
        sq = w.card(plans=[w.ir(x.view, [x.measure], compare=Compare(
            kind="segments", filter_left=[Filter(member=x.other_dim, op="eq", values=["v"])],
            filter_right=[blocked_f], ops=["diff"]))])
    elif where == "time_dim":
        sq = w.card(plans=[w.ir(x.view, [x.measure], time=TimeRange(
            kind="all_time", time_dim=x.dim))])
    elif where == "distinct_values":
        sq = w.card(route="distinct_values",
                    distinct_values=DistinctValuesRequest(view=x.view, dimension=x.dim))
    elif where == "distinct_filter":
        sq = w.card(route="distinct_values", distinct_values=DistinctValuesRequest(
            view=x.view, dimension=x.other_dim, filters=[blocked_f]))
    else:
        sq = w.card(route="explain", explain_members=[x.measure, x.dim])
    r = _run(app_conn, ctx, sq)
    assert r.status == "policy_denied", where
    assert len(_audit(app_conn, ctx)) == 1


def test_policy_sec14_one_compare_side_denied(app_conn, name):
    doc, (v2,) = _base(name, w.v_second_view)
    w.v_role_one_view(doc, name)
    ctx_all = _ctx(doc, name)
    ok = _run(app_conn, ctx_all, _two_side(name, ["diff", "ratio"]))
    assert ok.status == "ok" and ok.dispatch.case == 1
    ctx = _ctx(doc, name, w.ROLE_ONE)
    r = _run(app_conn, ctx, _two_side(name, ["diff", "ratio"]))
    assert (r.status, r.code) == ("policy_denied", "view_not_allowed")
    assert r.denied_sides == (1,) and r.dispatch is None and r.statements == 0
    rows = _audit(app_conn, ctx)
    assert len(rows) == 1
    assert rows[0][2]["denied_sides"] == [1] and rows[0][2]["views"] == [v2]


def test_policy_clarify_option_patch_checked(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    good = ClarifyOption(label="o1", ir_patch={"view": x.view, "measures": [x.measure],
                                               "dimensions": [x.other_dim]})
    bad = ClarifyOption(label="o2", ir_patch={"view": x.view, "measures": [x.measure],
                                              "dimensions": [x.dim]})
    r = _run(app_conn, ctx, w.card(route="clarify", clarify_question="q", clarify_options=[good]))
    assert r.status == "clarify"
    r = _run(app_conn, ctx, w.card(route="clarify", clarify_question="q",
                                   clarify_options=[good, bad]))
    assert r.status == "policy_denied"
    assert len(_audit(app_conn, ctx)) == 1


def test_audit_payload_codes_and_ids_only(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.dim],
                                           filters=[Filter(member=x.dim, op="eq",
                                                           values=["secret_value_1"])])]))
    (_, _, payload), = _audit(app_conn, ctx)
    assert set(payload) == AUDIT_KEYS
    blob = json.dumps(payload)
    assert "secret_value_1" not in blob and "span_placeholder" not in blob
    assert payload["turn_id"] == TURN and payload["sub_question_id_sha256"] == _sha("sq_1")


def test_audit_payload_hashes_untrusted_sub_question_id(app_conn, name):
    """sub_question_id is an LLM string: only its sha256 is stored (like B5 state ids)."""
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    hostile = "show me salary of John Smith"
    sq = w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.dim])]).model_copy(
        update={"sub_question_id": hostile})
    assert _run(app_conn, ctx, sq).status == "policy_denied"
    (_, _, payload), = _audit(app_conn, ctx)
    blob = json.dumps(payload)
    assert hostile not in blob and "John Smith" not in blob and "sub_question_id" not in payload
    assert payload["sub_question_id_sha256"] == _sha(hostile)


def test_policy_denial_does_not_block_sibling(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    denied = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.dim])]))
    sibling = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure])]))
    assert (denied.status, sibling.status) == ("policy_denied", "ok")


# ====================== 2. PII ======================
@pytest.mark.parametrize("where", ["dimensions", "filters", "distinct_values",
                                   "distinct_filter"])
def test_pii_hide_refused(app_conn, name, where):
    doc, _ = _base(name)
    pii = w.pii_dim(doc, name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    f = Filter(member=pii, op="eq", values=["v_1"])
    sq = {
        "dimensions": lambda: w.card(plans=[w.ir(x.view, [x.measure], dimensions=[pii])]),
        "filters": lambda: w.card(plans=[w.ir(x.view, [x.measure], filters=[f])]),
        "distinct_values": lambda: w.card(route="distinct_values", distinct_values=(
            DistinctValuesRequest(view=x.view, dimension=pii))),
        "distinct_filter": lambda: w.card(route="distinct_values", distinct_values=(
            DistinctValuesRequest(view=x.view, dimension=x.dim, filters=[f]))),
    }[where]()
    r = _run(app_conn, ctx, sq)
    assert (r.status, r.code, r.detail) == ("policy_denied", "pii_hidden", b7.PII_TEXT)
    rows = _audit(app_conn, ctx)
    assert len(rows) == 1 and rows[0][2]["code"] == "pii_hidden"


def test_pii_negative_cases(app_conn, name):
    doc, _ = _base(name)
    pii = w.pii_dim(doc, name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, w.card(route="distinct_values", distinct_values=(
        DistinctValuesRequest(view=x.view, dimension=x.dim))))
    assert (r.status, r.statements) == ("ok", 1)
    # a definition is not a value: explain of the PII dimension is allowed
    r = _run(app_conn, ctx, w.card(route="explain", explain_members=[pii]))
    assert r.status == "ok"
    assert _audit(app_conn, ctx) == []


# ====================== 3. deferred features ======================
def _m_retail(doc, name):
    h_cal = w.h.tenant(doc)["calendar"]
    h_cal["type"] = "4-4-5"


def _m_kanon(doc, name):
    w.h.tenant(doc)["min_group_size"] = 5


def _m_first(doc, name):
    w.v_semi_additive(doc, w.W[name].measure, "first")


def _m_avg(doc, name):
    w.v_semi_additive(doc, w.W[name].measure, "avg")


def _m_mask(doc, name):
    ds, f = w.W[name].dim.split(".")
    w.v_pii(doc, ds, f, "mask")


@pytest.mark.parametrize("mut,field", [
    (_m_retail, "retail_calendar"), (_m_kanon, "k_anonymity"),
    (_m_first, "semi_additive_first"), (_m_avg, "semi_additive_avg"), (_m_mask, "pii_mask")])
def test_deferred_feature_refused(app_conn, name, mut, field):
    doc, _ = _base(name, mut)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], dimensions=[x.dim])]))
    assert (r.status, r.code, r.detail) == ("not_covered", "deferred_feature",
                                            f"deferred_feature:{field}")
    assert _audit(app_conn, ctx) == []


def test_deferred_only_when_used(app_conn, name):
    doc, _ = _base(name, _m_first, _m_mask)
    x = w.W[name]
    ctx = _ctx(doc, name)
    # the first-rule measure and the masked dimension are not used
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure_2],
                                               dimensions=[x.other_dim])]))
    assert r.status == "ok"
    # built rule `last` is not deferred
    doc2, _ = _base(name)
    w.v_semi_additive(doc2, x.measure, "last")
    r = _run(app_conn, _ctx(doc2, name), w.card(plans=[w.ir(x.view, [x.measure])]))
    assert r.status == "ok"


# ====================== 4. contract gaps ======================
def test_contract_gaps(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    ctx = _ctx(doc, name)
    p0, p1 = w.ir(x.view, [x.measure]), w.ir(x.view + w.SECOND, [x.measure])
    two = dict(plans=[p0, p1], purposes=["cross_view_side"] * 2)
    cases = {
        "side_index_out_of_range": w.card(**two, combine=CrossFactCombine(
            side_indices=[0, 5], baseline_side_index=0)),
        "side_indices_not_unique": w.card(**two, combine=CrossFactCombine(
            side_indices=[0, 0], baseline_side_index=0)),
        "combine_not_on_data": w.card(route="why", **two, combine=CrossFactCombine(
            side_indices=[0, 1])),
        "distinct_values_wrong_route": w.card(plans=[p0], distinct_values=(
            DistinctValuesRequest(view=x.view, dimension=x.dim))),
        "explain_members_wrong_route": w.card(plans=[p0], explain_members=[x.measure]),
        "explain_members_missing": w.card(route="explain"),
        "clarify_options_wrong_route": w.card(plans=[p0], clarify_options=[
            ClarifyOption(label="o", ir_patch={})]),
        "clarify_patch_invalid": w.card(route="clarify", clarify_question="q", clarify_options=[
            ClarifyOption(label="o", ir_patch={"view": x.view, "measures": []})]),
        "not_covered_reason_wrong_route": w.card(plans=[p0],
                                                 not_covered_reason="detail_list_v1_1"),
        "filter_on_measure": w.card(plans=[w.ir(x.view, [x.measure], filters=[
            Filter(member=x.measure_2, op="gt", values=[1])])]),
    }
    for code, sq in cases.items():
        r = _run(app_conn, ctx, sq)
        assert (r.status, r.code) == ("error", code), code
    assert _audit(app_conn, ctx) == []


def test_clarify_patch_on_base_ir(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    base = w.ir(x.view, [x.measure])
    sq = w.card(route="clarify", clarify_question="q",
                clarify_options=[ClarifyOption(label="o", ir_patch={"dimensions": [x.dim]})])
    assert b7.validate(app_conn, ctx, sq, turn_id=TURN, clarify_base=base).status == "clarify"
    # without a base the partial patch is not an IR
    assert (_run(app_conn, ctx, sq).status, _run(app_conn, ctx, sq).code) == (
        "error", "clarify_patch_invalid")


# ====================== 5. row-level fact filter ======================
def test_row_level_fact_filter(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    ok = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], filters=[
        Filter(member=x.num_filterable, op="gt", values=[10])])]))
    assert ok.status == "ok"
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], filters=[
        Filter(member=x.num_plain, op="gt", values=[10])])]))
    assert (r.status, r.code) == ("not_covered", "row_level_fact_filter_v1_1")


def test_row_filterable_flag_removed_by_mutation(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    ds, f = x.num_filterable.split(".")
    w.h.ext_data(w.h.field(doc, ds, f))["field"]["row_filterable"] = False
    r = _run(app_conn, _ctx(doc, name), w.card(plans=[w.ir(x.view, [x.measure], filters=[
        Filter(member=x.num_filterable, op="gt", values=[10])])]))
    assert (r.status, r.code) == ("not_covered", "row_level_fact_filter_v1_1")


# ====================== 6. cross-view ======================
def test_closed_operator_set(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    ctx = _ctx(doc, name)
    sq = _two_side(name, ["diff"])
    bad = CrossFactCombine.model_construct(side_indices=[0, 1], shared_dimensions=[],
                                           ops=["product"], missing_key_policy="keep_null",
                                           baseline_side_index=1, row_level_requested=False)
    sq = sq.model_copy(update={"combine": bad})
    r = _run(app_conn, ctx, sq)
    assert (r.status, r.code) == ("not_covered", "custom_cross_fact_formula_v1_1")


@pytest.mark.parametrize("op,expected", [("diff", "unit_mismatch"), ("abs_diff", "unit_mismatch"),
                                         ("pct_diff", "unit_mismatch"), ("sum", "unit_mismatch"),
                                         ("ratio", "ok")])
def test_unit_rules(app_conn, name, op, expected):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    w.v_unit(doc, name, x.measure_2, "unit_x")
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, _two_side(name, [op], m1=x.measure_2))
    got = r.status if r.status == "ok" else r.code
    assert got == expected


def test_currency_column_mismatch(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    w.v_currency_column(doc, x.measure_2, "cur_col")
    r = _run(app_conn, _ctx(doc, name), _two_side(name, ["diff"], m1=x.measure_2))
    assert (r.status, r.code) == ("not_covered", "unit_mismatch")


def test_same_unit_diff_ok(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    r = _run(app_conn, _ctx(doc, name), _two_side(name, ["diff", "abs_diff", "pct_diff", "sum"]))
    assert r.status == "ok"


def test_r1_non_additive_sum(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, _two_side(name, ["sum"], m0=x.non_additive, m1=x.non_additive))
    assert (r.status, r.code) == ("not_covered", "non_additive_op")
    r = _run(app_conn, ctx, _two_side(name, ["ratio", "diff"], m0=x.non_additive,
                                      m1=x.non_additive))
    assert r.status == "ok"
    # same-view segment compare with sum on a non-additive measure (R1 too)
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.non_additive], compare=Compare(
        kind="segments", filter_left=[Filter(member=x.dim, op="eq", values=["v1"])],
        filter_right=[Filter(member=x.dim, op="eq", values=["v2"])], ops=["sum"]))]))
    assert (r.status, r.code) == ("not_covered", "non_additive_op")


def test_dispatch_cases(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r1 = _run(app_conn, ctx, _two_side(name, ["diff"]))
    assert (r1.status, r1.dispatch.case, r1.statements) == ("ok", 1, 2)
    r2 = _run(app_conn, ctx, _two_side(name, ["diff"], d0=[x.dim], d1=[x.dim], shared=[x.dim]))
    assert (r2.status, r2.dispatch.case, r2.statements) == ("ok", 2, 2)
    assert r2.dispatch.shared_keys == (x.dim,)
    r2t = _run(app_conn, ctx, _two_side(name, ["diff"], g0="month", g1="month"))
    assert (r2t.dispatch.case, r2t.dispatch.rollup_grain) == (2, None)
    r3 = _run(app_conn, ctx, _two_side(name, ["diff"], d0=[x.dim], d1=[x.other_dim]))
    assert (r3.status, r3.dispatch.case, r3.statements) == ("ok", 3, 4)   # + 1 scalar per side
    r4 = _run(app_conn, ctx, _two_side(name, ["diff"], d0=[x.dim], d1=[x.other_dim],
                                       row_level=True))
    assert (r4.status, r4.code, r4.offered_alternative) == (
        "not_covered", "no_shared_dimension", "case_3")
    # aligned + row-level requested is fine (case 2)
    r2r = _run(app_conn, ctx, _two_side(name, ["diff"], d0=[x.dim], d1=[x.dim], row_level=True,
                                        shared=[x.dim]))
    assert r2r.dispatch.case == 2


def test_case3_grand_total_saves_scalar(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    gt = w.ir(x.view, [x.measure])
    r = _run(app_conn, _ctx(doc, name), _two_side(
        name, ["diff"], d0=[x.dim], d1=[x.other_dim], extra=[gt], extra_purposes=["grand_total"]))
    assert (r.dispatch.case, r.statements) == (3, 4)   # 3 plans + 1 scalar for side 1 only


def test_shared_dimension_id_aligns(app_conn, name):
    doc, (v2,) = _base(name, w.v_second_view)
    x = w.W[name]
    for mid in (x.dim, x.other_dim):
        ds, f = mid.split(".")
        w.h.dim_ext(doc, ds, f)["shared_dimension_id"] = "dim_shared_4b"
    r = _run(app_conn, _ctx(doc, name), _two_side(name, ["diff"], d0=[x.dim], d1=[x.other_dim],
                                                  shared=["dim_shared_4b"]))
    assert (r.dispatch.case, r.dispatch.shared_keys) == (2, ("dim_shared_4b",))


# spec 8.2: combine.shared_dimensions holds the shared_dimension_id values of dispatch case 2;
# cases 1 and 3 have none. A mismatch is a contract gap (error), never silently ignored.
@pytest.mark.parametrize("case,shared,expected", [
    (1, [], "ok"),
    (1, ["anything; DROP"], "shared_dimensions_mismatch"),
    (1, ["DIM"], "shared_dimensions_mismatch"),
    (2, ["DIM"], "ok"),
    (2, ["DIM", "DIM"], "ok"),                      # compared as a set
    (2, [], "shared_dimensions_mismatch"),
    (2, ["OTHER"], "shared_dimensions_mismatch"),
    (2, ["DIM", "OTHER"], "shared_dimensions_mismatch"),
    (2, ["anything; DROP", "DIM"], "shared_dimensions_mismatch"),
    (3, [], "ok"),
    (3, ["DIM"], "shared_dimensions_mismatch"),
    (3, ["DIM", "OTHER"], "shared_dimensions_mismatch"),
])
def test_shared_dimensions_must_match_dispatch(app_conn, name, case, shared, expected):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    ctx = _ctx(doc, name)
    shared = [{"DIM": x.dim, "OTHER": x.other_dim}.get(s, s) for s in shared]
    dims = {1: ((), ()), 2: ([x.dim], [x.dim]), 3: ([x.dim], [x.other_dim])}[case]
    r = _run(app_conn, ctx, _two_side(name, ["diff"], d0=dims[0], d1=dims[1], shared=shared))
    got = r.status if r.status == "ok" else r.code
    assert got == expected
    if expected == "ok":
        assert r.dispatch.case == case
    else:
        assert (r.status, r.dispatch, r.statements) == ("error", None, 0)
    assert _audit(app_conn, ctx) == []


def test_shared_dimensions_with_shared_dimension_id(app_conn, name):
    """With a shared_dimension_id the list holds that id, not the member ids."""
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    for mid in (x.dim, x.other_dim):
        ds, f = mid.split(".")
        w.h.dim_ext(doc, ds, f)["shared_dimension_id"] = "dim_shared_4b"
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, _two_side(name, ["diff"], d0=[x.dim], d1=[x.other_dim],
                                      shared=[x.dim, x.other_dim]))
    assert (r.status, r.code) == ("error", "shared_dimensions_mismatch")


def test_incompatible_grain_time_zone(app_conn, name):
    tz = {"alpha": "Etc/GMT-3", "beta": "UTC"}[name]          # differs from the tenant zone
    doc = w.doc_of(name)
    w.v_second_view(doc, name, timezone=tz)
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, _two_side(name, ["diff"], g0="month", g1="month"))
    assert (r.status, r.code) == ("not_covered", "incompatible_grain")
    # ungrouped (case 1) is not affected by the zone
    assert _run(app_conn, ctx, _two_side(name, ["diff"])).status == "ok"
    # same zone given explicitly on both views is fine
    doc2 = w.doc_of(name)
    w.v_second_view(doc2, name, timezone=tz)
    next(v for v in w.h.views(doc2) if v["name"] == w.W[name].view)["ext"]["timezone"] = tz
    r = _run(app_conn, _ctx(doc2, name), _two_side(name, ["diff"], g0="month", g1="month"))
    assert (r.status, r.dispatch.case) == ("ok", 2)


def test_incompatible_grain_calendar(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    ctx = _ctx(doc, name)
    sq = _two_side(name, ["diff"], g0="quarter", g1="quarter")
    plans = list(sq.query_plans)
    plans[0] = plans[0].model_copy(update={"time": TimeRange(kind="relative", unit="year", n=1,
                                                             anchor="completed",
                                                             calendar="fiscal")})
    plans[1] = plans[1].model_copy(update={"time": TimeRange(kind="relative", unit="year", n=1,
                                                             anchor="completed")})
    r = _run(app_conn, ctx, sq.model_copy(update={"query_plans": plans}))
    if name == "beta":        # fiscal start month 4: fiscal and Gregorian quarters differ
        assert (r.status, r.code) == ("not_covered", "incompatible_grain")
    else:                     # start month 1: fiscal = Gregorian (owner Q13)
        assert (r.status, r.dispatch.case) == ("ok", 2)


def test_cannot_prorate_grain(app_conn, name):
    doc, (vm,) = _base(name, w.v_monthly_view)
    x = w.W[name]
    ctx = _ctx(doc, name)
    assert _run(app_conn, ctx, w.card(plans=[w.ir(vm, [x.measure], time_grain="month")])
                ).status == "ok"
    r = _run(app_conn, ctx, w.card(plans=[w.ir(vm, [x.measure], time_grain="day")]))
    assert (r.status, r.code) == ("not_covered", "cannot_prorate_grain")
    # day view vs month view: rolled up to month (disclosed), not refused
    r = _run(app_conn, ctx, _two_side(name, ["diff"], g0="day", g1="month", v1=vm))
    assert (r.status, r.dispatch.case, r.dispatch.rollup_grain) == ("ok", 2, "month")
    r = _run(app_conn, ctx, _two_side(name, ["diff"], g0="day", g1="day", v1=vm))
    assert (r.status, r.code) == ("not_covered", "cannot_prorate_grain")


# ====================== 7. cost ======================
def test_statement_budget(app_conn, name, monkeypatch):
    monkeypatch.setattr(b7, "LIMITS", dataclasses.replace(
        LIMITS, max_total_warehouse_statements_per_turn=3))
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    ctx = _ctx(doc, name)
    cmp = Compare(kind="previous_period")
    one = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], compare=cmp)]))
    assert (one.status, one.statements) == ("ok", 2)
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], compare=cmp),
                                          w.ir(x.view, [x.measure_2], compare=cmp)],
                                   purposes=["comparison", "comparison"]))
    assert (r.status, r.code, r.statements) == ("error", "statement_budget", 4)
    r = _run(app_conn, ctx, _two_side(name, ["diff"], d0=[x.dim], d1=[x.other_dim]))
    assert (r.status, r.code) == ("error", "statement_budget")       # case 3: 2 + 2 scalar


def test_default_budget_allows_largest_card(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    cmp = Compare(kind="previous_period")
    n = LIMITS.max_planned_queries_per_card
    r = _run(app_conn, _ctx(doc, name), w.card(
        plans=[w.ir(x.view, [x.measure], compare=cmp)] * n, purposes=["comparison"] * n))
    assert (r.status, r.statements) == ("ok", 2 * n)


# ====================== pass-through ======================
@pytest.mark.parametrize("reason", typing.get_args(NotCoveredReason))
def test_b4_not_covered_passes_through(app_conn, reason):
    doc, _ = _base("alpha")
    ctx = _ctx(doc, "alpha")
    r = _run(app_conn, ctx, w.card(route="not_covered", not_covered_reason=reason,
                                   not_covered_detail="detail_code_1"))
    assert (r.status, r.code, r.detail, r.statements) == ("not_covered", reason,
                                                          "detail_code_1", 0)
    assert _audit(app_conn, ctx) == []


# ====================== first failure wins ======================
def test_order_policy_beats_unit_mismatch(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    w.v_role_one_view(doc, name)
    w.v_unit(doc, name, x.measure_2, "unit_x")
    ctx = _ctx(doc, name, w.ROLE_ONE)
    r = _run(app_conn, ctx, _two_side(name, ["diff"], m1=x.measure_2))
    assert (r.status, r.code) == ("policy_denied", "view_not_allowed")


def test_order_chain(app_conn, name):
    x = w.W[name]
    # PII beats deferred
    doc, _ = _base(name, _m_retail)
    pii = w.pii_dim(doc, name)
    r = _run(app_conn, _ctx(doc, name), w.card(plans=[w.ir(x.view, [x.measure],
                                                           dimensions=[pii])]))
    assert r.code == "pii_hidden"
    # deferred beats contract gap
    doc, _ = _base(name, _m_retail)
    r = _run(app_conn, _ctx(doc, name), w.card(plans=[w.ir(x.view, [x.measure])],
                                               explain_members=[x.measure]))
    assert r.code == "deferred_feature"
    # contract gap beats row-level filter
    doc, _ = _base(name)
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, w.card(plans=[w.ir(x.view, [x.measure], filters=[
        Filter(member=x.num_plain, op="gt", values=[1])])], explain_members=[x.measure]))
    assert r.code == "explain_members_wrong_route"
    # row-level filter beats cross-view
    doc, _ = _base(name, w.v_second_view)
    w.v_unit(doc, name, x.measure_2, "unit_x")
    sq = _two_side(name, ["diff"], m1=x.measure_2)
    plans = [sq.query_plans[0].model_copy(update={"filters": [
        Filter(member=x.num_plain, op="gt", values=[1])]}), sq.query_plans[1]]
    r = _run(app_conn, _ctx(doc, name), sq.model_copy(update={"query_plans": plans}))
    assert r.code == "row_level_fact_filter_v1_1"


def test_order_cross_view_beats_cost(app_conn, name, monkeypatch):
    monkeypatch.setattr(b7, "LIMITS", dataclasses.replace(
        LIMITS, max_total_warehouse_statements_per_turn=1))
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    w.v_unit(doc, name, x.measure_2, "unit_x")
    r = _run(app_conn, _ctx(doc, name), _two_side(name, ["diff"], m1=x.measure_2))
    assert r.code == "unit_mismatch"


def test_having_derived_name_is_not_a_member(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    r = _run(app_conn, _ctx(doc, name), w.card(plans=[w.ir(x.view, [x.measure], compare=Compare(
        kind="previous_period", ops=["pct_diff"]), dimensions=[x.dim],
        having=[Having(measure="pct_diff", op="gt", values=[0.1])],
        order_by=[("pct_diff", "desc")])]))
    assert r.status == "ok"


# ====================== distinct_values dimension kind (review fix 2) ======================
def test_distinct_values_measure_as_dimension_is_error(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, w.card(route="distinct_values", distinct_values=(
        DistinctValuesRequest(view=x.view, dimension=x.measure))))
    assert (r.status, r.code) == ("error", "distinct_values_not_a_dimension")
    assert _audit(app_conn, ctx) == []        # a shape error, not a policy denial


def test_distinct_values_real_dimension_ok(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, w.card(route="distinct_values", distinct_values=(
        DistinctValuesRequest(view=x.view, dimension=x.dim))))
    assert (r.status, r.code, r.statements) == ("ok", None, 1)
    assert _audit(app_conn, ctx) == []


def test_order_policy_beats_distinct_values_not_a_dimension(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    w.v_role_one_view(doc, name)
    ctx = _ctx(doc, name, w.ROLE_ONE)
    r = _run(app_conn, ctx, w.card(route="distinct_values", distinct_values=(
        DistinctValuesRequest(view=x.view + w.SECOND, dimension=x.measure))))
    assert (r.status, r.code) == ("policy_denied", "view_not_allowed")
    assert len(_audit(app_conn, ctx)) == 1


# ====================== explain: unknown vs hidden member (owner decision 7) ======================
UNKNOWN = "no_such.member"


def _user_view(r) -> tuple:
    """What the user can see of a refusal: the card text and the non-status fields."""
    return (r.detail, r.statements, r.dispatch, r.offered_alternative, r.denied_sides)


@pytest.mark.parametrize("members", [[UNKNOWN], ["view:view_missing"], [UNKNOWN, UNKNOWN + "2"]])
def test_explain_unknown_member_is_quiet_no_matching_member(app_conn, name, members):
    doc, _ = _base(name, w.v_role_blk)
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, w.card(route="explain", explain_members=members))
    assert (r.status, r.code) == ("not_covered", "no_matching_member")
    assert r.detail == b7.EXPLAIN_REFUSED_TEXT
    assert _audit(app_conn, ctx) == []            # a typo is not a security event


def test_explain_hidden_member_denied_with_one_audit_row(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, w.card(route="explain", explain_members=[x.dim]))
    assert (r.status, r.code) == ("policy_denied", "member_not_allowed")
    rows = _audit(app_conn, ctx)
    assert [(e, u) for e, u, _ in rows] == [("policy_denied", "user_1")]
    payload = rows[0][2]
    assert set(payload) == AUDIT_KEYS
    assert payload["members"] == [x.dim] and payload["views"] == []
    assert payload["sub_question_id_sha256"] == _sha("sq_1")


def test_explain_unknown_and_hidden_show_the_same_text(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    unknown = _run(app_conn, ctx, w.card(route="explain", explain_members=[UNKNOWN]))
    hidden = _run(app_conn, ctx, w.card(route="explain", explain_members=[x.dim]))
    assert _user_view(unknown) == _user_view(hidden)
    assert unknown.detail.encode() == hidden.detail.encode()
    for r in (unknown, hidden):
        assert x.dim not in r.detail and UNKNOWN not in r.detail


def test_explain_unknown_plus_hidden_is_denied_and_audits_only_the_known(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, w.card(route="explain", explain_members=[UNKNOWN, x.dim]))
    assert (r.status, r.code, r.detail) == ("policy_denied", "member_not_allowed",
                                            b7.EXPLAIN_REFUSED_TEXT)
    (_, _, payload), = _audit(app_conn, ctx)
    assert payload["members"] == [x.dim]
    assert UNKNOWN not in json.dumps(payload)


def test_explain_allowed_plus_unknown_is_quiet(app_conn, name):
    """An allowed member next to an unknown one: still refused as before (the whole card), but
    quietly (no audit row), with the same text as a hidden member."""
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, w.card(route="explain", explain_members=[x.measure, UNKNOWN]))
    assert (r.status, r.code, r.detail) == ("not_covered", "no_matching_member",
                                            b7.EXPLAIN_REFUSED_TEXT)
    assert _audit(app_conn, ctx) == []
    hidden = _run(app_conn, ctx, w.card(route="explain", explain_members=[x.measure, x.dim]))
    assert _user_view(r) == _user_view(hidden)


def test_explain_refused_text_matches_the_route_card(app_conn, name):
    from phase_b.flow import routes
    assert b7.EXPLAIN_REFUSED_TEXT == routes.NO_DEFINITION_TEXT


# ====================== distinct_values: unknown vs hidden member (owner decision 3) ==========
def _dv(view, dim, filters=()):
    return w.card(route="distinct_values", distinct_values=DistinctValuesRequest(
        view=view, dimension=dim, filters=list(filters)))


def _unknown_filter():
    return Filter(member=UNKNOWN, op="eq", values=["v_1"])


@pytest.mark.parametrize("where", ["view", "dimension", "filter", "view_and_dimension"])
def test_distinct_values_unknown_member_is_quiet(app_conn, name, where):
    doc, _ = _base(name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    sq = {"view": lambda: _dv("view_missing", x.dim),
          "dimension": lambda: _dv(x.view, UNKNOWN),
          "filter": lambda: _dv(x.view, x.dim, [_unknown_filter()]),
          "view_and_dimension": lambda: _dv("view_missing", UNKNOWN)}[where]()
    r = _run(app_conn, ctx, sq)
    assert (r.status, r.code) == ("not_covered", "no_matching_member")
    assert r.detail == b7.DISTINCT_REFUSED_TEXT
    added = len(_audit(app_conn, ctx))      # a plain int: no connection repr
    assert added == 0            # a typo is not a security event


def test_distinct_values_hidden_member_denied_with_one_audit_row(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, _dv(x.view, x.dim))
    assert (r.status, r.code, r.detail) == ("policy_denied", "member_not_allowed",
                                            b7.DISTINCT_REFUSED_TEXT)
    rows = _audit(app_conn, ctx)
    assert [(e, u) for e, u, _ in rows] == [("policy_denied", "user_1")]
    payload = rows[0][2]
    assert set(payload) == AUDIT_KEYS
    assert payload["members"] == [x.dim] and payload["views"] == []    # denied views only
    assert payload["sub_question_id_sha256"] == _sha("sq_1")


def test_distinct_values_unknown_and_hidden_show_the_same_text(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    unknown = _run(app_conn, ctx, _dv(x.view, UNKNOWN))
    hidden = _run(app_conn, ctx, _dv(x.view, x.dim))
    assert _user_view(unknown) == _user_view(hidden)
    assert unknown.detail.encode() == hidden.detail.encode()
    added = len(_audit(app_conn, ctx))      # a plain int: no connection repr
    assert added == 1        # only the hidden one


def test_distinct_values_unknown_plus_hidden_audits_only_the_hidden(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, _dv(x.view, x.dim, [_unknown_filter()]))
    assert (r.status, r.code, r.detail) == ("policy_denied", "member_not_allowed",
                                            b7.DISTINCT_REFUSED_TEXT)
    (_, _, payload), = _audit(app_conn, ctx)
    assert payload["members"] == [x.dim]
    blob = json.dumps(payload)
    assert UNKNOWN not in blob and _sha(UNKNOWN) not in blob


def test_distinct_values_unknown_view_with_a_member_hidden_everywhere(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, _dv("view_missing", x.dim))
    assert (r.status, r.detail) == ("policy_denied", b7.DISTINCT_REFUSED_TEXT)
    (_, _, payload), = _audit(app_conn, ctx)
    assert payload["members"] == [x.dim] and payload["views"] == []
    assert "view_missing" not in json.dumps(payload)


def test_distinct_values_unknown_view_with_visible_members_is_quiet(app_conn, name):
    doc, _ = _base(name, w.v_role_blk)
    x = w.W[name]
    ctx = _ctx(doc, name, w.ROLE_BLK)
    r = _run(app_conn, ctx, _dv("view_missing", x.other_dim,
                                [Filter(member=x.num_plain, op="gt", values=[1])]))
    assert (r.status, r.code) == ("not_covered", "no_matching_member")
    added = len(_audit(app_conn, ctx))      # a plain int: no connection repr
    assert added == 0


def test_distinct_values_hidden_view_text(app_conn, name):
    doc, _ = _base(name, w.v_second_view)
    x = w.W[name]
    w.v_role_one_view(doc, name)
    ctx = _ctx(doc, name, w.ROLE_ONE)
    r = _run(app_conn, ctx, _dv(x.view + w.SECOND, x.dim))
    assert (r.status, r.code, r.detail) == ("policy_denied", "view_not_allowed",
                                            b7.DISTINCT_REFUSED_TEXT)
    added = len(_audit(app_conn, ctx))      # a plain int: no connection repr
    assert added == 1


def test_distinct_values_pii_plus_unknown_is_an_audited_pii_denial(app_conn, name):
    doc, _ = _base(name)
    pii = w.pii_dim(doc, name)
    x = w.W[name]
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, _dv(x.view, pii, [_unknown_filter()]))
    assert (r.status, r.code) == ("policy_denied", "pii_hidden")
    (_, _, payload), = _audit(app_conn, ctx)
    assert payload["members"] == [pii] and UNKNOWN not in json.dumps(payload)


def test_distinct_values_mask_stays_deferred(app_conn, name):
    doc, _ = _base(name)
    x = w.W[name]
    w.v_pii(doc, *x.dim.split(".", 1), "mask")
    ctx = _ctx(doc, name)
    r = _run(app_conn, ctx, _dv(x.view, x.dim))
    assert (r.status, r.code, r.detail) == ("not_covered", "deferred_feature",
                                            "deferred_feature:pii_mask")
    added = len(_audit(app_conn, ctx))      # a plain int: no connection repr
    assert added == 0


def test_distinct_refused_text_matches_the_route(app_conn, name):
    from phase_b.flow import routes
    assert b7.DISTINCT_REFUSED_TEXT == routes.DISTINCT_REFUSED_TEXT
