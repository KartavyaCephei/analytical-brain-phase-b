"""Fix (fail-open #8): a row grant that resolves to no values grants nothing (fail closed), within spec 16
amendment 6 (owner decision on bc48ebe: KEEP amendment 6).

A grants role whose only grant is a user_attribute grant with the attribute missing, an empty list or only blank
strings (or a range grant that cannot be stated) sees nothing from the GOVERNED dataset: resolve -> DENIED for
that dataset, no visible member of it, and rls refuses every view that contains it. Ungoverned datasets stay
controlled only by allowed_views and column blocks (amendment 6): the role keeps its allowed views and the
members of ungoverned datasets; a view with only ungoverned datasets is still served. Next to a good grant, the
empty grant adds nothing. No database: the F-alpha / F-beta documents are mutated in memory (h.clone).
"""
from __future__ import annotations

import pytest

from phase_b.contracts.user import UserContext
from phase_b.engine import rls
from phase_b.engine.rls import RlsRefusal
from phase_b.index import policy
from tests.fixtures import helpers as h

T = "t_test"
ROLE = "role_g"
# fixture -> (schema, governed dataset, view, attribute-grant column, good-grant column, good value)
FX = {
    "alpha": ("wh_a", "events_a", "view_a", "region_code", "site_id", "5"),
    "beta": ("wh_b", "flows_b", "view_b", "channel_b", "entity_key", "9"),
}
EMPTY_ATTRIBUTES = {
    "missing": {},
    "other_attribute_only": {"other": ["code_1"]},
    "empty_list": {"regions": []},
    "blank_string": {"regions": [""]},
    "whitespace_string": {"regions": ["   "]},
}


def _user(attributes: dict) -> UserContext:
    return UserContext(tenant_id=T, user_id="u1", roles=[ROLE], attributes=attributes)


def _doc(fx: str, *, good_grant: bool) -> dict:
    schema, ds, _view, col, good_col, good_val = FX[fx]
    doc = h.clone(h.read_doc(h.FIXTURES_DIR / fx / "model.yaml"))
    t = h.tenant(doc)
    t["roles"].append({"name": ROLE, "access_scope": "grants"})
    t["row_grants"].append({"role": ROLE, "dataset": {"parts": [schema, ds]}, "column": col, "op": "in",
                            "value_source": "user_attribute", "attribute": "regions"})
    if good_grant:
        t["row_grants"].append({"role": ROLE, "dataset": {"parts": [schema, ds]}, "column": good_col,
                                "op": "eq", "value_source": "literal", "values": [good_val]})
    return doc


def _ungoverned_members(info) -> set[str]:
    return {m for v in info.views for m in info.view_members(v) if not info.governed(info.dataset_of(m))}


def _assert_governed_denied_ungoverned_visible(fx: str, doc: dict, u: UserContext) -> None:
    """Amendment 6: DENIED on the governed dataset (no member of it, rls refuses its view); the role keeps
    all its allowed views (allowed_views None) and sees exactly the members of the ungoverned datasets."""
    _schema, ds, view, *_ = FX[fx]
    info = policy.get_model(doc)
    acc = policy.resolve(doc, u, view, ds)
    assert acc.kind == "DENIED", (fx, acc.kind)
    assert not [p for p in acc.predicates if p.values], fx
    assert policy.allowed_views(doc, u) == set(info.views), fx       # eligibility is not taken away
    mv = policy.member_views(doc, u)
    assert not [m for m in mv if info.dataset_of(m) == ds], fx       # nothing of the governed dataset
    assert set(mv) == _ungoverned_members(info) and mv, fx          # exactly the ungoverned members
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(doc, u, [view], T, 1)
    assert e.value.code == "policy_denied"


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("case", sorted(EMPTY_ATTRIBUTES))
def test_only_grant_without_values_denies_the_governed_dataset_only(fx, case):
    doc, u = _doc(fx, good_grant=False), _user(EMPTY_ATTRIBUTES[case])
    _assert_governed_denied_ungoverned_visible(fx, doc, u)


# fixture -> (ungoverned dataset of the governed view, views whose datasets are all ungoverned)
UNGOVERNED = {"alpha": ("sites_a", []), "beta": ("entities_b", ["view_d"])}


