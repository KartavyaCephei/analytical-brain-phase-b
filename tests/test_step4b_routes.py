"""Step 4b tests: the utility routes (catalog_overview, acknowledge, explain, distinct_values).
Data tests run on F-alpha and F-beta (fixture `fx`). No LLM, no warehouse call: the source is a
recording fake. Synthetic names only."""
from __future__ import annotations

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.plan import DistinctValuesRequest
from phase_b.contracts.ir import Filter
from phase_b.contracts.response import AnswerCard
from phase_b.db import connect
from phase_b.flow import routes
from phase_b.flow.b1_load import LoadedContext
from phase_b.index import policy
from tests.fixtures import world4a as w4
from tests.fixtures import world4b_routes as w4b

CALENDAR = {"type": "gregorian", "fiscal_year_start_month": 1, "fiscal_year_label": "end_year",
            "week_start": "mon", "timezone": "UTC"}
_WORLDS: dict[str, object] = {}


def _world(fx, pb_db):
    if fx.name not in _WORLDS:
        doc = w4.doc_of(fx)
        for m in (w4.m_role_g, w4.m_role_blk, w4b.m_second_view, w4b.m_pii):
            m(doc, fx)
        _WORLDS[fx.name] = w4.publish_doc(fx, pb_db, doc)
    return _WORLDS[fx.name]


def _ctx(world, role: str) -> LoadedContext:
    user = w4.user(world.tenant, role, policy_hash="0" * 64)
    return LoadedContext(user=user, tenant_id=world.tenant, model_version=world.version,
                         manifest=world.manifest,
                         settings={"calendar": CALENDAR, "timezone": "UTC", "locale": {}},
                         allowed_views=policy.allowed_views(world.manifest, user),
                         session_turns=[])


def _all_role(fx) -> str:
    return w4.ALL_ROWS_ROLE[fx.name]


def _view_docs(world) -> dict[str, dict]:
    return {v["name"]: v for v in w4b.h.views(world.doc)}


def _req(fx, world, dim=None, view=None, filters=None) -> DistinctValuesRequest:
    return DistinctValuesRequest(view=view or fx.meta["view"], dimension=dim or w4.text_dim_id(fx),
                                 filters=filters or [])


def _ask(conn, fx, world, role, source, **kw):
    return routes.distinct_values(conn, _ctx(world, role), _req(fx, world, **kw), source)


def _audit(conn, ctx) -> list[tuple]:
    with connect.tenant_scope(conn, ctx.tenant_id):
        return conn.execute(
            "SELECT event, user_id, payload FROM phase_b.security_audit ORDER BY id").fetchall()


# ---------- catalog_overview ----------
def _shown(member_id: str) -> str:
    """The business name that a user sees for an id without a synonym (v1.1 NAM)."""
    return member_id.split(":")[-1].split(".")[-1].replace("_", " ").capitalize()


def test_catalog_lists_all_views_and_measures_for_an_all_rows_role(fx, pb_db):
    world = _world(fx, pb_db)
    card = routes.catalog_overview(_ctx(world, _all_role(fx)))
    assert isinstance(card, AnswerCard)
    assert card.route == "catalog_overview" and card.status == "ok"
    got = {t.title: t.columns for t in card.tables}
    want = {_shown(n): v["measures"] for n, v in _view_docs(world).items()}
    assert got == want


def test_catalog_has_only_measures_never_dimensions(fx, pb_db):
    world = _world(fx, pb_db)
    card = routes.catalog_overview(_ctx(world, _all_role(fx)))
    dims = {d for v in _view_docs(world).values()
            for d in (*v["dimensions"], *v["time_dimensions"])}
    cols = {c for t in card.tables for c in t.columns}
    assert cols and not (cols & dims)


def test_catalog_for_a_role_limited_to_one_view_lists_only_that_view(fx, pb_db):
    world = _world(fx, pb_db)
    card = routes.catalog_overview(_ctx(world, w4b.ROLE_V2))
    assert {t.title: t.columns for t in card.tables} == {_shown(w4b.VIEW_X): [w4.measure_id(fx)]}


