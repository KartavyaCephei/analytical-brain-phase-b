"""Fix (fail-open #8): a row grant that resolves to no values grants nothing (spec L9, "Zero grant roles ->
refused"; fail closed).

A grants role whose only grant is a user_attribute grant with the attribute missing, an empty list or only blank
strings must see nothing: resolve -> DENIED, no allowed view, no visible member (so B1 raises zero_grant_roles).
Next to a good grant, the empty grant adds nothing. No database: the F-alpha / F-beta documents are mutated in
memory (h.clone).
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


@pytest.mark.parametrize("fx", sorted(FX))
@pytest.mark.parametrize("case", sorted(EMPTY_ATTRIBUTES))
def test_only_grant_without_values_gives_denied_and_no_view(fx, case):
    _schema, ds, view, *_ = FX[fx]
    doc, u = _doc(fx, good_grant=False), _user(EMPTY_ATTRIBUTES[case])
    acc = policy.resolve(doc, u, view, ds)
    assert acc.kind == "DENIED", (fx, case, acc.kind)
    assert not [p for p in acc.predicates if p.values], (fx, case)
    assert policy.allowed_views(doc, u) == set(), (fx, case)       # B1: zero_grant_roles
    assert policy.member_views(doc, u) == {}, (fx, case)
    assert policy.allowed_members(doc, u) == set(), (fx, case)
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(doc, u, [view], T, 1)
    assert e.value.code == "policy_denied"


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
def test_only_a_multi_value_range_grant_gives_denied_and_no_view(fx, op, values):
    _schema, ds, view, *_ = FX[fx]
    doc, u = _range_doc(fx, op, values, good_grant=False), _user({})
    assert policy.resolve(doc, u, view, ds).kind == "DENIED"
    assert policy.allowed_views(doc, u) == set()
    assert policy.member_views(doc, u) == {}
    assert policy.allowed_members(doc, u) == set()
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(doc, u, [view], T, 1)
    assert e.value.code == "policy_denied"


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