@pytest.mark.parametrize("fx", sorted(FX))
def test_ungoverned_view_stays_visible_and_governed_view_is_refused(fx):
    """Amendment 6: a role whose only grant has no values still sees ungoverned datasets through allowed_views."""
    _schema, ds, view, *_ = FX[fx]
    other_ds, open_views = UNGOVERNED[fx]
    doc, u = _doc(fx, good_grant=False), _user({})
    info = policy.get_model(doc)
    assert info.governed(ds) and not info.governed(other_ds)
    assert policy.resolve(doc, u, view, ds).kind == "DENIED"
    assert policy.resolve(doc, u, view, other_ds).kind == "UNRESTRICTED"
    assert sorted(v for v in info.views if not any(info.governed(d) for d in info.views[v].datasets)) == open_views
    assert view in policy.allowed_views(doc, u)
    assert f"view:{view}" in policy.allowed_members(doc, u)
    with pytest.raises(RlsRefusal) as e:                              # the governed view is refused
        rls.security_context(doc, u, [view], T, 1)
    assert e.value.code == "policy_denied"
    for v in open_views:                                              # an all-ungoverned view is served
        assert v in policy.allowed_views(doc, u)
        pols = rls.view_policies(doc, u, v, T)
        assert {p.kind for p in pols.values()} == {"UNRESTRICTED"}
        ctx = rls.security_context(doc, u, [v], T, 1)
        assert ctx["views"][v]["filters"] == []


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("case", sorted(EMPTY_ATTRIBUTES))
def test_grant_without_values_adds_nothing_next_to_a_good_grant(fx, case):
    _schema, ds, view, col, good_col, good_val = FX[fx]
    doc, u = _doc(fx, good_grant=True), _user(EMPTY_ATTRIBUTES[case])
    acc = policy.resolve(doc, u, view, ds)
    assert acc.kind == "GRANTS"
    assert [(p.key, p.op, p.values) for p in acc.predicates if p.values] == [
        (f"{ds}.{good_col}", "eq", frozenset({good_val}))]
    assert view in policy.allowed_views(doc, u)
    pols = rls.view_policies(doc, u, view, T)
    assert [(g.column, g.op, g.values) for g in pols[ds].grants] == [(good_col, "eq", (good_val,))]
    # a value tagged only under the empty grant's column is not visible
    key = f"{ds}.{col}"
    assert not policy.value_visible({key: ["", "code_1"], f"{ds}.{good_col}": []}, doc, u, key)
    assert policy.value_visible({key: [], f"{ds}.{good_col}": [good_val]}, doc, u, key)


@pytest.mark.parametrize("fx", sorted(FX))
def test_blank_values_are_dropped_from_a_live_attribute(fx):
    _schema, ds, view, col, *_ = FX[fx]
    doc, u = _doc(fx, good_grant=False), _user({"regions": ["", " ", "code_2"]})
    acc = policy.resolve(doc, u, view, ds)
    assert acc.kind == "GRANTS"
    assert [(p.key, p.values) for p in acc.predicates] == [(f"{ds}.{col}", frozenset({"code_2"}))]
    pols = rls.view_policies(doc, u, view, T)
    assert [(g.column, g.values) for g in pols[ds].grants] == [(col, ("code_2",))]
    assert view in policy.allowed_views(doc, u)


def _deny_doc(fx: str) -> dict:
    """role_g: one good literal grant, plus a user_attribute deny rule on the attribute column."""
    schema, ds, _view, col, *_ = FX[fx]
    doc = _doc(fx, good_grant=True)
    role = next(r for r in h.tenant(doc)["roles"] if r["name"] == ROLE)
    role["deny_rules"] = [{"role": ROLE, "dataset": {"parts": [schema, ds]}, "column": col, "op": "in",
                           "value_source": "user_attribute", "attribute": "zones"}]
    return doc


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("zones", [[""], ["   "], ["", " "]])
def test_a_deny_rule_with_only_blank_values_refuses(fx, zones):
    _schema, _ds, view, *_ = FX[fx]
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(_deny_doc(fx), _user({"zones": zones}), [view], T, 1)
    assert e.value.code == "policy_denied"


@pytest.mark.parametrize("fx", sorted(FX))
def test_blank_values_are_dropped_from_a_deny_rule(fx):
    _schema, ds, view, col, *_ = FX[fx]
    pols = rls.view_policies(_deny_doc(fx), _user({"zones": ["", " ", "code_3"]}), view, T)
    assert [(d.column, d.op, d.values) for d in pols[ds].denies] == [(col, "in", ("code_3",))]


# ---------------------------------------------------------------- range grants that cannot be stated (fix #8, item 3)
def _range_doc(fx: str, op: str, values: list[str], *, good_grant: bool) -> dict:
    """role_g: one literal range grant on the good-grant column, plus (optionally) a good eq grant on the
    attribute column."""
    schema, ds, _view, col, good_col, _good_val = FX[fx]
    doc = h.clone(h.read_doc(h.FIXTURES_DIR / fx / "model.yaml"))
    t = h.tenant(doc)
    t["roles"].append({"name": ROLE, "access_scope": "grants"})
    t["row_grants"].append({"role": ROLE, "dataset": {"parts": [schema, ds]}, "column": good_col, "op": op,
                            "value_source": "literal", "values": values})
    if good_grant:
        t["row_grants"].append({"role": ROLE, "dataset": {"parts": [schema, ds]}, "column": col, "op": "eq",
                                "value_source": "literal", "values": ["code_1"]})
    return doc


