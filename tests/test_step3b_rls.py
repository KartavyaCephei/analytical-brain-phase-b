"""Step 3b: rls.py, the user's row policy as Cube filters (spec SEC-3, §16 amendments 6 and 7).

No database and no Cube here: the F-α / F-β model documents are mutated in memory (h.clone).
"""
from __future__ import annotations

import pytest

from phase_b.contracts.user import UserContext
from phase_b.engine import rls
from phase_b.engine.rls import DatasetPolicy, RlsRefusal, RowPredicate
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h

T = "t_test"


def _doc(fx: str) -> dict:
    return h.clone(h.read_doc(FIXTURES / fx / "model.yaml"))


def _user(*roles: str, tenant: str = T, attributes=None) -> UserContext:
    return UserContext(tenant_id=tenant, user_id="u1", roles=list(roles), attributes=attributes or {})


def _grant(schema: str, ds: str, column: str, op: str, values=(), role: str = "role_g",
           attribute: str | None = None) -> dict:
    g = {"role": role, "dataset": {"parts": [schema, ds]}, "column": column, "op": op}
    if attribute:
        g.update(value_source="user_attribute", attribute=attribute)
    else:
        g.update(value_source="literal", values=list(values))
    return g


def _role(doc: dict, name: str, scope: str = "grants", **kw) -> dict:
    r = {"name": name, "access_scope": scope, **kw}
    h.tenant(doc)["roles"].append(r)
    return r


def _filters(doc, user, view, tenant=T) -> list:
    ctx = rls.security_context(doc, user, [view], tenant, 1)
    return ctx["views"][view]["filters"]


A_REGION = "view_a.rls__events_a__region_code"
A_SITE = "view_a.rls__events_a__site_id"


# ---------------------------------------------------------------- names and shapes
def test_rls_member_name():
    assert rls.rls_member_name("events_a", "region_code") == "rls__events_a__region_code"


def test_view_policies_cover_every_dataset_of_the_view():
    doc = _doc("alpha")
    pols = rls.view_policies(doc, _user("role_a"), "view_a", T)
    assert set(pols) == {"events_a", "segments_a", "sites_a", "event_items_a"}
    assert pols["events_a"] == DatasetPolicy(
        "events_a", "GRANTS", (RowPredicate("events_a", "region_code", "in", ("code_1", "code_2")),), ())
    assert pols["segments_a"].kind == "UNRESTRICTED" and not pols["segments_a"].grants


def test_payload_carries_tenant_version_user_and_every_view():
    doc = _doc("alpha")
    ctx = rls.security_context(doc, _user("role_a"), ["view_a"], T, 7)
    assert ctx["tenant_id"] == T and ctx["model_version"] == 7 and ctx["user_id"] == "u1"
    assert set(ctx["views"]) == {"view_a"}


# ---------------------------------------------------------------- grants OR, denies AND
def test_grants_or_in_one_filter_and_deny_anded():
    doc = _doc("alpha")
    t = h.tenant(doc)
    t["row_grants"].append(_grant("wh_a", "events_a", "site_id", "gte", ["5"], role="role_a"))
    t["roles"][0]["deny_rules"] = [_grant("wh_a", "events_a", "region_code", "eq", ["code_9"], role="role_a")]
    assert _filters(doc, _user("role_a"), "view_a") == [
        {"or": [{"member": A_REGION, "operator": "equals", "values": ["code_1", "code_2"]},
                {"member": A_SITE, "operator": "gte", "values": ["5"]}]},
        {"member": A_REGION, "operator": "notEquals", "values": ["code_9"]},
    ]


def test_one_grant_is_a_single_filter_and_values_are_sorted():
    doc = _doc("alpha")
    h.tenant(doc)["row_grants"][0]["values"] = ["code_2", "code_1"]
    assert _filters(doc, _user("role_a"), "view_a") == [
        {"member": A_REGION, "operator": "equals", "values": ["code_1", "code_2"]}]