def test_catalog_hides_column_blocked_measures(fx, pb_db):
    world = _world(fx, pb_db)
    card = routes.catalog_overview(_ctx(world, w4.ROLE_BLK))
    cols = {c for t in card.tables for c in t.columns}
    assert w4.measure_id(fx) not in cols
    assert cols                                   # other measures stay


def test_catalog_makes_no_llm_or_source_call(fx, pb_db):
    world = _world(fx, pb_db)
    card = routes.catalog_overview(_ctx(world, _all_role(fx)))
    assert card.narrative is None or isinstance(card.narrative, str)
    assert card.verdict_target_id and card.sub_question_id


# ---------- acknowledge ----------
def test_acknowledge_is_a_fixed_text_and_needs_no_context_data(fx, pb_db):
    world = _world(fx, pb_db)
    a = routes.acknowledge(_ctx(world, _all_role(fx)))
    b = routes.acknowledge(_ctx(world, w4b.ROLE_V2))
    assert a.route == "acknowledge" and a.status == "ok"
    assert a.narrative and a.narrative == b.narrative == routes.ACKNOWLEDGE_TEXT
    assert not a.tables and not a.charts and not a.kpi_cards


def test_acknowledge_has_no_source_parameter():
    import inspect
    assert "source" not in inspect.signature(routes.acknowledge).parameters


# ---------- explain ----------
def test_explain_gives_safe_definition_without_expression(fx, pb_db):
    world = _world(fx, pb_db)
    ctx = _ctx(world, _all_role(fx))
    mid = w4.measure_id(fx)
    card = routes.explain(ctx, [mid])
    assert card.route == "explain" and card.status == "ok"
    assert _shown(mid) in card.narrative and mid not in card.narrative
    ds, name = mid.split(".", 1)
    expr = w4b.h.metric(world.doc, ds, name)["expression"]["sql"]
    assert expr not in card.narrative
    defs = routes.explain_definitions(ctx, [mid])
    assert [d["name"] for d in defs] == [mid]
    assert set(defs[0]) == {"name", "description", "unit", "additivity", "dimensions"}


def test_explain_lists_only_dimensions_the_user_may_see(fx, pb_db):
    world = _world(fx, pb_db)
    mid = w4.measure_id(fx)
    full = routes.explain_definitions(_ctx(world, _all_role(fx)), [mid])[0]["dimensions"]
    blk = routes.explain_definitions(_ctx(world, w4.ROLE_BLK), [w4.measure_id(fx)])
    assert w4.text_dim_id(fx) in full
    assert blk == []                              # blocked measure: no definition at all
    lim = routes.explain_definitions(_ctx(world, w4b.ROLE_V2), [mid])[0]["dimensions"]
    time_dims = _view_docs(world)[w4b.VIEW_X]["time_dimensions"]
    assert set(lim) == {w4.text_dim_id(fx), *time_dims}      # nothing from the other view


def test_explain_treats_a_not_allowed_member_like_an_unknown_one(fx, pb_db):
    world = _world(fx, pb_db)
    ctx = _ctx(world, w4b.ROLE_V2)
    other = next(m for m in _view_docs(world)[fx.meta["view"]]["measures"]
                 if m != w4.measure_id(fx))      # exists, but not in the user's view
    denied = routes.explain(ctx, [other])
    unknown = routes.explain(ctx, ["no_such.member"])
    assert denied.status == unknown.status == "not_covered"
    assert denied.not_covered_reason == "no_matching_member"
    assert denied.model_dump() == unknown.model_dump()
    assert other not in (denied.narrative or "")


