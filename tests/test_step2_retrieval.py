"""Step 2 tests: B2 normalize and B3 retrieve (spec 5.2, 14.2). Both fixtures, fake embedding.
Synthetic names only. The real embedding model is never loaded here."""
from __future__ import annotations

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import b3_retrieve
from phase_b.flow.b2_normalize import normalize
from phase_b.flow.b3_retrieve import retrieve, rrf
from phase_b.index import policy
from phase_b.s1.loader import load
from phase_b.s1.publish import publish
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures.fake_embed import fake_embed

ALL_USER = {"alpha": "role_all", "beta": "role_b2"}
# (role, hidden dimension, hidden value, visible dimension, visible value) for the policy test.
# beta: a deny rule makes ledger_b.zone_b a live-lookup dimension (never in S2), so the visible
# control is an indexed dimension of an ungoverned dataset.
POLICY = {"alpha": ("role_a", "events_a.region_code", "code_3", "events_a.region_code", "code_1"),
          "beta": ("role_b", "ledger_b.zone_b", "zone_3", "entities_b.entity_kind", "kind_1")}
_BUILT: dict[str, tuple] = {}


def _user(role: str, tenant: str) -> UserContext:
    return UserContext(tenant_id=tenant, user_id=f"user_{role}", roles=[role])


@pytest.fixture
def built(fx, pb_db):
    """(tenant, version, model) for this fixture, published and indexed once per module."""
    if fx.name not in _BUILT:
        from phase_b.index import cards, s2
        tenant = f"t_ret_{fx.name}"
        conn = connect.connect_app(pb_db)
        try:
            report = load(fx.model, ReadOnlyRunner(fx.dsn, budget=500))
            version = publish(conn, tenant, report)
            cards.build_cards(conn, tenant, version, report.model, fake_embed)
            s2.build_value_index(conn, tenant, version, report.model, ReadOnlyRunner(fx.dsn, budget=500))
            conn.commit()
        finally:
            conn.close()
        _BUILT[fx.name] = (tenant, version, report.model)
    return _BUILT[fx.name]


@pytest.fixture
def limits():
    """Set LIMITS fields for one test (the dataclass is frozen); restored afterwards."""
    saved = {}

    def setter(**kw):
        for k, v in kw.items():
            saved.setdefault(k, getattr(LIMITS, k))
            object.__setattr__(LIMITS, k, v)
    yield setter
    for k, v in saved.items():
        object.__setattr__(LIMITS, k, v)


def _run(app_conn, fx, built, question, role=None, **kw):
    tenant, version, model = built
    user = _user(role or ALL_USER[fx.name], tenant)
    with connect.tenant_scope(app_conn, tenant):
        return retrieve(app_conn, tenant, version, model, user, normalize(question),
                        fake_embed, **kw)


def _measure_id(fx) -> str:
    return f"{fx.meta['fact']}.{fx.meta['measure']}"


# ---------- B2 ----------
def test_normalize_keeps_full_text_and_nfkc():
    n = normalize("  Show   ｍeasure_a \n by  segment_1 ")   # full-width m
    assert n.text == "Show measure_a by segment_1"
    assert n.script_ok is True


def test_normalize_code_token_kept_whole_and_as_typed():
    n = normalize("measure_a of XQ-105/B and xq-26/c, plus plain words")
    assert "XQ-105/B" in n.code_tokens
    assert "xq-26/c" in n.code_tokens          # case kept
    assert "plain" not in n.code_tokens and "words" not in n.code_tokens
    assert "XQ" not in n.code_tokens and "105" not in n.code_tokens   # no n-gram chopping


def test_normalize_non_latin_is_script_not_ok():
    assert normalize("这是一个关于段落的问题").script_ok is False
    assert normalize("measure_a 销").script_ok is True      # mainly Latin


# ---------- RRF ----------
def test_rrf_member_high_in_two_lists_beats_first_in_one():
    s = rrf([["a", "b"], ["c", "a"]], 60)
    assert s["a"] > s["c"] > s["b"]
    assert s["a"] == pytest.approx(1 / 61 + 1 / 62)


# ---------- B3 ----------
def test_non_latin_question_is_not_covered(app_conn, fx, built):
    pack = _run(app_conn, fx, built, "这是一个关于段落的问题")
    assert pack.not_covered and pack.reason == "language_not_supported"


def test_operator_characters_never_crash(app_conn, fx, built, limits):
    limits(small_catalog_max_members=2, not_covered_min_cosine=0.0)
    pack = _run(app_conn, fx, built, "a & b | !(c):* <-> 'x' \\ d:*")
    assert pack.not_covered is False or pack.reason == "no_matching_member"


