"""Step 2 (index side): unique DB names, overlap text, embed, policy, S2, S3."""
from __future__ import annotations

import pytest

from phase_b.s1 import loader


def test_overlap_text_never_shows_100_below_one():
    assert loader._pct(0.9996) == "99.96%"
    assert loader._pct(0.99999) == "99.99%"
    assert loader._pct(1.0) == "100.0%"
    assert loader._pct(0.9) == "90.0%"
    assert loader._pct(0.9544) == "95.4%"


# ================= helpers =================
import re
import uuid
from types import SimpleNamespace

import psycopg

from phase_b import config
from phase_b.config import LIMITS
from phase_b.contracts.user import UserContext
from phase_b.db import connect, migrate
from phase_b.index import cards, embed, policy, s2, s3
from phase_b.s1.runner import ReadOnlyRunner
from tests.conftest import FIXTURES as TEST_FIXTURES
from tests.fixtures import helpers as h
from tests.fixtures.fake_embed import fake_embed

TEXT_DIM = {"alpha": ("events_a", "region_code"), "beta": ("flows_b", "channel_b")}
GRANTED_ROLE = "role_g"


def _user(tenant: str, *roles: str, attributes=None) -> UserContext:
    return UserContext(tenant_id=tenant, user_id="u1", roles=list(roles),
                       attributes=attributes or {})


def _grant(fx, op: str, values: list[str], role: str = GRANTED_ROLE, column: str | None = None):
    ds, col = TEXT_DIM[fx.name]
    schema = fx.meta["fact_table"].split(".")[0]
    return {"role": role, "dataset": {"parts": [schema, ds]}, "column": column or col,
            "op": op, "value_source": "literal", "values": values}


def _distinct(fx, ds: str, col: str) -> list[str]:
    schema = fx.meta["fact_table"].split(".")[0]
    with psycopg.connect(fx.dsn) as c:
        return [r[0] for r in c.execute(
            f'SELECT DISTINCT {col} FROM {schema}.{ds} WHERE {col} IS NOT NULL ORDER BY 1')]


def _doc(fx, *mutations) -> dict:
    doc = h.clone(h.read_doc(fx.model))
    for mut in mutations:
        mut(doc, fx)
    return doc


def m_scoped_role(doc, fx):
    """A role with one `in` grant on the text column of the fact dataset (first value only)."""
    ds, col = TEXT_DIM[fx.name]
    first = _distinct(fx, ds, col)[0]
    t = h.tenant(doc)
    t["roles"].append({"name": GRANTED_ROLE, "access_scope": "grants"})
    t["row_grants"].append(_grant(fx, "in", [first]))


def m_op(op: str, values: list[str]):
    def mut(doc, fx):
        m_scoped_role(doc, fx)
        h.tenant(doc)["row_grants"].append(_grant(fx, op, values))
    return mut


def m_deny(doc, fx):
    ds, col = TEXT_DIM[fx.name]
    role = h.tenant(doc)["roles"][0]
    role.setdefault("deny_rules", []).append(_grant(fx, "eq", ["zzz"], role=role["name"]))


def m_pii(mode: str):
    def mut(doc, fx):
        h.dim_ext(doc, *fx.meta["pii_dim"])["pii"] = mode
    return mut


def m_cap(doc, fx):
    h.dim_ext(doc, *TEXT_DIM[fx.name])["cardinality_cap"] = 2


def m_live_mode(doc, fx):
    h.dim_ext(doc, *TEXT_DIM[fx.name])["lookup_mode"] = "live"


def m_short(flag: bool):
    def mut(doc, fx):
        h.dim_ext(doc, *TEXT_DIM[fx.name])["allow_short_codes"] = flag
    return mut


def m_synonyms(words: list[str]):
    def mut(doc, fx):
        h.metric(doc, fx.meta["fact"], fx.meta["measure"])["ai_context"] = {"synonyms": words}
    return mut


def _world(fx, app_conn, *mutations, cards_on=True, index=True) -> SimpleNamespace:
    doc = _doc(fx, *mutations)
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    w = SimpleNamespace(doc=doc, tenant=tenant, version=1, conn=app_conn, fx=fx,
                        dim=".".join(TEXT_DIM[fx.name]), report=None)
    if cards_on:
        w.n_cards = cards.build_cards(app_conn, tenant, 1, doc, fake_embed)
    if index:
        with ReadOnlyRunner(fx.dsn, budget=300) as runner:
            w.report = s2.build_value_index(app_conn, tenant, 1, doc, runner)
    return w


def _put_values(conn, tenant, version, rows):
    """rows: (dimension_id, value, short_code, policy_tags | None) written straight to S2."""
    from psycopg.types.json import Jsonb
    with connect.tenant_scope(conn, tenant):
        for dim, value, short, tags in rows:
            conn.execute(
                "INSERT INTO phase_b.value_index (tenant_id, model_version, dimension_id, value,"
                " policy_tags, norm, is_short_code) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (tenant, version, dim, value, Jsonb(tags) if tags is not None else None,
                 s2.normalize(value), short))
    s2.invalidate(conn, tenant, version)


def _scan(w, text, user, codes=()):
    return s2.scan(w.conn, w.tenant, w.version, text, list(codes), w.doc, user)


# ================= unique database names =================
def test_throwaway_database_names_carry_the_run_id(pb_db):
    from tests.fixtures import gen_alpha, gen_beta
    from tests.fixtures.runid import RUN

    assert re.fullmatch(r"[0-9a-f]{8}", RUN)
    for name in (pb_db, gen_alpha.DBNAME, gen_beta.DBNAME):
        assert name.endswith("_" + RUN)
        migrate._refuse_unless_droppable(config.ADMIN_DSN, name)  # the guard accepts them
    assert gen_alpha.READER.endswith(RUN) and gen_beta.READER.endswith(RUN)


# ================= embed =================
def test_embed_uses_platform_model_and_loads_lazily():
    assert embed.MODEL_NAME == "BAAI/bge-small-en-v1.5"
    assert config.EMBEDDING_DIM == 384
    assert embed._model is None            # nothing loaded by importing / by these tests
    assert embed.embed([]) == []           # no model needed for nothing
    assert embed._model is None


def test_fake_embed_has_the_platform_dimension_and_wrong_dims_are_refused():
    v = fake_embed(["alpha beta"])[0]
    assert len(v) == config.EMBEDDING_DIM
    embed.check_dim([v])
    with pytest.raises(ValueError, match="embedding_dim_mismatch"):
        embed.check_dim([[0.0] * 3])