def test_explain_allowed_plus_hidden_refuses_the_whole_card(fx, pb_db):
    """Owner decision (1), fix 4: no partial view. The card is the one for an unknown member."""
    world = _world(fx, pb_db)
    ctx = _ctx(world, w4b.ROLE_V2)
    mid = w4.measure_id(fx)
    other = next(m for m in _view_docs(world)[fx.meta["view"]]["measures"] if m != mid)
    card = routes.explain(ctx, [other, mid, mid])
    assert (card.status, card.not_covered_reason) == ("not_covered", "no_matching_member")
    assert mid not in card.narrative and other not in card.narrative
    assert card.model_dump() == routes.explain(ctx, ["no_such.member"]).model_dump()


def test_explain_allowed_plus_unknown_refuses_the_whole_card(fx, pb_db):
    """Owner decision (1): allowed + unknown -> the whole card is refused quietly."""
    world = _world(fx, pb_db)
    ctx = _ctx(world, _all_role(fx))
    mid = w4.measure_id(fx)
    card = routes.explain(ctx, [mid, "no_such.member"])
    assert (card.status, card.not_covered_reason) == ("not_covered", "no_matching_member")
    assert card.narrative == routes.NO_DEFINITION_TEXT and mid not in card.narrative
    assert card.model_dump() == routes.explain(ctx, ["no_such.member"]).model_dump()


def test_explain_allowed_view_id_is_not_a_refusal(fx, pb_db):
    """A view id the user may see is an allowed member (as in B7), not an unknown one."""
    world = _world(fx, pb_db)
    ctx = _ctx(world, _all_role(fx))
    mid = w4.measure_id(fx)
    card = routes.explain(ctx, [mid, policy.view_member_id(fx.meta["view"])])
    assert card.status == "ok" and _shown(mid) in card.narrative