def test_grants_combine_with_or_across_roles():
    doc = _doc("alpha")
    _role(doc, "role_g")
    h.tenant(doc)["row_grants"].append(_grant("wh_a", "events_a", "region_code", "eq", ["code_3"]))
    assert _filters(doc, _user("role_a", "role_g"), "view_a") == [
        {"or": [{"member": A_REGION, "operator": "equals", "values": ["code_1", "code_2"]},
                {"member": A_REGION, "operator": "equals", "values": ["code_3"]}]}]


def test_all_rows_without_denies_has_an_empty_filter_list_but_the_view_key():
    ctx = rls.security_context(_doc("alpha"), _user("role_all"), ["view_a"], T, 1)
    assert ctx["views"] == {"view_a": {"filters": []}}


# ---------------------------------------------------------------- non-equality grants
@pytest.mark.parametrize("op, values, expected", [
    ("neq", ["code_1"], {"and": [{"member": A_REGION, "operator": "notEquals", "values": ["code_1"]},
                                 {"member": A_REGION, "operator": "set"}]}),
    ("not_in", ["code_2", "code_1"], {"and": [{"member": A_REGION, "operator": "notEquals",
                                               "values": ["code_1", "code_2"]},
                                              {"member": A_REGION, "operator": "set"}]}),
])
def test_neq_and_not_in_grants_never_give_null_rows(op, values, expected):
    """Owner decision (3b review): an ACCESS grant is fail closed; the NULL rule keeps blanks only for question
    filters. Cube's notEquals adds `OR c IS NULL`, so the grant ANDs `set` (c IS NOT NULL)."""
    doc = _doc("alpha")
    _role(doc, "role_g")
    h.tenant(doc)["row_grants"].append(_grant("wh_a", "events_a", "region_code", op, values))
    assert _filters(doc, _user("role_g"), "view_a") == [expected]


@pytest.mark.parametrize("op, values, expected", [
    ("gte", ["5"], {"member": A_SITE, "operator": "gte", "values": ["5"]}),
    ("lte", ["9"], {"member": A_SITE, "operator": "lte", "values": ["9"]}),
    # "5" > "10" as strings: the order of the grant is kept, never sorted
    ("between", ["5", "10"], {"and": [{"member": A_SITE, "operator": "gte", "values": ["5"]},
                                      {"member": A_SITE, "operator": "lte", "values": ["10"]}]}),
])
def test_range_grants(op, values, expected):
    doc = _doc("alpha")
    _role(doc, "role_g")
    h.tenant(doc)["row_grants"].append(_grant("wh_a", "events_a", "site_id", op, values))
    assert _filters(doc, _user("role_g"), "view_a") == [expected]


def test_between_order_comes_only_from_the_users_eligible_role():
    """policy.Predicate holds a set; the (low, high) order is taken from the eligible role's grant only.
    role_x (not the user's) has the same values reversed: it must not add a second range."""
    doc = _doc("alpha")
    _role(doc, "role_g")
    _role(doc, "role_x")
    t = h.tenant(doc)
    t["row_grants"].append(_grant("wh_a", "events_a", "site_id", "between", ["5", "10"]))
    t["row_grants"].append(_grant("wh_a", "events_a", "site_id", "between", ["10", "5"], role="role_x"))
    assert _filters(doc, _user("role_g"), "view_a") == [
        {"and": [{"member": A_SITE, "operator": "gte", "values": ["5"]},
                 {"member": A_SITE, "operator": "lte", "values": ["10"]}]}]


# ---------------------------------------------------------------- deny rules keep NULL rows
B_ZONE = "view_c.rls__ledger_b__zone_b"