# ================= policy =================
def test_policy_zero_grant_roles_unknown_roles_and_all_rows(fx):
    doc = _doc(fx, lambda d, f: h.tenant(d)["roles"].append(
        {"name": "role_none", "access_scope": "grants"}))
    # owner 19 Dec 2026 (amendment 6): a role with no grant entry keeps its views; governed data is DENIED
    info = policy.get_model(doc)
    ds0 = fx.meta["governed"]
    assert policy.allowed_views(doc, _user("t", "role_none")) == set(info.views)
    assert not [m for m in policy.allowed_members(doc, _user("t", "role_none"))
                if info.dataset_of(m) == ds0]
    assert policy.allowed_views(doc, _user("t", "no_such_role")) == set()      # zero known roles (L9)
    assert policy.allowed_views(doc, _user("t")) == set()                      # zero roles (L9)
    assert policy.resolve(doc, _user("t", "role_none"), fx.meta["view"], ds0).kind == "DENIED"
    allrows = next(r["name"] for r in h.tenant(doc)["roles"] if r["access_scope"] == "all_rows")
    assert policy.resolve(doc, _user("t", allrows), fx.meta["view"], ds0).kind == "ALL_ROWS"
    assert policy.allowed_views(doc, _user("t", allrows))


def test_policy_allowed_views_and_column_blocks(fx):
    doc = _doc(fx)
    t = h.tenant(doc)
    role = next(r for r in t["roles"] if r.get("allowed_views")) if fx.name == "beta" \
        else t["roles"][0]
    plain = policy.ModelInfo(doc)
    victim = plain.view_members(next(iter(plain.views)))[0]
    role["column_blocks"] = [victim]
    doc = h.clone(doc)              # a fresh document: parsed models are cached by identity
    u = _user("t", role["name"])
    members = policy.allowed_members(doc, u)
    assert victim not in members
    expect = set(role["allowed_views"]) if role.get("allowed_views") else set(plain.views)
    assert policy.allowed_views(doc, u) == expect
    assert all(policy.view_member_id(v) in members for v in expect)
    if fx.name == "beta":      # view_d is not allowed for role_b: none of its members leak
        assert "snap_b.measure_h" not in members and "view:view_d" not in members


def test_policy_grant_values_and_value_visible(fx):
    doc = _doc(fx, m_scoped_role)
    ds, col = TEXT_DIM[fx.name]
    key = f"{ds}.{col}"
    u = _user("t", GRANTED_ROLE)
    first = _distinct(fx, ds, col)[0]
    acc = policy.resolve(doc, u, fx.meta["view"], ds)
    assert acc.kind == "GRANTS" and [(p.key, p.values) for p in acc.predicates] == [
        (key, frozenset({first}))]
    dim = key
    assert policy.value_visible({key: [first, "x"]}, doc, u, dim)
    assert not policy.value_visible({key: ["other"]}, doc, u, dim)
    assert not policy.value_visible({key: []}, doc, u, dim)       # empty tag set: fail closed
    # S1 (owner): on a governed dataset, no tags / no grants = nothing is visible
    assert not policy.value_visible(None, doc, u, dim)
    assert not policy.value_visible({}, doc, u, dim)
    assert not policy.value_visible({key: ["other"]}, doc, _user("t", "no_such"), dim)
    # an ungoverned dataset is controlled only by allowed_views and column_blocks
    free = fx.meta["dimension_member"]
    assert policy.value_visible(None, doc, u, free)
    assert not policy.value_visible(None, doc, _user("t", "no_such"), free)   # no view allowed


def test_policy_all_rows_sees_governed_values_and_grants_combine_with_or(fx):
    ds, col = TEXT_DIM[fx.name]
    key = f"{ds}.{col}"
    other = "seg_id" if fx.name == "alpha" else "entity_key"
    def mut(doc, f):
        m_scoped_role(doc, f)
        h.tenant(doc)["row_grants"].append(_grant(f, "in", ["9"], column=other))
    doc = _doc(fx, mut)
    allrows = next(r["name"] for r in h.tenant(doc)["roles"] if r["access_scope"] == "all_rows")
    assert policy.value_visible(None, doc, _user("t", allrows), key)
    first = _distinct(fx, ds, col)[0]
    u = _user("t", GRANTED_ROLE)
    # visible when ANY grant on the dataset overlaps the tags
    assert policy.value_visible({key: [first], f"{ds}.{other}": []}, doc, u, key)
    assert policy.value_visible({key: [], f"{ds}.{other}": ["9"]}, doc, u, key)
    assert not policy.value_visible({key: ["zz"], f"{ds}.{other}": ["8"]}, doc, u, key)


def test_policy_user_attribute_grants(fx):
    def mut(doc, fx_):
        m_scoped_role(doc, fx_)
        g = h.tenant(doc)["row_grants"][-1]
        g.update(value_source="user_attribute", attribute="attr_a", values=[])
    doc = _doc(fx, mut)
    key = ".".join(TEXT_DIM[fx.name])
    ds, view = TEXT_DIM[fx.name][0], fx.meta["view"]
    acc = policy.resolve(doc, _user("t", GRANTED_ROLE, attributes={"attr_a": ["v9"]}), view, ds)
    assert [(p.key, p.values) for p in acc.predicates] == [(key, frozenset({"v9"}))]
    acc = policy.resolve(doc, _user("t", GRANTED_ROLE), view, ds)             # no attribute: none
    assert [(p.key, p.values) for p in acc.predicates] == [(key, frozenset())]
    assert acc.kind == "DENIED"                                               # amendment 6: governed


# ================= routing (S2) =================
def test_route_rules(fx):
    ds, col = TEXT_DIM[fx.name]
    dim = f"{ds}.{col}"
    assert s2.route(_doc(fx), dim) == "indexed"
    assert s2.route(_doc(fx, m_pii("hide")), ".".join(fx.meta["pii_dim"])) == "excluded"
    assert s2.route(_doc(fx, m_pii("mask")), ".".join(fx.meta["pii_dim"])) == "excluded"
    assert s2.route(_doc(fx, m_live_mode), dim) == "live"
    for op, vals in (("neq", ["a"]), ("not_in", ["a", "b"]), ("gte", ["a"]), ("lte", ["a"]),
                     ("between", ["a", "b"])):
        assert s2.route(_doc(fx, m_op(op, vals)), dim) == "live", op
    assert s2.route(_doc(fx, m_scoped_role), dim) == "indexed"      # eq / in only: policy tags
    assert s2.route(_doc(fx, m_deny), dim) == "live"                # v1: deny rules -> live
    assert s2.route(_doc(fx), "no.such_member") == "excluded"
    # a measure is not a dimension
    assert s2.route(_doc(fx), f"{fx.meta['fact']}.{fx.meta['measure']}") == "excluded"


def test_deny_rule_dataset_is_live_in_the_shipped_beta_model():
    doc = h.read_doc(TEST_FIXTURES / "beta" / "model.yaml")
    assert s2.route(doc, "ledger_b.zone_b") == "live"