def test_or_fulltext_finds_card_with_two_of_three_words(app_conn, fx, built, limits):
    limits(small_catalog_max_members=2, not_covered_min_cosine=0.0)
    mid = _measure_id(fx)
    name = fx.meta["measure"]
    pack = _run(app_conn, fx, built, f"zzqx {name} {fx.meta['fact']} yyqz")
    assert "fts" in pack.signals["members"][mid]
    assert mid in {m.member_id for m in pack.members}


def test_policy_scoped_user_sees_no_hidden_values_or_members(app_conn, fx, built):
    role, hdim, hidden, vdim, visible = POLICY[fx.name]
    tenant, version, model = built
    pack = _run(app_conn, fx, built, f"{hidden} and {visible}", role=role)
    vals = {(v["dimension_id"], v["value"]) for v in pack.values}
    assert (vdim, visible) in vals
    assert (hdim, hidden) not in vals
    allowed = policy.allowed_members(model, _user(role, tenant))
    assert {m.member_id for m in pack.members} <= allowed


def test_unrelated_question_is_not_covered_by_cosine(app_conn, fx, built, limits):
    limits(small_catalog_max_members=2)
    pack = _run(app_conn, fx, built, "qqxx wwvv eezz")
    assert pack.not_covered and pack.reason == "no_matching_member"
    assert pack.signals["members"], "RRF rank 1 exists, yet the cosine gate refuses"
    assert pack.top_cosine is not None and pack.top_cosine < LIMITS.not_covered_min_cosine


def test_cosine_gate_skipped_while_session_ir_active(app_conn, fx, built, limits):
    limits(small_catalog_max_members=2)
    pack = _run(app_conn, fx, built, "qqxx wwvv eezz", session_ir_active=True)
    assert pack.not_covered is False and pack.members


def test_small_catalog_returns_whole_catalog_without_cosine_gate(app_conn, fx, built):
    tenant, version, model = built
    pack = _run(app_conn, fx, built, "qqxx wwvv eezz")      # unrelated, default limits
    allowed = policy.allowed_members(model, _user(ALL_USER[fx.name], tenant))
    assert len(allowed) <= LIMITS.small_catalog_max_members
    assert pack.whole_catalog is True and pack.not_covered is False
    assert allowed <= {m.member_id for m in pack.members}
    # the default catalog mode sends a small catalog whole only because this search is weak
    assert pack.signals["fallback"] == b3_retrieve.WEAK_SEARCH_WHOLE


def test_one_hop_adds_default_time_dimension(app_conn, fx, built, limits):
    limits(small_catalog_max_members=2, not_covered_min_cosine=0.0)
    tenant, version, model = built
    mid = _measure_id(fx)
    view = next(v for v in b3_retrieve._views(model) if mid in v["measures"])
    pack = _run(app_conn, fx, built, _measure_id(fx).replace(".", " "))
    ids = {m.member_id for m in pack.members}
    assert view["ext"]["default_time_dim"] in ids
    assert view["name"] in pack.views


def test_hop_unit_adds_time_dim_and_keys_only_if_allowed(fx, built):
    tenant, version, model = built
    mid = _measure_id(fx)
    view = next(v for v in b3_retrieve._views(model) if mid in v["measures"])
    tdim = view["ext"]["default_time_dim"]
    allowed_all = policy.allowed_members(model, _user(ALL_USER[fx.name], tenant))
    added, views = b3_retrieve._hop(model, {mid}, allowed_all)
    assert tdim in added and view["name"] in views
    added2, _ = b3_retrieve._hop(model, {mid}, allowed_all - {tdim})
    assert tdim not in added2
    assert set(added2) <= allowed_all - {tdim}


def test_retired_s3_entry_never_in_examples(app_conn, fx, built):
    from phase_b.index import s3
    tenant, version, model = built
    view = next(v for v in b3_retrieve._views(model) if _measure_id(fx) in v["measures"])["name"]
    text = f"total {fx.meta['measure']} per period"
    payload = {"view": view, "members": [_measure_id(fx)], "filters": []}
    for qid in (f"q_live_{fx.name}", f"q_retired_{fx.name}"):
        s3.add_candidate(app_conn, tenant, qid, text, payload, fake_embed)
        s3.approve(app_conn, tenant, qid)
    s3.retire(app_conn, tenant, f"q_retired_{fx.name}")
    pack = _run(app_conn, fx, built, text)
    ids = {e["question_id"] for e in pack.examples}
    assert f"q_live_{fx.name}" in ids
    assert f"q_retired_{fx.name}" not in ids