BAD_RANGES = [("gte", ["10", "9"]), ("lte", ["1", "2"]), ("gte", ["3", "4", "5"])]


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("op, values", BAD_RANGES)
def test_only_a_multi_value_range_grant_denies_the_governed_dataset_only(fx, op, values):
    doc, u = _range_doc(fx, op, values, good_grant=False), _user({})
    _assert_governed_denied_ungoverned_visible(fx, doc, u)


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("op, values", BAD_RANGES)
def test_a_multi_value_range_grant_adds_nothing_next_to_a_good_grant(fx, op, values):
    _schema, ds, view, col, *_ = FX[fx]
    doc, u = _range_doc(fx, op, values, good_grant=True), _user({})
    acc = policy.resolve(doc, u, view, ds)
    assert acc.kind == "GRANTS"
    assert [(p.key, p.op, p.values) for p in acc.predicates if p.values] == [
        (f"{ds}.{col}", "eq", frozenset({"code_1"}))]
    pols = rls.view_policies(doc, u, view, T)
    assert [(g.column, g.op, g.values) for g in pols[ds].grants] == [(col, "eq", ("code_1",))]


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("op, values, expected", [
    ("between", ["4", "4"], ("4", "4")), ("between", ["2", "8"], ("2", "8")),
    ("gte", ["5", "5"], ("5",)), ("lte", ["7"], ("7",)),
])
def test_a_range_grant_that_can_be_stated_still_grants(fx, op, values, expected):
    _schema, ds, view, _col, good_col, _ = FX[fx]
    doc, u = _range_doc(fx, op, values, good_grant=False), _user({})
    assert policy.resolve(doc, u, view, ds).kind == "GRANTS"
    assert view in policy.allowed_views(doc, u)
    pols = rls.view_policies(doc, u, view, T)
    assert [(g.column, g.op, g.values) for g in pols[ds].grants] == [(good_col, op, expected)]


# ---------------------------------------------------------------- a role with NO row_grants entry (owner, 19 Dec 2026)
def _no_entry_doc(fx: str, scope: str = "grants") -> dict:
    """role_g has no row_grants entry at all. The governed dataset stays governed through ANOTHER role's grant
    (alpha: role_a's grant on events_a; beta: an added role_other grant on flows_b)."""
    schema, ds, _view, _col, good_col, good_val = FX[fx]
    doc = h.clone(h.read_doc(h.FIXTURES_DIR / fx / "model.yaml"))
    t = h.tenant(doc)
    t["roles"].append({"name": ROLE, "access_scope": scope})
    t["roles"].append({"name": "role_other", "access_scope": "grants"})
    t["row_grants"].append({"role": "role_other", "dataset": {"parts": [schema, ds]}, "column": good_col,
                            "op": "eq", "value_source": "literal", "values": [good_val]})
    return doc


@pytest.mark.parametrize("fx", sorted(FX))
def test_role_without_any_grant_entry_denies_the_governed_dataset_only(fx):
    """Owner: a role with NO grant entry follows amendment 6 too: DENIED on governed datasets (rls refuses),
    ungoverned datasets visible through allowed_views / member_views."""
    doc, u = _no_entry_doc(fx), _user({})
    assert not [g for g in h.tenant(doc)["row_grants"] if g["role"] == ROLE]
    _assert_governed_denied_ungoverned_visible(fx, doc, u)
    other_ds, open_views = UNGOVERNED[fx]
    assert policy.resolve(doc, u, FX[fx][2], other_ds).kind == "UNRESTRICTED"
    for v in open_views:
        assert rls.security_context(doc, u, [v], T, 1)["views"][v]["filters"] == []


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("roles", [[], ["role_not_in_the_model"]])
def test_user_with_zero_roles_is_refused_everywhere(fx, roles):
    """L9: a user with zero (known) roles sees nothing: no view (B1 zero_grant_roles), no member, rls refuses."""
    _schema, _ds, view, *_ = FX[fx]
    doc = _no_entry_doc(fx)
    u = UserContext(tenant_id=T, user_id="u1", roles=roles, attributes={})
    assert policy.allowed_views(doc, u) == set()
    assert policy.member_views(doc, u) == {}
    assert policy.allowed_members(doc, u) == set()
    for v in policy.get_model(doc).views:
        assert policy.resolve(doc, u, v, UNGOVERNED[fx][0]).kind == "DENIED"
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(doc, u, [view], T, 1)
    assert e.value.code == ("zero_roles" if not roles else "policy_denied")


@pytest.mark.parametrize("fx", sorted(FX))
def test_all_rows_role_without_grant_entry_is_unrestricted(fx):
    _schema, ds, view, *_ = FX[fx]
    doc, u = _no_entry_doc(fx, scope="all_rows"), _user({})
    assert policy.resolve(doc, u, view, ds).kind == "ALL_ROWS"
    assert policy.resolve(doc, u, view, UNGOVERNED[fx][0]).kind == "UNRESTRICTED"
    info = policy.get_model(doc)
    assert policy.allowed_views(doc, u) == set(info.views)
    assert {m for m in policy.member_views(doc, u) if info.dataset_of(m) == ds}
    rls.security_context(doc, u, [view], T, 1)                       # not refused