# ================= S2 build =================
def test_pii_dimension_has_no_s2_rows_and_cannot_be_looked_up(fx, app_conn):
    dim = ".".join(fx.meta["pii_dim"])
    w = _world(fx, app_conn, m_pii("hide"), cards_on=False)
    assert dim in w.report.excluded
    n = _count(w, dim)
    assert n == 0
    stub = s2.StubLiveLookup({dim: ["leak"]})
    u = _user(w.tenant, next(r["name"] for r in h.tenant(w.doc)["roles"]
                             if r["access_scope"] == "all_rows"))
    with pytest.raises(s2.LookupRefused) as e:
        s2.lookup_values(dim, "x", w.doc, u, stub, conn=app_conn, tenant_id=w.tenant, version=1)
    assert e.value.code == "dimension_excluded" and stub.calls == []


def _count(w, dim) -> int:
    with connect.tenant_scope(w.conn, w.tenant):
        return w.conn.execute(
            "SELECT count(*) FROM phase_b.value_index WHERE tenant_id=%s AND dimension_id=%s",
            (w.tenant, dim)).fetchone()[0]


def _allrows_user(w):
    return _user(w.tenant, next(r["name"] for r in h.tenant(w.doc)["roles"]
                                if r["access_scope"] == "all_rows"))


def test_above_cardinality_cap_the_dimension_is_live_with_zero_rows(fx, app_conn):
    w = _world(fx, app_conn, m_cap, cards_on=False)
    assert w.report.live[w.dim] == "cardinality_cap"
    assert _count(w, w.dim) == 0
    assert s2.route(w.doc, w.dim) == "indexed"                        # static rules only
    assert s2.route(w.doc, w.dim, conn=app_conn, tenant_id=w.tenant, version=1) == "live"
    stub = s2.StubLiveLookup({w.dim: ["v_live"]})
    out = s2.lookup_values(w.dim, "anything", w.doc, _allrows_user(w), stub, conn=app_conn,
                           tenant_id=w.tenant, version=1)
    assert out == ["v_live"] and [c[:2] for c in stub.calls] == [(w.dim, "anything")]
    assert _scan(w, "show " + _distinct(fx, *TEXT_DIM[fx.name])[0], _allrows_user(w)) == []


def test_indexed_dimension_rows_and_lookup_path(fx, app_conn):
    w = _world(fx, app_conn, cards_on=False)
    values = _distinct(fx, *TEXT_DIM[fx.name])
    assert w.report.rows[w.dim] == len(values) and _count(w, w.dim) == len(values)
    stub = s2.StubLiveLookup()
    out = s2.lookup_values(w.dim, values[0].upper(), w.doc, _allrows_user(w), stub, conn=app_conn,
                           tenant_id=w.tenant, version=1)
    assert values[0] in out and stub.calls == []                       # indexed: no live call


@pytest.mark.parametrize("op,vals", [("neq", ["a"]), ("gte", ["a"]), ("between", ["a", "z"]),
                                     ("not_in", ["a"]), ("lte", ["z"])])
def test_non_equality_grant_routes_live_and_writes_no_rows(fx, app_conn, op, vals):
    w = _world(fx, app_conn, m_op(op, vals), cards_on=False)
    assert w.report.live[w.dim] == "static" and _count(w, w.dim) == 0
    stub = s2.StubLiveLookup({w.dim: ["v1"]})
    out = s2.lookup_values(w.dim, "t", w.doc, _allrows_user(w), stub, conn=app_conn,
                           tenant_id=w.tenant, version=1)
    assert out == ["v1"] and len(stub.calls) == 1


def test_deny_rule_dimension_is_live(fx, app_conn):
    w = _world(fx, app_conn, m_deny, cards_on=False)
    assert w.report.live[w.dim] == "static" and _count(w, w.dim) == 0


def test_eq_in_grant_is_indexed_with_policy_tags_from_the_data(fx, app_conn):
    ds, col = TEXT_DIM[fx.name]
    other = "seg_id" if fx.name == "alpha" else "entity_key"   # a second column on the fact
    first = _distinct(fx, ds, col)[0]
    def mut(doc, f):
        m_scoped_role(doc, f)
        h.tenant(doc)["row_grants"][-1]["column"] = other
        h.tenant(doc)["row_grants"][-1]["values"] = ["1", "2"]
    w = _world(fx, app_conn, mut, cards_on=False)
    schema = fx.meta["fact_table"].split(".")[0]
    with psycopg.connect(fx.dsn) as c:
        expect = {str(r[0]) for r in c.execute(
            f"SELECT DISTINCT {other} FROM {schema}.{ds} WHERE {col} = %s AND {other} IS NOT NULL",
            (first,))}
    with connect.tenant_scope(app_conn, w.tenant):
        tags = app_conn.execute(
            "SELECT policy_tags FROM phase_b.value_index WHERE tenant_id=%s AND dimension_id=%s "
            "AND value=%s", (w.tenant, w.dim, first)).fetchone()[0]
    assert set(tags[f"{ds}.{other}"]) == expect and expect


# ================= S2 scan =================
def test_user_granted_one_value_never_sees_the_other_values(fx, app_conn):
    w = _world(fx, app_conn, m_scoped_role, cards_on=False)
    values = _distinct(fx, *TEXT_DIM[fx.name])
    first, others = values[0], values[1:]
    u = _user(w.tenant, GRANTED_ROLE)
    text = "compare " + " and ".join(values)
    hits = _scan(w, text, u)
    assert {x.value for x in hits} == {first}
    assert _scan(w, text, _allrows_user(w)) and {x.value for x in _scan(
        w, text, _allrows_user(w))} == set(values)
    stub = s2.StubLiveLookup()
    got = s2.lookup_values(w.dim, "", w.doc, u, stub, conn=app_conn, tenant_id=w.tenant,
                           version=1)
    assert got == [first] and not set(others) & set(got)
    assert _scan(w, text, _user(w.tenant, "no_such_role")) == []      # no role, no values


def test_scan_exact_longest_first_word_boundaries_and_positions(fx, app_conn):
    w = _world(fx, app_conn, cards_on=False, index=False)
    dim = w.dim
    _put_values(w.conn, w.tenant, 1, [(dim, "aaa", False, None), (dim, "aaa bbb", False, None),
                                      (dim, "ccc", False, None), (dim, "dd", False, None)])
    u = _allrows_user(w)
    hits = _scan(w, "see aaa bbb now", u)
    assert [(x.value, x.start, x.end) for x in hits] == [("aaa bbb", 4, 11)]   # longest wins
    assert _scan(w, "xaaa ccc_x aaab", u) == []                              # inside words
    assert [x.value for x in _scan(w, "CCC, then Aaa.", u)] == ["ccc", "aaa"]  # case-insensitive
    assert _scan(w, "dd", u) == []                                           # below min length
    assert LIMITS.min_value_match_length == 3


def test_value_of_an_excluded_or_unallowed_dimension_is_never_matched(fx, app_conn):
    w = _world(fx, app_conn, m_pii("hide"), cards_on=False, index=False)
    pii = ".".join(fx.meta["pii_dim"])
    _put_values(w.conn, w.tenant, 1, [(pii, "piival", False, None), (w.dim, "okval", False, None)])
    u = _allrows_user(w)
    assert [x.value for x in _scan(w, "piival okval", u)] == ["okval"]
    # a column block removes the dimension for the role
    doc = h.clone(w.doc)
    role = next(r for r in h.tenant(doc)["roles"] if r["access_scope"] == "all_rows")
    role["column_blocks"] = [w.dim]
    w.doc = doc
    assert _scan(w, "piival okval", u) == []