@pytest.mark.parametrize("op, values, expected", [
    ("eq", ["zone_3"], {"member": B_ZONE, "operator": "notEquals", "values": ["zone_3"]}),
    ("in", ["zone_3", "zone_1"], {"member": B_ZONE, "operator": "notEquals", "values": ["zone_1", "zone_3"]}),
    ("neq", ["zone_3"], {"or": [{"member": B_ZONE, "operator": "equals", "values": ["zone_3"]},
                                {"member": B_ZONE, "operator": "notSet"}]}),
    ("not_in", ["zone_3", "zone_1"], {"or": [{"member": B_ZONE, "operator": "equals",
                                              "values": ["zone_1", "zone_3"]},
                                             {"member": B_ZONE, "operator": "notSet"}]}),
    ("gte", ["zone_5"], {"or": [{"member": B_ZONE, "operator": "lt", "values": ["zone_5"]},
                                {"member": B_ZONE, "operator": "notSet"}]}),
    ("lte", ["zone_2"], {"or": [{"member": B_ZONE, "operator": "gt", "values": ["zone_2"]},
                                {"member": B_ZONE, "operator": "notSet"}]}),
    # (low, high) in order: a reversed between is refused since step 3c (between_reversed)
    ("between", ["zone_2", "zone_5"], {"or": [{"member": B_ZONE, "operator": "lt", "values": ["zone_2"]},
                                              {"member": B_ZONE, "operator": "gt", "values": ["zone_5"]},
                                              {"member": B_ZONE, "operator": "notSet"}]}),
])
def test_deny_keeps_null_rows(op, values, expected):
    doc = _doc("beta")
    deny = h.tenant(doc)["roles"][0]["deny_rules"][0]          # role_b, ledger_b.zone_b
    deny.update(op=op, values=values)
    assert _filters(doc, _user("role_b"), "view_c") == [expected]


def test_deny_without_values_is_refused():
    doc = _doc("beta")
    deny = h.tenant(doc)["roles"][0]["deny_rules"][0]
    deny.update(value_source="user_attribute", attribute="zones")
    deny.pop("values")
    with pytest.raises(RlsRefusal) as e:
        _filters(doc, _user("role_b"), "view_c")
    assert e.value.code == "policy_denied"


def test_denies_of_all_roles_are_anded():
    doc = _doc("beta")
    t = h.tenant(doc)
    t["roles"][1]["deny_rules"] = [_grant("wh_b", "ledger_b", "zone_b", "eq", ["zone_1"], role="role_b2")]
    assert _filters(doc, _user("role_b", "role_b2"), "view_c") == [
        {"member": B_ZONE, "operator": "notEquals", "values": ["zone_3"]},
        {"member": B_ZONE, "operator": "notEquals", "values": ["zone_1"]},
    ]


# ---------------------------------------------------------------- every view gets its own policy
def test_a_second_view_gets_its_own_entry_with_its_own_member_prefix():
    doc = _doc("beta")
    role_b = h.tenant(doc)["roles"][0]
    role_b["deny_rules"].append(_grant("wh_b", "entities_b", "entity_kind", "eq", ["kind_x"], role="role_b"))
    ctx = rls.security_context(doc, _user("role_b"), ["view_b", "view_c"], T, 1)
    assert set(ctx["views"]) == {"view_b", "view_c"}
    assert ctx["views"]["view_b"]["filters"] == [
        {"member": "view_b.rls__entities_b__entity_kind", "operator": "notEquals", "values": ["kind_x"]}]
    assert ctx["views"]["view_c"]["filters"] == [
        {"member": "view_c.rls__ledger_b__zone_b", "operator": "notEquals", "values": ["zone_3"]},
        {"member": "view_c.rls__entities_b__entity_kind", "operator": "notEquals", "values": ["kind_x"]}]


def test_a_view_the_user_may_not_use_is_refused_even_next_to_an_allowed_view():
    doc = _doc("beta")                                          # role_b: allowed_views view_b, view_c
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(doc, _user("role_b"), ["view_b", "view_d"], T, 1)
    assert e.value.code == "policy_denied"


@pytest.mark.parametrize("views", [[], ["no_such_view"]])
def test_no_view_or_an_unknown_view_is_refused(views):
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(_doc("alpha"), _user("role_a"), views, T, 1)
    assert e.value.code == "policy_denied"


# ---------------------------------------------------------------- fail closed: user and tenant
def test_zero_roles_refused():
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(_doc("alpha"), _user(), ["view_a"], T, 1)
    assert e.value.code == "zero_roles"
    with pytest.raises(RlsRefusal) as e:
        rls.view_policies(_doc("alpha"), _user(), "view_a", T)
    assert e.value.code == "zero_roles"


