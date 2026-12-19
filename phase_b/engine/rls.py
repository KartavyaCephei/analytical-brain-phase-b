"""Step 3b row security for the Cube engine (spec SEC-3, §16 amendments 6 and 7).

Who sees which rows is decided ONLY by `phase_b.index.policy.resolve` (the one policy resolver). This module
turns its answer into Cube filters, one list per queried view, for the signed JWT payload (securityContext). The
Node server's queryRewrite appends `views[<view>].filters` and refuses a view that has no entry.

Fail closed: no tenant claim, a tenant claim that differs from the user's, zero roles, an unknown view, or a
DENIED dataset is refused (RlsRefusal). There is never a default tenant and never an unfiltered view.

How each Cube filter renders (Cube 1.7.42, POST /cubejs-api/v1/sql, Postgres; `c` = "<cube alias>".<column>):
    equals [x]           c = $1                       equals [x, y]     c IN ($1, $2)
    notEquals [x]        (c <> $1 OR c IS NULL)       notEquals [x, y]  (c NOT IN ($1, $2) OR c IS NULL)
    gte / lte / gt / lt  c >= $1 / c <= $1 / c > $1 / c < $1
    notSet               c IS NULL                    set               c IS NOT NULL
    {"or": [f, g]}       ((f) OR (g))                 {"and": [f, g]}   ((f) AND (g))
    gte / lte with two values ["10", "9"] -> c >= $1 with params ["10"]: the other values are DROPPED, so a
    gte / lte grant or deny with more than one value is never sent (grant = FALSE, deny = refused).
A rls dimension of type string, number or time renders the same way (no cast: `c >= $1`).
sql_checks.py reads these same filters back to know the exact predicate each scope must carry.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from phase_b.contracts.user import UserContext
from phase_b.index import policy

REFUSAL_CODES = frozenset({"missing_tenant", "zero_roles", "policy_denied", "tenant_mismatch", "between_reversed"})
_ONE_VALUE = frozenset({"gte", "lte"})     # Cube keeps only values[0] of gte/lte/gt/lt and drops the rest


class RlsRefusal(Exception):
    def __init__(self, code: str, **detail):
        if code not in REFUSAL_CODES:
            raise ValueError(f"unknown refusal code: {code}")
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def rls_member_name(dataset: str, column: str) -> str:
    """The hidden Cube dimension that carries a governed column (one per cube and governed column)."""
    return f"rls__{dataset}__{column}"


@dataclass(frozen=True)
class RowPredicate:
    dataset: str
    column: str
    op: str                      # eq | in | neq | not_in | gte | lte | between
    values: tuple[str, ...]      # sorted, except `between`: (low, high) as declared (low <= high, checked)


@dataclass(frozen=True)
class DatasetPolicy:
    dataset: str
    kind: str                    # UNRESTRICTED | ALL_ROWS | GRANTS
    grants: tuple[RowPredicate, ...] = ()   # OR'ed; empty unless GRANTS
    denies: tuple[RowPredicate, ...] = ()   # each AND'ed; NULL rows kept


# ---------------------------------------------------------------- policy -> predicates
def _check_user(user: UserContext, tenant_id: str | None) -> None:
    if not tenant_id or not user.tenant_id:
        raise RlsRefusal("missing_tenant")
    if tenant_id != user.tenant_id:
        raise RlsRefusal("tenant_mismatch")
    if not user.roles:
        raise RlsRefusal("zero_roles")


def _between_ok(info, dataset: str, column: str, low: str, high: str) -> bool:
    """Is (low, high) in order for the column's datatype from the manifest? Integer / Decimal numerically
    ("9" < "10"), Date as dates, String lexically. A value that does not parse for its type, or another
    datatype, is not in order (fail closed). low == high is in order."""
    f = info.field(f"{dataset}.{column}")
    dtype = (f or {}).get("datatype")
    try:
        if dtype in ("Integer", "Decimal"):
            lo, hi = Decimal(low), Decimal(high)
            if not (lo.is_finite() and hi.is_finite()):
                return False
            return lo <= hi
        if dtype == "Date":
            return date.fromisoformat(low) <= date.fromisoformat(high)
    except (InvalidOperation, ValueError):
        return False
    if dtype == "String":
        return low <= high
    return False


def _check_between(info, view: str, dataset: str, column: str, vals: tuple[str, ...]) -> None:
    if len(vals) == 2 and not _between_ok(info, dataset, column, *vals):
        raise RlsRefusal("between_reversed", view=view, dataset=dataset, column=column)


def _grants(info, view, dataset, acc) -> tuple[RowPredicate, ...]:
    out: list[RowPredicate] = []
    for p in acc.predicates:
        column = p.key.split(".", 1)[1]
        if p.op == "between":
            # (low, high) as declared, from policy.resolve; not exactly two values = FALSE (no range)
            if len(p.ordered_values) == 2:
                _check_between(info, view, dataset, column, p.ordered_values)
                out.append(RowPredicate(dataset, column, p.op, p.ordered_values))
        elif p.values and (p.op not in _ONE_VALUE or len(p.values) == 1):
            # empty values (e.g. user attribute missing) = FALSE; gte/lte with several values = FALSE (Cube
            # would silently use only the first one)
            out.append(RowPredicate(dataset, column, p.op, tuple(sorted(p.values))))
    return tuple(dict.fromkeys(out))


def _denies(info, user, view, dataset, acc) -> tuple[RowPredicate, ...]:
    out: list[RowPredicate] = []
    for g in acc.denies:
        # the ONE shared value rule, in declared order; () when it cannot be stated (blank / missing attribute,
        # entitlement_table, gte / lte without exactly one distinct value, between without exactly two values)
        vals = policy.grant_values(g, user)
        if not vals or (g.op == "between" and len(vals) != 2) or (g.op in _ONE_VALUE and len(set(vals)) != 1):
            # a deny rule that cannot be stated is never dropped: fail closed
            raise RlsRefusal("policy_denied", view=view, dataset=dataset, reason="deny_rule_without_values")
        if g.op == "between":
            _check_between(info, view, dataset, g.column, vals)   # a reversed deny would keep every row
        else:
            vals = tuple(sorted(set(vals)))
        out.append(RowPredicate(dataset, g.column, g.op, vals))
    return tuple(dict.fromkeys(out))


def view_policies(model, user: UserContext, view: str, tenant_id: str) -> dict[str, DatasetPolicy]:
    """The row policy of every dataset of `view` for `user`, from policy.resolve. Raises RlsRefusal."""
    _check_user(user, tenant_id)
    info = policy.get_model(model)
    if view not in info.views:
        raise RlsRefusal("policy_denied", view=view, reason="unknown_view")
    out: dict[str, DatasetPolicy] = {}
    for ds in info.views[view].datasets:
        acc = policy.resolve(info, user, view, ds)
        if acc.kind == "DENIED":
            raise RlsRefusal("policy_denied", view=view, dataset=ds)
        grants = _grants(info, view, ds, acc) if acc.kind == "GRANTS" else ()
        if acc.kind == "GRANTS" and not grants:
            raise RlsRefusal("policy_denied", view=view, dataset=ds, reason="no_grant_with_values")
        out[ds] = DatasetPolicy(ds, acc.kind, grants, _denies(info, user, view, ds, acc))
    return out


# ---------------------------------------------------------------- predicates -> Cube filters
def _f(member: str, operator: str, values: tuple[str, ...] | list[str] = ()) -> dict:
    return {"member": member, "operator": operator, **({"values": list(values)} if values else {})}


# ---- NULL rows: grants and deny rules differ (c = the governed column, v = the values) ----
# row_grants (rows GIVEN) never give NULL rows. neq / not_in grants exclude NULL: owner decision, 19 Dec 2026
#   (fail closed): (c <> v OR c IS NULL) AND c IS NOT NULL. The NULL exclusion applies ONLY to row_grants.
# deny_rules (rows KEPT) always keep NULL rows (a NULL never matches the deny condition):
#   eq / in     -> notEquals v:          c <> v (c NOT IN v)  OR c IS NULL
#   neq / not_in-> equals v OR notSet:   c IN v               OR c IS NULL
#   gte v       -> lt v OR notSet:       c < v                OR c IS NULL
#   lte v       -> gt v OR notSet:       c > v                OR c IS NULL
#   between a,b -> lt a OR gt b OR notSet: c < a OR c > b      OR c IS NULL
# Question filters (IR) are NOT handled here: they follow the product NULL rule (L7, 12.1) in
# phase_b/engine/cube/translate.py.
def grant_filter(member: str, p: RowPredicate) -> dict:
    """Rows a grant gives; a grant never gives NULL rows (fail closed, owner decision at the 3b review: the NULL
    rule "not in keeps blanks" is for question filters only). Cube's notEquals adds `OR c IS NULL`, so neq /
    not_in AND a `set` filter: ((c <> $1 OR c IS NULL) AND (c IS NOT NULL)). gte / lte / between and equals
    never match NULL."""
    v = p.values
    if p.op in ("eq", "in"):
        return _f(member, "equals", v)
    if p.op in ("neq", "not_in"):
        return {"and": [_f(member, "notEquals", v), _f(member, "set")]}
    if p.op in ("gte", "lte"):
        return _f(member, p.op, v)
    if p.op == "between":
        return {"and": [_f(member, "gte", v[:1]), _f(member, "lte", v[1:])]}
    raise RlsRefusal("policy_denied", member=member, reason=f"unknown_op:{p.op}")


def deny_filter(member: str, p: RowPredicate) -> dict:
    """Rows a deny rule KEEPS: the complement of the denied rows, NULL rows always kept (a NULL never matches
    the deny condition). eq/in x -> notEquals x (Cube adds OR IS NULL itself); every other op -> an `or` of the
    complement and notSet."""
    v, null = p.values, _f(member, "notSet")
    if p.op in ("eq", "in"):
        return _f(member, "notEquals", v)
    if p.op in ("neq", "not_in"):
        return {"or": [_f(member, "equals", v), null]}
    if p.op == "gte":
        return {"or": [_f(member, "lt", v), null]}
    if p.op == "lte":
        return {"or": [_f(member, "gt", v), null]}
    if p.op == "between":
        return {"or": [_f(member, "lt", v[:1]), _f(member, "gt", v[1:]), null]}
    raise RlsRefusal("policy_denied", member=member, reason=f"unknown_op:{p.op}")


def dataset_filters(view: str, pol: DatasetPolicy) -> list[dict]:
    """The Cube filters (ANDed by Cube) of one dataset on one view: the OR of the grants, then each deny."""
    member = lambda p: f"{view}.{rls_member_name(p.dataset, p.column)}"  # noqa: E731
    out: list[dict] = []
    if pol.grants:
        gs = [grant_filter(member(p), p) for p in pol.grants]
        out.append(gs[0] if len(gs) == 1 else {"or": gs})
    out += [deny_filter(member(p), p) for p in pol.denies]
    return out


def security_context(model, user: UserContext, views: list[str], tenant_id: str, model_version: int) -> dict:
    """The JWT payload: every view in `views` gets its own entry (filters [] = no row limit on that view)."""
    _check_user(user, tenant_id)
    if not views:
        raise RlsRefusal("policy_denied", reason="no_view")
    out: dict[str, dict] = {}
    for view in dict.fromkeys(views):
        pols = view_policies(model, user, view, tenant_id)
        out[view] = {"filters": [f for pol in pols.values() for f in dataset_filters(view, pol)]}
    return {"tenant_id": tenant_id, "model_version": model_version, "user_id": user.user_id, "views": out}