def test_short_codes_exact_case_sensitive_whole_word_never_stop_word(fx, app_conn):
    w = _world(fx, app_conn, m_short(True), cards_on=False, index=False)
    dim = w.dim
    _put_values(w.conn, w.tenant, 1, [(dim, "XQ", True, None), (dim, "in", True, None),
                                      (dim, "zq", True, None)])
    u = _allrows_user(w)
    assert [(x.value, x.start) for x in _scan(w, "measure_a for XQ please", u)] == [("XQ", 14)]
    assert _scan(w, "measure_a for xq please", u) == []                 # other case
    assert _scan(w, "measure_a for AXQ and XQB and XQ_9", u) == []       # inside a word
    assert _scan(w, "measure_a in period_a", u) == []                       # a stop word
    assert [x.value for x in _scan(w, "zq, then XQ.", u)] == ["zq", "XQ"]


def test_short_code_values_do_not_match_without_allow_short_codes(fx, app_conn):
    w = _world(fx, app_conn, m_short(False), cards_on=False, index=False)
    _put_values(w.conn, w.tenant, 1, [(w.dim, "XQ", False, None)])
    assert _scan(w, "measure_a for XQ please", _allrows_user(w)) == []
    assert h.dim_ext(w.doc, *TEXT_DIM[fx.name])["allow_short_codes"] is False


def test_builder_marks_short_codes_only_for_allow_short_codes_dimensions(fx, app_conn):
    ds, col = TEXT_DIM[fx.name]
    schema = fx.meta["fact_table"].split(".")[0]
    for flag in (True, False):
        w = _world(fx, app_conn, m_short(flag), cards_on=False)
        with connect.tenant_scope(app_conn, w.tenant):
            n = app_conn.execute(
                "SELECT count(*) FROM phase_b.value_index WHERE tenant_id=%s AND is_short_code",
                (w.tenant,)).fetchone()[0]
        assert n == 0     # fixture values are longer than 2 chars; the flag needs len == 2


def test_raw_code_token_matches_exactly_and_non_ascii_through_norm(fx, app_conn):
    w = _world(fx, app_conn, cards_on=False, index=False)
    _put_values(w.conn, w.tenant, 1, [(w.dim, "AB-12/x", False, None),
                                      (w.dim, "välue_ü", False, None)])
    u = _allrows_user(w)
    # B2 keeps the code whole; the S2 exact match finds it
    hits = _scan(w, "measure_a for AB-12/x last year", u, codes=["AB-12/x"])
    assert [(x.value, x.start, x.end) for x in hits] == [("AB-12/x", 14, 21)]
    assert _scan(w, "measure_a for AB-12/y", u, codes=["AB-12/y"]) == []
    # non-ASCII: accent-insensitive and case-insensitive through the normalized value
    assert [x.value for x in _scan(w, "all VALUE_U rows", u)] == ["välue_ü"]
    assert [x.value for x in _scan(w, "all Välue_Ü rows", u)] == ["välue_ü"]
    assert s2.normalize("Välue_Ü  X") == "value_u x"


# ================= cards and searches =================
def test_one_card_per_member_in_a_view_and_per_view(fx, app_conn):
    w = _world(fx, app_conn, index=False)
    info = policy.get_model(w.doc)
    in_views = {m for m in info.kinds if info.member_views.get(m)}
    assert w.n_cards == len(in_views) + len(info.views)
    with connect.tenant_scope(app_conn, w.tenant):
        rows = app_conn.execute(
            "SELECT member_id, kind, tsv_english IS NOT NULL, tsv_simple IS NOT NULL, "
            "embedding IS NOT NULL FROM phase_b.member_cards WHERE tenant_id=%s",
            (w.tenant,)).fetchall()
    assert len(rows) == w.n_cards and all(r[2] and r[3] and r[4] for r in rows)
    assert {r[1] for r in rows} == {"measure", "dimension", "time_dimension", "view"}


def _q(w, member_id):
    with connect.tenant_scope(w.conn, w.tenant):
        return w.conn.execute(
            "SELECT card_text FROM phase_b.member_cards WHERE tenant_id=%s AND member_id=%s",
            (w.tenant, member_id)).fetchone()[0]


def test_or_full_text_finds_a_card_when_only_two_of_three_words_are_on_it(fx, app_conn):
    w = _world(fx, app_conn, m_synonyms(["term_a term_b"]), index=False)
    mid = f"{fx.meta['fact']}.{fx.meta['measure']}"
    allowed = set(policy.allowed_members(w.doc, _allrows_user(w)))
    q = "term_a term_b zzzunknownword"
    hits = cards.fts_search(w.conn, w.tenant, 1, q, allowed, 10)
    assert mid in [m for m, _ in hits]
    with connect.tenant_scope(w.conn, w.tenant):         # the AND form finds nothing
        and_n = w.conn.execute(
            "SELECT count(*) FROM phase_b.member_cards WHERE tenant_id=%s AND "
            "tsv_english @@ plainto_tsquery('english', %s)", (w.tenant, q)).fetchone()[0]
    assert and_n == 0


def test_non_ascii_card_text_is_found_through_unaccent_and_simple(fx, app_conn):
    w = _world(fx, app_conn, m_synonyms(["välueü ärëa"]), index=False)
    mid = f"{fx.meta['fact']}.{fx.meta['measure']}"
    allowed = set(policy.allowed_members(w.doc, _allrows_user(w)))
    for q in ("valueu", "VÄLUEÜ", "area"):
        assert mid in [m for m, _ in cards.fts_search(w.conn, w.tenant, 1, q, allowed, 10)], q


OPERATOR_ONLY = ["&|!():*<>'\"\\", "a & b", "x:*", "'", "", "   ", "!!!", "<->", "a <-> b", "(((",
                 "\x00", "a\x00b", "x" * 5000, "\\'; DROP TABLE x; --", "ünï & ço", "*:*"]


@pytest.mark.parametrize("text", OPERATOR_ONLY)
def test_or_tsquery_and_fts_never_raise(fx, app_conn, text):
    q = cards.or_tsquery(text)
    assert q is None or re.fullmatch(r"'\w+'( \| '\w+')*", q)
    w = _world(fx, app_conn, index=False)
    allowed = set(policy.allowed_members(w.doc, _allrows_user(w)))
    res = cards.fts_search(w.conn, w.tenant, 1, text, allowed, 10)
    assert isinstance(res, list)
    if q is None:
        assert res == []


def test_operator_only_inputs_give_no_query(fx):
    for text in ("&|!():*<>'\"\\", "'", "", "   ", "!!!", "<->", "(((", "*:*"):
        assert cards.or_tsquery(text) is None
    assert cards.or_tsquery("a & b") == "'a' | 'b'"
    assert cards.or_tsquery("x:*") == "'x'"
    assert cards.or_tsquery("Foo-Bar! foo") == "'foo' | 'bar'"