def test_pack_views_and_member_views_are_only_allowed_views(app_conn, pb_db):
    from phase_b.index import cards, s2
    from tests.conftest import FIXTURES
    from tests.fixtures import helpers as h
    doc = h.clone(h.read_doc(FIXTURES / "beta" / "model.yaml"))
    tenant = "t_ret_views"
    cards.build_cards(app_conn, tenant, 1, doc, fake_embed)
    user = _user("role_b", tenant)                      # view_d is not allowed for role_b
    allowed_views = policy.allowed_views(doc, user)
    assert "view_d" not in allowed_views
    with connect.tenant_scope(app_conn, tenant):
        pack = retrieve(app_conn, tenant, 1, doc, user, normalize("qqxx wwvv eezz"), fake_embed)
    assert pack.whole_catalog and pack.views
    assert set(pack.views) <= allowed_views
    assert {m.view for m in pack.members if m.view} <= allowed_views


def test_small_catalog_rule_counts_members_not_view_ids(app_conn, fx, built, limits):
    tenant, version, model = built
    allowed = policy.allowed_members(model, _user(ALL_USER[fx.name], tenant))
    members_only = {m for m in allowed if not m.startswith("view:")}
    assert len(members_only) < len(allowed)
    limits(small_catalog_max_members=len(members_only))
    pack = _run(app_conn, fx, built, "qqxx wwvv eezz")
    assert pack.whole_catalog is True and pack.not_covered is False
    limits(small_catalog_max_members=len(members_only) - 1)
    assert _run(app_conn, fx, built, "qqxx wwvv eezz").whole_catalog is False


def test_pack_member_view_is_an_allowed_view_even_when_a_denied_view_comes_first(app_conn, pb_db):
    from phase_b.index import cards
    from tests.conftest import FIXTURES
    from tests.fixtures import helpers as h
    doc = h.clone(h.read_doc(FIXTURES / "beta" / "model.yaml"))
    h.views(doc).reverse()                              # view_d (denied for role_b) comes first
    assert h.views(doc)[0]["name"] == "view_d"
    tenant = "t_ret_order"
    cards.build_cards(app_conn, tenant, 1, doc, fake_embed)
    user = _user("role_b", tenant)
    with connect.tenant_scope(app_conn, tenant):
        pack = retrieve(app_conn, tenant, 1, doc, user, normalize("qqxx wwvv eezz"), fake_embed)
    by_id = {m.member_id: m for m in pack.members}
    assert by_id["entities_b.entity_kind"].view in ("view_b", "view_c")
    assert {m.view for m in pack.members if m.view} <= policy.allowed_views(doc, user)

@pytest.mark.parametrize("source", ["fts", "exact", "none"])
def test_large_catalog_low_cosine_uses_all_searches(app_conn, fx, built, monkeypatch, source):
    from copy import deepcopy
    from phase_b.index import cards, s2, s3

    tenant, version, original = built
    model = deepcopy(original)
    dataset = model["datasets"][0]
    measure = dataset["metrics"][0]
    view = model["nonportable_extensions"][0]["data"]["views"][0]
    for i in range(121):
        item = deepcopy(measure)
        item["name"] = f"extra_{i}"
        dataset["metrics"].append(item)
        view["measures"].append(f"{dataset['name']}.extra_{i}")
    target = f"{dataset['name']}.{measure['name']}"
    user = _user(ALL_USER[fx.name], tenant)
    allowed = policy.allowed_members(model, user)
    assert len(allowed - {m for m in allowed if m.startswith("view:")}) > 120

    def vector(conn, tenant, version, qvec, searched, k):
        assert searched == allowed
        return [(target, 0.1)]

    def full_text(conn, tenant, version, text, searched, k):
        assert searched == allowed
        return [(target, 1.0)] if source == "fts" else []

    def exact(conn, tenant, version, text, searched):
        assert searched == allowed
        return [target] if source == "exact" else []

    monkeypatch.setattr(cards, "vector_search", vector)
    monkeypatch.setattr(cards, "fts_search", full_text)
    monkeypatch.setattr(cards, "exact_search", exact)
    monkeypatch.setattr(s2, "scan", lambda *a, **kw: [])
    monkeypatch.setattr(s3, "search", lambda *a, **kw: [])
    pack = retrieve(app_conn, tenant, version, model, user, normalize("extra request"), fake_embed)
    assert not pack.whole_catalog
    if source == "none":
        assert pack.not_covered and pack.reason == "no_matching_member"
    else:
        assert not pack.not_covered
        assert target in {m.member_id for m in pack.members}