@pytest.mark.parametrize("claim, user_tenant", [(None, T), ("", T), ("", ""), (T, "")])
def test_missing_tenant_refused(claim, user_tenant):
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(_doc("alpha"), _user("role_a", tenant=user_tenant), ["view_a"], claim, 1)
    assert e.value.code == "missing_tenant"
    with pytest.raises(RlsRefusal) as e:
        rls.view_policies(_doc("alpha"), _user("role_a", tenant=user_tenant), "view_a", claim)
    assert e.value.code == "missing_tenant"


def test_tenant_mismatch_refused():
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(_doc("alpha"), _user("role_a", tenant="t_other"), ["view_a"], T, 1)
    assert e.value.code == "tenant_mismatch"


# ---------------------------------------------------------------- fail closed: policy
def test_a_denied_dataset_of_the_view_is_refused():
    """role_g has a grant on segments_a only; events_a is governed (role_a's grant): DENIED there."""
    doc = _doc("alpha")
    _role(doc, "role_g")
    h.tenant(doc)["row_grants"].append(_grant("wh_a", "segments_a", "tier", "eq", ["t1"]))
    with pytest.raises(RlsRefusal) as e:
        rls.view_policies(doc, _user("role_g"), "view_a", T)
    assert e.value.code == "policy_denied" and e.value.detail.get("dataset") == "events_a"


def test_unknown_roles_only_are_refused():
    with pytest.raises(RlsRefusal) as e:
        rls.security_context(_doc("alpha"), _user("no_such_role"), ["view_a"], T, 1)
    assert e.value.code == "policy_denied"


@pytest.mark.parametrize("attributes", [{}, {"regions": []}, {"other": ["code_1"]}])
def test_an_empty_user_attribute_grant_gives_no_access(attributes):
    doc = _doc("alpha")
    _role(doc, "role_g")
    h.tenant(doc)["row_grants"].append(_grant("wh_a", "events_a", "region_code", "in", attribute="regions"))
    with pytest.raises(RlsRefusal) as e:
        _filters(doc, _user("role_g", attributes=attributes), "view_a")
    assert e.value.code == "policy_denied"


def test_an_empty_user_attribute_grant_is_dropped_next_to_a_live_grant():
    doc = _doc("alpha")
    _role(doc, "role_g")
    t = h.tenant(doc)
    t["row_grants"].append(_grant("wh_a", "events_a", "region_code", "in", attribute="regions"))
    t["row_grants"].append(_grant("wh_a", "events_a", "site_id", "gte", ["5"]))
    assert _filters(doc, _user("role_g"), "view_a") == [{"member": A_SITE, "operator": "gte", "values": ["5"]}]
    u = _user("role_g", attributes={"regions": ["code_2"]})
    assert _filters(doc, u, "view_a") == [
        {"or": [{"member": A_REGION, "operator": "equals", "values": ["code_2"]},
                {"member": A_SITE, "operator": "gte", "values": ["5"]}]}]


# ---------------------------------------------------------------- gte / lte with several values (Cube keeps only the first)
@pytest.mark.parametrize("op", ["gte", "lte"])
def test_a_multi_value_range_grant_gives_no_access(op):
    doc = _doc("alpha")
    _role(doc, "role_g")
    h.tenant(doc)["row_grants"].append(_grant("wh_a", "events_a", "site_id", op, ["10", "9"]))
    with pytest.raises(RlsRefusal) as e:
        _filters(doc, _user("role_g"), "view_a")
    assert e.value.code == "policy_denied"


@pytest.mark.parametrize("op", ["gte", "lte"])
def test_a_multi_value_range_deny_is_refused(op):
    doc = _doc("beta")
    h.tenant(doc)["roles"][0]["deny_rules"][0].update(op=op, values=["zone_5", "zone_2"])
    with pytest.raises(RlsRefusal) as e:
        _filters(doc, _user("role_b"), "view_c")
    assert e.value.code == "policy_denied"