def test_searches_never_return_a_member_outside_allowed(fx, app_conn):
    w = _world(fx, app_conn, m_synonyms(["term_a term_b"]), index=False)
    everyone = policy.allowed_members(w.doc, _allrows_user(w))
    mid = f"{fx.meta['fact']}.{fx.meta['measure']}"
    qvec = fake_embed(["term_a term_b"])[0]
    text = f"term_a term_b {mid.split('.')[1]} {fx.meta['view']}"
    assert mid == cards.vector_search(w.conn, w.tenant, 1, qvec, everyone, 3)[0][0]
    for allowed in (everyone - {mid}, set(), {mid}, set(list(everyone)[:3])):
        v = cards.vector_search(w.conn, w.tenant, 1, qvec, allowed, 50)
        f = cards.fts_search(w.conn, w.tenant, 1, text, allowed, 50)
        e = cards.exact_search(w.conn, w.tenant, 1, text, allowed)
        assert {m for m, _ in v} <= allowed and {m for m, _ in f} <= allowed
        assert set(e) <= allowed
        if allowed:   # the filter runs before LIMIT: k=1 still returns an allowed member
            assert len(cards.vector_search(w.conn, w.tenant, 1, qvec, allowed, 1)) == 1
    sims = [s for _, s in cards.vector_search(w.conn, w.tenant, 1, qvec, everyone, 50)]
    assert sims == sorted(sims, reverse=True) and all(-1.0001 <= s <= 1.0001 for s in sims)


def test_exact_search_whole_word_case_insensitive_on_name_label_synonym(fx, app_conn):
    w = _world(fx, app_conn, m_synonyms(["term_a term_c"]), index=False)
    allowed = set(policy.allowed_members(w.doc, _allrows_user(w)))
    mid = f"{fx.meta['fact']}.{fx.meta['measure']}"
    name = fx.meta["measure"]
    assert cards.exact_search(w.conn, w.tenant, 1, f"what is the TERM_A Term_C by period_a", allowed) \
        == [mid]
    assert cards.exact_search(w.conn, w.tenant, 1, f"the {name.upper()} please", allowed)[0] == mid
    assert mid not in cards.exact_search(w.conn, w.tenant, 1, "term_aterm_c term_a term_cs", allowed)


# ================= S3 =================
def _payload(w, view=None, filters=None):
    return {"view": view or w.fx.meta["view"],
            "members": [f"{w.fx.meta['fact']}.{w.fx.meta['measure']}"],
            "filters": filters or []}


def test_s3_retired_and_unapproved_entries_are_never_returned(fx, app_conn):
    w = _world(fx, app_conn, cards_on=False, index=False)
    u = _allrows_user(w)
    q = fake_embed(["total term_a by period_a"])[0]
    s3.add_candidate(app_conn, w.tenant, "q1", "total term_a by period_a", _payload(w), fake_embed)
    assert s3.search(app_conn, w.tenant, 1, q, w.doc, u) == []         # not approved yet
    s3.approve(app_conn, w.tenant, "q1")
    got = s3.search(app_conn, w.tenant, 1, q, w.doc, u)
    assert [g["question_id"] for g in got] == ["q1"] and got[0]["similarity"] > 0.99
    s3.retire(app_conn, w.tenant, "q1")
    assert s3.search(app_conn, w.tenant, 1, q, w.doc, u) == []         # retired
    with connect.tenant_scope(app_conn, w.tenant):
        assert app_conn.execute("SELECT status FROM phase_b.approved_questions WHERE "
                                "tenant_id=%s AND question_id='q1'", (w.tenant,)).fetchone()[0] \
            == "retired"


def test_s3_returns_at_most_three_most_similar_and_filters_by_view(fx, app_conn):
    w = _world(fx, app_conn, cards_on=False, index=False)
    u = _allrows_user(w)
    for i in range(5):
        s3.add_candidate(app_conn, w.tenant, f"q{i}", "term_a " * (i + 1) + "measure_a x", _payload(w),
                         fake_embed)
        s3.approve(app_conn, w.tenant, f"q{i}")
    s3.add_candidate(app_conn, w.tenant, "qx", "term_a measure_a", _payload(w, view="no_such_view"),
                     fake_embed)
    s3.approve(app_conn, w.tenant, "qx")
    got = s3.search(app_conn, w.tenant, 1, fake_embed(["term_a measure_a x"])[0], w.doc, u)
    assert len(got) == LIMITS.max_approved_examples == 3
    assert "qx" not in {g["question_id"] for g in got}
    sims = [g["similarity"] for g in got]
    assert sims == sorted(sims, reverse=True)
    assert s3.search(app_conn, w.tenant, 1, fake_embed(["term_a"])[0], w.doc,
                     _user(w.tenant, "no_such_role")) == []


def test_s3_example_with_a_value_the_user_may_not_see_is_dropped(fx, app_conn):
    w = _world(fx, app_conn, m_scoped_role, cards_on=False)
    values = _distinct(fx, *TEXT_DIM[fx.name])
    first, second = values[0], values[1]
    q = fake_embed(["measure_a for segment_1"])[0]
    for qid, val in (("q_ok", first), ("q_bad", second)):
        s3.add_candidate(app_conn, w.tenant, qid, "measure_a for segment_1",
                         _payload(w, filters=[{"member": w.dim, "values": [val]}]), fake_embed)
        s3.approve(app_conn, w.tenant, qid)
    got = s3.search(app_conn, w.tenant, 1, q, w.doc, _user(w.tenant, GRANTED_ROLE))
    assert [g["question_id"] for g in got] == ["q_ok"]
    got = s3.search(app_conn, w.tenant, 1, q, w.doc, _allrows_user(w))
    assert {g["question_id"] for g in got} == {"q_ok", "q_bad"}


def test_s3_example_with_a_pii_literal_is_dropped(fx, app_conn):
    w = _world(fx, app_conn, m_pii("hide"), cards_on=False, index=False)
    pii = ".".join(fx.meta["pii_dim"])
    s3.add_candidate(app_conn, w.tenant, "q_pii", "measure_a for segment_2",
                     _payload(w, filters=[{"member": pii, "values": ["whoever"]}]), fake_embed)
    s3.approve(app_conn, w.tenant, "q_pii")
    assert s3.search(app_conn, w.tenant, 1, fake_embed(["measure_a for segment_2"])[0], w.doc,
                     _allrows_user(w)) == []


def test_tenant_isolation_of_index_rows(fx, app_conn):
    a = _world(fx, app_conn, index=True)
    b = _world(fx, app_conn, cards_on=False, index=False)
    qvec = fake_embed(["x"])[0]
    assert cards.vector_search(app_conn, b.tenant, 1, qvec, {"anything"}, 5) == []
    assert _scan(b, "anything " + a.dim, _allrows_user(b)) == []