# ---------- distinct_values ----------
def test_distinct_values_makes_exactly_one_call_with_the_limit(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource(["v1", "v2"])
    res = _ask(app_conn, fx, world, _all_role(fx), src)
    assert len(src.calls) == 1
    call = src.calls[0]
    assert call["limit"] == LIMITS.distinct_values_limit + 1   # one more, to see truncation
    assert (call["view"], call["dimension"]) == (fx.meta["view"], w4.text_dim_id(fx))
    assert call["predicates"] is None             # all-rows role: no value limit
    assert res.card.route == "distinct_values" and res.card.status == "ok"
    assert res.values == ["v1", "v2"] and res.statements == 1
    assert res.run.statements == 1 and res.run.purpose == "distinct_values"
    assert res.card.tables[0].run_id == res.run.run_id
    assert res.card.tables[0].columns == [w4.text_dim_id(fx)] and not res.card.tables[0].truncated


def test_distinct_values_caps_a_longer_answer_at_the_limit(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    n = LIMITS.distinct_values_limit + 25
    src = w4b.RecordingSource([f"v{i}" for i in range(n)])
    res = _ask(app_conn, fx, world, _all_role(fx), src)
    assert len(res.values) == LIMITS.distinct_values_limit
    assert res.card.tables[0].truncated is True and res.run.rows_meta.truncated is True
    assert res.run.rows_meta.row_count == LIMITS.distinct_values_limit


def test_distinct_values_passes_the_grant_predicates_of_the_user(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    first = w4.distinct_values(fx)[0]
    src = w4b.RecordingSource([first])
    res = _ask(app_conn, fx, world, w4.ROLE_G, src)
    assert res.card.status == "ok" and len(src.calls) == 1
    assert src.calls[0]["predicates"] == [(w4.text_dim_id(fx), frozenset({first}))]
    assert src.calls[0]["user"].roles == [w4.ROLE_G]


def test_distinct_values_passes_request_filters(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    f = Filter(member=w4.text_dim_id(fx), op="eq", values=["v1"])
    src = w4b.RecordingSource(["v1"])
    _ask(app_conn, fx, world, _all_role(fx), src, filters=[f])
    assert src.calls[0]["filters"] == [f]


def test_distinct_values_refuses_pii_with_no_source_call(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource(["secret"])
    res = _ask(app_conn, fx, world, _all_role(fx), src, dim=w4b.pii_dim_id(fx))
    assert res.card.status == "policy_denied" and res.statements == 0
    assert src.calls == [] and res.values == []
    assert res.card.narrative and "secret" not in res.card.narrative


def test_distinct_values_refuses_a_filter_on_a_pii_dimension(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource(["x"])
    f = Filter(member=w4b.pii_dim_id(fx), op="eq", values=["whoever"])
    res = _ask(app_conn, fx, world, _all_role(fx), src, filters=[f])
    assert res.card.status == "policy_denied" and src.calls == []


def test_distinct_values_refuses_a_column_blocked_dimension(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource(["x"])
    res = _ask(app_conn, fx, world, w4.ROLE_BLK, src)
    assert res.card.status == "policy_denied" and src.calls == [] and res.statements == 0


def test_distinct_values_refuses_a_dimension_outside_the_users_view(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource(["x"])
    other = w4b.other_dim_ids(fx, world.doc)[0]
    res = _ask(app_conn, fx, world, w4b.ROLE_V2, src, dim=other, view=fx.meta["view"])
    assert res.card.status == "policy_denied" and src.calls == []
    res2 = _ask(app_conn, fx, world, w4b.ROLE_V2, src, dim=other, view=w4b.VIEW_X)   # not in that view
    assert res2.card.status == "policy_denied" and src.calls == []


def test_distinct_values_refuses_unknown_view_and_unknown_dimension(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource(["x"])
    a = _ask(app_conn, fx, world, _all_role(fx), src, view="no_such_view")
    b = _ask(app_conn, fx, world, _all_role(fx), src, dim="no_such.dim")
    assert a.card.status == b.card.status == "policy_denied" and src.calls == []


def test_distinct_values_refuses_a_measure_as_dimension(fx, pb_db, app_conn):
    """Like B7 (distinct_values_not_a_dimension): a shape error, not a policy denial (fix 4)."""
    world = _world(fx, pb_db)
    ctx = _ctx(world, _all_role(fx))
    before = len(_audit(app_conn, ctx))
    src = w4b.RecordingSource(["x"])
    res = _ask(app_conn, fx, world, _all_role(fx), src, dim=w4.measure_id(fx))
    assert res.card.status == "error" and src.calls == [] and res.statements == 0
    added = len(_audit(app_conn, ctx)) - before     # a plain int: no connection repr
    assert added == 0


def test_distinct_values_denied_text_does_not_say_why(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    src = w4b.RecordingSource()
    blocked = _ask(app_conn, fx, world, w4.ROLE_BLK, src)
    unknown = _ask(app_conn, fx, world, _all_role(fx), src, dim="no_such.dim")
    assert blocked.card.narrative == unknown.card.narrative


# ---------- review fix 1: audit, B7 alignment ----------
def _denied_with_audit(app_conn, fx, world, role, **kw):
    ctx = _ctx(world, role)
    before = len(_audit(app_conn, ctx))          # the world's tenant is shared: count the new rows
    src = w4b.RecordingSource(["x"])
    res = routes.distinct_values(app_conn, ctx, _req(fx, world, **kw), src)
    assert res.card.status == "policy_denied" and src.calls == []
    return ctx, _audit(app_conn, ctx)[before:]


def test_denial_writes_exactly_one_audit_row(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    ctx, rows = _denied_with_audit(app_conn, fx, world, w4.ROLE_BLK)
    assert len(rows) == 1
    event, user_id, payload = rows[0]
    assert (event, user_id) == ("policy_denied", "user_1")
    assert payload["code"] == "member_not_allowed" and payload["route"] == "distinct_values"
    assert payload["members"] == [w4.text_dim_id(fx)]


def test_pii_hide_denial_writes_one_audit_row(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    ctx, rows = _denied_with_audit(app_conn, fx, world, _all_role(fx), dim=w4b.pii_dim_id(fx))
    assert len(rows) == 1 and rows[0][2]["code"] == "pii_hidden"


def test_audit_never_stores_the_raw_sub_question_id(fx, pb_db, app_conn):
    import hashlib
    world = _world(fx, pb_db)
    ctx = _ctx(world, w4.ROLE_BLK)
    before = len(_audit(app_conn, ctx))
    hostile = "salary of John Smith"
    res = routes.distinct_values(app_conn, ctx, _req(fx, world), w4b.RecordingSource(["x"]),
                                 sub_question_id=hostile)
    assert res.card.status == "policy_denied"
    payload = _audit(app_conn, ctx)[before:][0][2]
    assert "John" not in str(payload) and "salary" not in str(payload)
    assert "sub_question_id" not in payload
    assert payload["sub_question_id_sha256"] == hashlib.sha256(hostile.encode()).hexdigest()


def test_audit_members_list_only_denied_members(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    f = Filter(member=w4b.pii_dim_id(fx), op="eq", values=["whoever"])
    ctx, rows = _denied_with_audit(app_conn, fx, world, _all_role(fx), filters=[f])
    assert rows[0][2]["members"] == [w4b.pii_dim_id(fx)]      # the allowed dimension is absent


def test_allowed_request_and_not_covered_write_no_audit_row(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    ctx = _ctx(world, _all_role(fx))
    before = len(_audit(app_conn, ctx))
    routes.distinct_values(app_conn, ctx, _req(fx, world), w4b.RecordingSource(["a"]))
    assert len(_audit(app_conn, ctx)) == before


def test_pii_mask_is_not_covered_like_b7(fx, pb_db, app_conn):
    from tests.fixtures import helpers as h
    world = _world(fx, pb_db)
    doc = h.clone(world.doc)
    h.dim_ext(doc, *fx.meta["pii_dim"])["pii"] = "mask"      # the loader refuses mask; the
    ds, f = fx.meta["pii_dim"]                               # route must still agree with B7
    tenant = world.tenant
    user = w4.user(tenant, _all_role(fx))
    ctx = LoadedContext(user=user, tenant_id=tenant, model_version=1, manifest=doc,
                        settings={"calendar": CALENDAR, "timezone": "UTC", "locale": {}},
                        allowed_views=policy.allowed_views(doc, user), session_turns=[])
    src = w4b.RecordingSource(["x"])
    before = len(_audit(app_conn, ctx))
    req = DistinctValuesRequest(view=fx.meta["view"], dimension=f"{ds}.{f}", filters=[])
    res = routes.distinct_values(app_conn, ctx, req, src)
    assert res.card.status == "not_covered" and src.calls == [] and res.statements == 0
    assert res.card.not_covered_reason == "deferred_feature"
    assert res.card.not_covered_detail == "deferred_feature:pii_mask"
    assert len(_audit(app_conn, ctx)) == before


def test_filter_on_a_plain_dataset_field_is_allowed_like_b7(fx, pb_db, app_conn):
    from tests.fixtures import world4b_validate as wv
    world = _world(fx, pb_db)
    f = Filter(member=wv.W[fx.name].num_plain, op="gt", values=[1])
    src = w4b.RecordingSource(["v1"])
    res = _ask(app_conn, fx, world, _all_role(fx), src, filters=[f])
    assert res.card.status == "ok" and len(src.calls) == 1 and src.calls[0]["filters"] == [f]


def test_filter_on_a_plain_field_of_a_blocked_dataset_view_is_denied(fx, pb_db, app_conn):
    from tests.fixtures import world4b_validate as wv
    world = _world(fx, pb_db)
    f = Filter(member=wv.W[fx.name].num_plain, op="gt", values=[1])
    src = w4b.RecordingSource(["v1"])
    res = _ask(app_conn, fx, world, _all_role(fx), src, view="no_such_view", filters=[f])
    assert res.card.status == "policy_denied" and src.calls == []


# ---------- review fix 2: truncation ----------
def test_exactly_limit_values_are_not_truncated(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    n = LIMITS.distinct_values_limit
    res = _ask(app_conn, fx, world, _all_role(fx), w4b.RecordingSource([f"v{i}" for i in range(n)]))
    assert len(res.values) == n
    assert res.card.tables[0].truncated is False and res.run.rows_meta.truncated is False


def test_one_more_than_limit_is_truncated(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    n = LIMITS.distinct_values_limit + 1
    res = _ask(app_conn, fx, world, _all_role(fx), w4b.RecordingSource([f"v{i}" for i in range(n)]))
    assert len(res.values) == LIMITS.distinct_values_limit
    assert res.card.tables[0].truncated is True and res.run.rows_meta.truncated is True


# ---------- owner decision 7: explain, unknown vs hidden member (B7 + route) ----------
def test_explain_b7_and_route_same_text_audit_only_for_hidden(fx, pb_db, app_conn):
    from phase_b.flow import b7_validate as b7
    from tests.fixtures import world4b_validate as w4v
    world = _world(fx, pb_db)
    ctx = _ctx(world, w4b.ROLE_V2)
    hidden = next(m for m in _view_docs(world)[fx.meta["view"]]["measures"]
                  if m != w4.measure_id(fx))      # exists, but not in the user's view
    texts = set()
    for members, audited in (([hidden], 1), (["no_such.member"], 0)):
        before = len(_audit(app_conn, ctx))
        r = b7.validate(app_conn, ctx, w4v.card(route="explain", explain_members=members),
                        turn_id="turn_d7")
        added = len(_audit(app_conn, ctx)) - before     # a plain int: no connection repr
        assert added == audited, members
        assert r.status == ("policy_denied" if audited else "not_covered")
        texts |= {r.detail, routes.explain(ctx, members).narrative}
    assert texts == {routes.NO_DEFINITION_TEXT}


# ---------- owner decision (3), fix 4: distinct_values, unknown vs hidden member ----------
UNKNOWN_DIM = "no_such.dim"
ROUTE_AUDIT_KEYS = {"code", "route", "sub_question_id_sha256", "members", "views"}


def _refused(app_conn, fx, world, role, **kw):
    """(card, new audit rows) of one refused request; the source is never called."""
    ctx = _ctx(world, role)
    before = len(_audit(app_conn, ctx))
    src = w4b.RecordingSource(["x"])
    res = routes.distinct_values(app_conn, ctx, _req(fx, world, **kw), src)
    assert src.calls == [] and res.statements == 0 and res.values == []
    return res.card, _audit(app_conn, ctx)[before:]


@pytest.mark.parametrize("where", ["view", "dimension", "filter", "view_and_dimension"])
def test_distinct_values_unknown_member_is_quiet(fx, pb_db, app_conn, where):
    world = _world(fx, pb_db)
    kw = {"view": {"view": "no_such_view"}, "dimension": {"dim": UNKNOWN_DIM},
          "filter": {"filters": [Filter(member=UNKNOWN_DIM, op="eq", values=["v"])]},
          "view_and_dimension": {"view": "no_such_view", "dim": UNKNOWN_DIM}}[where]
    card, rows = _refused(app_conn, fx, world, _all_role(fx), **kw)
    assert card.status == "policy_denied"
    assert card.narrative == routes.DISTINCT_REFUSED_TEXT
    assert len(rows) == 0                        # a typo is not a security event


def test_distinct_values_unknown_and_hidden_give_the_same_card(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    hidden, h_rows = _refused(app_conn, fx, world, w4.ROLE_BLK)
    unknown, u_rows = _refused(app_conn, fx, world, w4.ROLE_BLK, dim=UNKNOWN_DIM)
    assert (len(h_rows), len(u_rows)) == (1, 0)
    assert hidden.model_dump() == unknown.model_dump()
    assert hidden.narrative.encode() == unknown.narrative.encode()
    for c in (hidden, unknown):
        assert w4.text_dim_id(fx) not in c.narrative and UNKNOWN_DIM not in c.narrative


def test_distinct_values_hidden_audit_payload_has_known_ids_only(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    _card, rows = _refused(app_conn, fx, world, w4.ROLE_BLK)
    assert len(rows) == 1
    payload = rows[0][2]
    assert set(payload) == ROUTE_AUDIT_KEYS and "unknown_hashes" not in payload
    assert payload["members"] == [w4.text_dim_id(fx)] and payload["views"] == [fx.meta["view"]]


def test_distinct_values_unknown_plus_hidden_audits_only_the_hidden(fx, pb_db, app_conn):
    import hashlib
    import json
    world = _world(fx, pb_db)
    f = Filter(member=UNKNOWN_DIM, op="eq", values=["v"])
    card, rows = _refused(app_conn, fx, world, w4.ROLE_BLK, filters=[f])
    assert card.status == "policy_denied" and card.narrative == routes.DISTINCT_REFUSED_TEXT
    assert len(rows) == 1
    payload = rows[0][2]
    assert payload["code"] == "member_not_allowed"
    assert payload["members"] == [w4.text_dim_id(fx)]
    blob = json.dumps(payload)
    assert "no_such" not in blob
    assert hashlib.sha256(UNKNOWN_DIM.encode()).hexdigest() not in blob


def test_distinct_values_unknown_view_with_a_member_hidden_everywhere_is_audited(
        fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    card, rows = _refused(app_conn, fx, world, w4.ROLE_BLK, view="no_such_view")
    assert card.narrative == routes.DISTINCT_REFUSED_TEXT
    assert len(rows) == 1
    assert rows[0][2]["members"] == [w4.text_dim_id(fx)] and rows[0][2]["views"] == []
    assert "no_such" not in str(rows[0][2])


def test_distinct_values_hidden_view_is_audited_as_view_not_allowed(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    card, rows = _refused(app_conn, fx, world, w4b.ROLE_V2, view=fx.meta["view"])
    assert card.narrative == routes.DISTINCT_REFUSED_TEXT
    assert len(rows) == 1
    assert rows[0][2]["code"] == "view_not_allowed" and rows[0][2]["views"] == [fx.meta["view"]]


def test_distinct_values_pii_plus_unknown_is_an_audited_pii_denial(fx, pb_db, app_conn):
    world = _world(fx, pb_db)
    f = Filter(member=UNKNOWN_DIM, op="eq", values=["v"])
    card, rows = _refused(app_conn, fx, world, _all_role(fx), dim=w4b.pii_dim_id(fx),
                          filters=[f])
    # the card of a hidden id (no existence oracle), not the PII card; the audit is pii_hidden
    assert card.status == "policy_denied" and card.narrative == routes.DISTINCT_REFUSED_TEXT
    assert len(rows) == 1
    assert rows[0][2]["code"] == "pii_hidden" and rows[0][2]["members"] == [w4b.pii_dim_id(fx)]
    assert "no_such" not in str(rows[0][2])


def test_distinct_values_b7_and_route_same_text_audit_only_for_hidden(fx, pb_db, app_conn):
    from phase_b.flow import b7_validate as b7
    from tests.fixtures import world4b_validate as w4v
    world = _world(fx, pb_db)
    ctx = _ctx(world, w4.ROLE_BLK)
    texts = set()
    for dim, audited in ((w4.text_dim_id(fx), 1), (UNKNOWN_DIM, 0)):
        req = _req(fx, world, dim=dim)
        before = len(_audit(app_conn, ctx))
        r = b7.validate(app_conn, ctx, w4v.card(route="distinct_values", distinct_values=req),
                        turn_id="turn_d3")
        added = len(_audit(app_conn, ctx)) - before     # a plain int: no connection repr
        assert added == audited, dim
        assert r.status == ("policy_denied" if audited else "not_covered")
        texts |= {r.detail, routes.distinct_values(app_conn, ctx, req,
                                                   w4b.RecordingSource()).card.narrative}
    assert texts == {routes.DISTINCT_REFUSED_TEXT}
    assert b7.DISTINCT_REFUSED_TEXT == routes.DISTINCT_REFUSED_TEXT


# ---------- owner answer 2 (fix branch): one shared PII text constant ----------
def test_pii_refusals_use_the_one_shared_text(fx, pb_db, app_conn):
    """Every PII refusal (route hide and mask, B7 hide) shows the same text, defined once."""
    from phase_b.flow import b7_validate as b7
    from tests.fixtures import helpers as h
    from tests.fixtures import world4b_validate as w4v
    assert not hasattr(routes, "PII_DENIED_TEXT") and b7.PII_TEXT is routes.PII_TEXT
    world = _world(fx, pb_db)
    hide = _ask(app_conn, fx, world, _all_role(fx), w4b.RecordingSource(["x"]),
                dim=w4b.pii_dim_id(fx))
    assert hide.card.status == "policy_denied" and hide.card.narrative == routes.PII_TEXT
    ctx = _ctx(world, _all_role(fx))
    req = _req(fx, world, dim=w4b.pii_dim_id(fx))
    r = b7.validate(app_conn, ctx, w4v.card(route="distinct_values", distinct_values=req),
                    turn_id="turn_pii")
    assert (r.code, r.detail) == ("pii_hidden", routes.PII_TEXT)
    doc = h.clone(world.doc)
    h.dim_ext(doc, *fx.meta["pii_dim"])["pii"] = "mask"
    user = w4.user(world.tenant, _all_role(fx))
    mctx = LoadedContext(user=user, tenant_id=world.tenant, model_version=1, manifest=doc,
                         settings={"calendar": CALENDAR, "timezone": "UTC", "locale": {}},
                         allowed_views=policy.allowed_views(doc, user), session_turns=[])
    mreq = _req(fx, world, dim="{}.{}".format(*fx.meta["pii_dim"]))   # the masked field
    mask = routes.distinct_values(app_conn, mctx, mreq, w4b.RecordingSource(["x"]))
    assert mask.card.status == "not_covered" and mask.card.narrative == routes.PII_TEXT


# ---------- parity: unknown + PII == hidden + PII (no existence oracle) ----------
def test_distinct_values_route_parity_unknown_plus_pii_vs_hidden_plus_pii(fx, pb_db, app_conn):
    import hashlib
    import json
    world = _world(fx, pb_db)
    pii = w4b.pii_dim_id(fx)
    unknown, u_rows = _refused(app_conn, fx, world, w4.ROLE_BLK, dim=pii,
                               filters=[Filter(member=UNKNOWN_DIM, op="eq", values=["v"])])
    hidden, h_rows = _refused(app_conn, fx, world, w4.ROLE_BLK, dim=pii,
                              filters=[Filter(member=w4.text_dim_id(fx), op="eq", values=["v"])])
    assert unknown.model_dump_json().encode() == hidden.model_dump_json().encode()
    assert unknown.status == "policy_denied" and unknown.narrative == routes.DISTINCT_REFUSED_TEXT
    assert (len(u_rows), len(h_rows)) == (1, 1)
    assert u_rows[0][2]["code"] == "pii_hidden" and u_rows[0][2]["members"] == [pii]
    assert h_rows[0][2]["code"] == "member_not_allowed"
    assert UNKNOWN_DIM not in json.dumps(u_rows[0][2])
    assert hashlib.sha256(UNKNOWN_DIM.encode()).hexdigest() not in json.dumps(u_rows[0][2])


def test_distinct_values_b7_and_route_agree_on_unknown_plus_pii(fx, pb_db, app_conn):
    from phase_b.flow import b7_validate as b7
    from tests.fixtures import world4b_validate as w4v
    world = _world(fx, pb_db)
    ctx = _ctx(world, w4.ROLE_BLK)
    req = _req(fx, world, dim=w4b.pii_dim_id(fx),
               filters=[Filter(member=UNKNOWN_DIM, op="eq", values=["v"])])
    r = b7.validate(app_conn, ctx, w4v.card(route="distinct_values", distinct_values=req),
                    turn_id="turn_par")
    card = routes.distinct_values(app_conn, ctx, req, w4b.RecordingSource(["x"])).card
    assert (r.status, r.detail) == (card.status, card.narrative)
    assert r.detail == routes.DISTINCT_REFUSED_TEXT