# ================= leak-fix round (owner, 17 Dec) =================
GRANT_FREE_ROLE = "role_h"


def m_grant_elsewhere(doc, fx):
    """role_g is granted on the fact dataset; role_h only on another dataset."""
    m_scoped_role(doc, fx)
    ds, col = fx.meta["one_to_one"]
    schema = fx.meta["fact_table"].split(".")[0]
    h.tenant(doc)["roles"].append({"name": GRANT_FREE_ROLE, "access_scope": "grants"})
    h.tenant(doc)["row_grants"].append({
        "role": GRANT_FREE_ROLE, "dataset": {"parts": [schema, ds]}, "column": col,
        "op": "in", "value_source": "literal", "values": ["1"]})


def test_governed_dataset_without_a_matching_grant_shows_nothing(fx, app_conn):
    w = _world(fx, app_conn, m_grant_elsewhere, cards_on=False)
    values = _distinct(fx, *TEXT_DIM[fx.name])
    text = "compare " + " and ".join(values)
    u = _user(w.tenant, GRANT_FREE_ROLE)
    assert w.dim not in policy.allowed_members(w.doc, u)         # the dataset gives no access
    assert _scan(w, text, u) == []
    stub = s2.StubLiveLookup()
    with pytest.raises(s2.LookupRefused):
        s2.lookup_values(w.dim, "", w.doc, u, stub, conn=app_conn, tenant_id=w.tenant, version=1)
    assert stub.calls == []
    assert _scan(w, text, _user(w.tenant, GRANTED_ROLE))        # a matching grant still works


class _ScriptedRunner:
    """Read-only runner stand-in: every dimension has two values; only the first has a
    grant-column row (the second one has NULL in the grant column everywhere)."""

    def run(self, sql, params=None, **kw):
        if "COUNT(DISTINCT" in sql:
            return [(2,)]
        if "IS NOT NULL AND" in sql:                      # (value, grant column) pairs
            return [("val_one", "code_1")]
        return [("val_one",), ("val_two",)]


def test_value_with_only_null_grant_rows_is_hidden_from_a_grants_user(app_conn):
    fx = SimpleNamespace(name="alpha", meta=None)
    doc = h.clone(h.read_doc(TEST_FIXTURES / "alpha" / "model.yaml"))
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    s2.build_value_index(app_conn, tenant, 1, doc, _ScriptedRunner())
    with connect.tenant_scope(app_conn, tenant):
        tags = app_conn.execute(
            "SELECT policy_tags FROM phase_b.value_index WHERE tenant_id=%s AND "
            "dimension_id='events_a.region_code' AND value='val_two'", (tenant,)).fetchone()[0]
    assert tags == {"events_a.region_code": []}            # every grant column key is written
    u = _user(tenant, "role_a")                              # grants user (code_1, code_2)
    w = SimpleNamespace(conn=app_conn, tenant=tenant, version=1, doc=doc)
    got = {(x.dimension_id, x.value) for x in _scan(w, "val_one val_two", u)}
    assert ("events_a.region_code", "val_one") in got
    assert not any(v == "val_two" and d.startswith("events_a.") for d, v in got)


def test_example_with_a_deny_hidden_value_is_not_returned_even_for_all_rows(app_conn):
    fx = SimpleNamespace(name="beta", meta={"view": "view_c", "fact": "ledger_b",
                                            "measure": "measure_g"})
    doc = h.clone(h.read_doc(TEST_FIXTURES / "beta" / "model.yaml"))
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    s3.add_candidate(app_conn, tenant, "q_deny", "term_a by zone_b",
                     {"view": "view_c", "members": ["ledger_b.measure_g"],
                      "filters": [{"member": "ledger_b.zone_b", "values": ["zone_3"]}]},
                     fake_embed)
    s3.approve(app_conn, tenant, "q_deny")
    got = s3.search(app_conn, tenant, 1, fake_embed(["term_a by zone_b"])[0], doc,
                    _user(tenant, "role_b"))                 # all_rows + deny rule zone_3
    assert got == []


def test_example_using_a_column_blocked_member_is_dropped(app_conn):
    doc = h.clone(h.read_doc(TEST_FIXTURES / "alpha" / "model.yaml"))
    role = next(r for r in h.tenant(doc)["roles"] if r["name"] == "role_all")
    role["column_blocks"] = ["events_a.region_code"]
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    base = {"view": "view_a", "members": ["events_a.measure_a"]}
    s3.add_candidate(app_conn, tenant, "q_f", "term_a by code_2char",
                     {**base, "filters": [{"member": "events_a.region_code", "values": ["code_1"]}]},
                     fake_embed)
    s3.add_candidate(app_conn, tenant, "q_m", "term_a by code_2char",
                     {"view": "view_a", "members": ["events_a.region_code"], "filters": []},
                     fake_embed)
    s3.add_candidate(app_conn, tenant, "q_ok", "term_a by code_2char", {**base, "filters": []},
                     fake_embed)
    for q in ("q_f", "q_m", "q_ok"):
        s3.approve(app_conn, tenant, q)
    got = s3.search(app_conn, tenant, 1, fake_embed(["term_a by code_2char"])[0], doc,
                    _user(tenant, "role_all"))
    assert [g["question_id"] for g in got] == ["q_ok"]


def test_example_in_a_disallowed_view_is_never_returned(app_conn):
    doc = h.clone(h.read_doc(TEST_FIXTURES / "beta" / "model.yaml"))
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    s3.add_candidate(app_conn, tenant, "q_d", "term_a snapshot_x",
                     {"view": "view_d", "members": ["snap_b.measure_h"], "filters": []},
                     fake_embed)
    s3.approve(app_conn, tenant, "q_d")
    qv = fake_embed(["term_a snapshot_x"])[0]
    assert s3.search(app_conn, tenant, 1, qv, doc, _user(tenant, "role_b")) == []   # view_d denied
    assert [g["question_id"] for g in
            s3.search(app_conn, tenant, 1, qv, doc, _user(tenant, "role_b2"))] == ["q_d"]


def test_lookup_of_a_member_the_user_may_not_see_is_refused_and_never_goes_live(app_conn):
    doc = h.clone(h.read_doc(TEST_FIXTURES / "beta" / "model.yaml"))
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    stub = s2.StubLiveLookup({"snap_b.entity_key": ["leak"]})
    with pytest.raises(s2.LookupRefused) as e:        # view_d is not allowed for role_b
        s2.lookup_values("snap_b.entity_key", "x", doc, _user(tenant, "role_b"), stub,
                         conn=app_conn, tenant_id=tenant, version=1)
    assert e.value.code == "dimension_not_allowed" and stub.calls == []


def test_lookup_returns_visible_values_even_when_many_hidden_values_rank_first(app_conn):
    doc = h.clone(h.read_doc(TEST_FIXTURES / "alpha" / "model.yaml"))
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    dim, key = "events_a.region_code", "events_a.region_code"
    rows = [(dim, f"xval{i:03d}", False, {key: ["code_9"]}) for i in range(700)]
    rows += [(dim, f"xvalzzzzzzzzzzzz{i}", False, {key: ["code_1"]}) for i in range(3)]
    conn = app_conn
    _put_values(conn, tenant, 1, rows)
    got = s2.lookup_values(dim, "xval", doc, _user(tenant, "role_a"), s2.StubLiveLookup(),
                           conn=conn, tenant_id=tenant, version=1)
    assert sorted(got) == [f"xvalzzzzzzzzzzzz{i}" for i in range(3)]


def test_english_stop_words_live_in_config():
    from phase_b import config as cfg
    assert {"in", "the", "of"} <= cfg.ENGLISH_STOP_WORDS
    assert not hasattr(s2, "STOP_WORDS")


def test_no_pgvector_dependency():
    import tomllib
    deps = tomllib.loads((TEST_FIXTURES.parent.parent / "pyproject.toml").read_text())
    assert not any(d.lower().startswith("pgvector") for d in deps["project"]["dependencies"])


# ================= N1: one resolver, per (role, view, dataset) =================
TIME_DIM = {"alpha": "events_a.date_a", "beta": "flows_b.date_b"}
VIEW_X = "view_x"


def _view_x(fx, with_text_dim: bool) -> dict:
    ds, col = TEXT_DIM[fx.name]
    return {"name": VIEW_X, "datasets": [ds], "measures": [f"{fx.meta['fact']}.{fx.meta['measure']}"],
            "dimensions": [f"{ds}.{col}"] if with_text_dim else [],
            "time_dimensions": [TIME_DIM[fx.name]],
            "ext": {"default_time_dim": TIME_DIM[fx.name],
                    "default_kpis": [f"{fx.meta['fact']}.{fx.meta['measure']}"]}}


def m_roles(*, x_scope="all_rows", x_views=(VIEW_X,), x_grant=None, text_dim_in_x=False,
            a_views=None):
    """role_A: grants on v1, allows the fixture view (or `a_views`); role_X as given;
    a second view `view_x` over the fact dataset."""
    def mut(doc, fx):
        v1, v2 = _distinct(fx, *TEXT_DIM[fx.name])[:2]
        t = h.tenant(doc)
        h.views(doc).append(_view_x(fx, text_dim_in_x))
        t["roles"].append({"name": "role_A", "access_scope": "grants",
                           "allowed_views": list(a_views or [fx.meta["view"]])})
        t["row_grants"].append(_grant(fx, "in", [v1], role="role_A"))
        x = {"name": "role_X", "access_scope": x_scope}
        if x_views is not None:
            x["allowed_views"] = list(x_views)
        t["roles"].append(x)
        if x_grant is not None:
            t["row_grants"].append(_grant(fx, "in", [v2], role="role_X"))
    return mut


def _fact(fx) -> str:
    return TEXT_DIM[fx.name][0]


def _vals(fx):
    return _distinct(fx, *TEXT_DIM[fx.name])


def test_resolve_each_access_outcome(fx):
    doc = _doc(fx, m_roles())
    v1 = _vals(fx)[0]
    fact, va = _fact(fx), fx.meta["view"]
    key = ".".join(TEXT_DIM[fx.name])
    free = fx.meta["one_to_one"][0]
    A, X = _user("t", "role_A"), _user("t", "role_X")
    assert policy.resolve(doc, A, va, free).kind == "UNRESTRICTED"            # ungoverned
    assert policy.resolve(doc, X, VIEW_X, fact).kind == "ALL_ROWS"
    acc = policy.resolve(doc, A, va, fact)
    assert acc.kind == "GRANTS" and [(p.key, p.op, p.values) for p in acc.predicates] == [
        (key, "in", frozenset({v1}))]
    assert policy.resolve(doc, X, va, fact).kind == "DENIED"                   # X not eligible
    assert policy.resolve(doc, X, va, free).kind == "DENIED"                   # no role at all
    assert policy.resolve(doc, _user("t", "no_such"), va, fact).kind == "DENIED"
    assert policy.resolve(doc, A, VIEW_X, fact).kind == "DENIED"               # A: view not allowed


def test_resolve_grants_role_without_a_grant_on_the_dataset_is_denied(fx):
    doc = _doc(fx, m_grant_elsewhere)
    assert policy.resolve(doc, _user("t", GRANT_FREE_ROLE), fx.meta["view"],
                          _fact(fx)).kind == "DENIED"


def test_n1_all_rows_role_without_the_view_does_not_widen_a_grants_role(fx, app_conn):
    w = _world(fx, app_conn, m_roles(), cards_on=False)
    u = _user(w.tenant, "role_A", "role_X")
    v1, rest = _vals(fx)[0], _vals(fx)[1:]
    text = "compare " + " and ".join(_vals(fx))
    assert policy.resolve(w.doc, u, fx.meta["view"], _fact(fx)).kind == "GRANTS"
    assert {x.value for x in _scan(w, text, u)} == {v1}                # scan
    got = s2.lookup_values(w.dim, "", w.doc, u, s2.StubLiveLookup(), conn=app_conn,
                           tenant_id=w.tenant, version=1)
    assert got == [v1]                                                   # lookup_values
    for qid, val in (("q_ok", v1), ("q_bad", rest[0])):                  # s3 examples
        s3.add_candidate(app_conn, w.tenant, qid, "term_a by segment_1",
                         _payload(w, filters=[{"member": w.dim, "values": [val]}]), fake_embed)
        s3.approve(app_conn, w.tenant, qid)
    ex = s3.search(app_conn, w.tenant, 1, fake_embed(["term_a by segment_1"])[0], w.doc, u)
    assert [e["question_id"] for e in ex] == ["q_ok"]
    # X alone sees the members of view_x only, and A sees nothing through view_x
    assert f"{fx.meta['fact']}.{fx.meta['measure']}" in policy.allowed_members(w.doc, u)


def test_twin_n1_grants_role_in_another_view_does_not_widen(fx, app_conn):
    w = _world(fx, app_conn, m_roles(x_scope="grants", x_grant=True), cards_on=False)
    u = _user(w.tenant, "role_A", "role_X")
    v1, v2 = _vals(fx)[:2]
    assert policy.resolve(w.doc, u, fx.meta["view"], _fact(fx)).kind == "GRANTS"
    assert {x.value for x in _scan(w, "see " + " ".join(_vals(fx)), u)} == {v1}
    got = s2.lookup_values(w.dim, "", w.doc, u, s2.StubLiveLookup(), conn=app_conn,
                           tenant_id=w.tenant, version=1)
    assert got == [v1] and v2 not in got


def test_empty_allowed_views_means_zero_views_never_all(fx, app_conn):
    def mut(doc, f):
        h.tenant(doc)["roles"].append(
            {"name": "role_empty", "access_scope": "all_rows", "allowed_views": []})
        h.tenant(doc)["roles"].append(
            {"name": "role_none_set", "access_scope": "all_rows"})
    w = _world(fx, app_conn, mut, cards_on=False)
    empty, anyv = _user(w.tenant, "role_empty"), _user(w.tenant, "role_none_set")
    assert policy.allowed_views(w.doc, empty) == set()
    assert policy.allowed_members(w.doc, empty) == set()
    assert policy.allowed_views(w.doc, anyv) == set(policy.get_model(w.doc).views)   # None = all
    text = "see " + " ".join(_vals(fx))
    assert _scan(w, text, empty) == []
    with pytest.raises(s2.LookupRefused):
        s2.lookup_values(w.dim, "", w.doc, empty, s2.StubLiveLookup(), conn=app_conn,
                         tenant_id=w.tenant, version=1)
    assert {x.value for x in _scan(w, text, anyv)} == set(_vals(fx))


def test_shared_dataset_two_views_are_resolved_per_view(fx, app_conn):
    w = _world(fx, app_conn, m_roles(text_dim_in_x=True), cards_on=False)
    A, X, AX = (_user(w.tenant, *r) for r in (("role_A",), ("role_X",), ("role_A", "role_X")))
    fact, va = _fact(fx), fx.meta["view"]
    assert policy.resolve(w.doc, AX, va, fact).kind == "GRANTS"              # X does not widen A
    assert policy.resolve(w.doc, AX, VIEW_X, fact).kind == "ALL_ROWS"        # X sees all on view_x
    assert policy.resolve(w.doc, A, VIEW_X, fact).kind == "DENIED"
    text = "see " + " ".join(_vals(fx))
    assert {x.value for x in _scan(w, text, A)} == {_vals(fx)[0]}
    assert {x.value for x in _scan(w, text, X)} == set(_vals(fx))            # X: all, via view_x
    assert {x.value for x in _scan(w, text, AX)} == set(_vals(fx))           # value is in view_x


def test_deny_and_column_block_stay_anded_when_another_role_has_all_rows(fx, app_conn):
    ds, col = TEXT_DIM[fx.name]
    measure = f"{fx.meta['fact']}.{fx.meta['measure']}"
    def mut(doc, f):
        t = h.tenant(doc)
        t["roles"].append({"name": "role_Y", "access_scope": "all_rows"})
        t["roles"].append({"name": "role_D", "access_scope": "grants", "column_blocks": [measure],
                           "deny_rules": [_grant(f, "eq", ["zzz"], role="role_D")]})
        t["row_grants"].append(_grant(f, "in", ["zzz"], role="role_D"))
    w = _world(fx, app_conn, mut, cards_on=False)
    u = _user(w.tenant, "role_Y", "role_D")
    acc = policy.resolve(w.doc, u, fx.meta["view"], ds)
    assert acc.kind == "ALL_ROWS" and len(acc.denies) >= 1 and measure in acc.blocked
    assert measure not in policy.allowed_members(w.doc, u)                   # block not weakened
    assert measure in policy.allowed_members(w.doc, _user(w.tenant, "role_Y"))
    assert not policy.value_visible(None, w.doc, u, w.dim)                   # deny: fail closed
    assert s2.route(w.doc, w.dim) == "live"
    assert _scan(w, "see " + " ".join(_vals(fx)), u) == []


def test_deny_and_column_block_of_a_role_not_eligible_for_the_view_still_apply(fx, app_conn):
    ds, col = TEXT_DIM[fx.name]
    measure = f"{fx.meta['fact']}.{fx.meta['measure']}"
    def mut(doc, f):
        t = h.tenant(doc)
        t["roles"].append({"name": "role_Y", "access_scope": "all_rows"})
        t["roles"].append({"name": "role_D", "access_scope": "grants", "allowed_views": [], "column_blocks": [measure],
                           "deny_rules": [_grant(f, "eq", ["zzz"], role="role_D")]})
        t["row_grants"].append(_grant(f, "in", ["zzz"], role="role_D"))
    w = _world(fx, app_conn, mut, cards_on=False)
    u = _user(w.tenant, "role_Y", "role_D")
    acc = policy.resolve(w.doc, u, fx.meta["view"], ds)
    assert acc.kind == "ALL_ROWS" and len(acc.denies) >= 1 and measure in acc.blocked
    assert measure not in policy.allowed_members(w.doc, u)                   # block not weakened
    assert measure in policy.allowed_members(w.doc, _user(w.tenant, "role_Y"))
    assert not policy.value_visible(None, w.doc, u, w.dim)                   # deny: fail closed
    assert s2.route(w.doc, w.dim) == "live"
    assert _scan(w, "see " + " ".join(_vals(fx)), u) == []


def test_or_across_two_eligible_grants_roles_on_one_dataset(fx, app_conn):
    def mut(doc, f):
        v1, v2 = _distinct(f, *TEXT_DIM[f.name])[:2]
        t = h.tenant(doc)
        for name, v in (("role_G1", v1), ("role_G2", v2)):
            t["roles"].append({"name": name, "access_scope": "grants"})
            t["row_grants"].append(_grant(f, "in", [v], role=name))
    w = _world(fx, app_conn, mut, cards_on=False)
    u = _user(w.tenant, "role_G1", "role_G2")
    v1, v2 = _vals(fx)[:2]
    assert {x.value for x in _scan(w, "see " + " ".join(_vals(fx)), u)} == {v1, v2}
    got = s2.lookup_values(w.dim, "", w.doc, u, s2.StubLiveLookup(), conn=app_conn,
                           tenant_id=w.tenant, version=1)
    assert set(got) == {v1, v2}


def test_s3_view_filter_alone_drops_an_example_whose_member_is_in_an_allowed_view(app_conn):
    doc = h.clone(h.read_doc(TEST_FIXTURES / "beta" / "model.yaml"))
    tenant = f"t_{uuid.uuid4().hex[:10]}"
    member = "entities_b.entity_kind"                  # in view_b (allowed) and view_d (denied)
    assert member in policy.allowed_members(doc, _user(tenant, "role_b"))
    for qid, view in (("q_bad_view", "view_d"), ("q_good_view", "view_b")):
        s3.add_candidate(app_conn, tenant, qid, "term_a by kind_x",
                         {"view": view, "members": [member], "filters": []}, fake_embed)
        s3.approve(app_conn, tenant, qid)
    got = s3.search(app_conn, tenant, 1, fake_embed(["term_a by kind_x"])[0], doc,
                    _user(tenant, "role_b"))
    assert [g["question_id"] for g in got] == ["q_good_view"]


def test_test_lock_can_be_taken_again_after_release():
    from tests.fixtures import lock
    one = lock.try_acquire(config.ADMIN_DSN, lock_id=lock.LOCK_ID + 2)
    assert one is not None
    assert lock.try_acquire(config.ADMIN_DSN, lock_id=lock.LOCK_ID + 2) is None
    one.close()
    again = lock.try_acquire(config.ADMIN_DSN, lock_id=lock.LOCK_ID + 2)
    assert again is not None
    again.close()
