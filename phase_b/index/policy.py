"""Policy helpers shared by S2, S3 and B3: which views, members and values a user may see.

`model` is a published S1 manifest / model document (dict) or a `ModelInfo`. Member ids are
"<dataset>.<name>"; a view has the id "view:<name>". The policy filter always runs before any
scoring (spec 5.2 step 1).
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from phase_b.contracts.s1_ext import DimensionExt
from phase_b.contracts.user import UserContext
from phase_b.s1 import loader, measure_shapes, personal, value_meaning
from phase_b.s1.lineage import Lineage

NON_EQUALITY_OPS = frozenset({"neq", "not_in", "gte", "lte", "between"})


def view_member_id(view_name: str) -> str:
    return f"view:{view_name}"


class ModelInfo:
    """Read-only view of a model document: members, dimensions, views, grants."""

    def __init__(self, doc: dict):
        doc = {k: v for k, v in doc.items() if not k.startswith("_")}   # e.g. _load_report
        self.doc = doc
        m = loader._Model(doc)
        for mid, ext in m.metric_ext.items():       # MEA-3: whoever reads this model must never add its group values
            if ext.additivity == "additive" and not measure_shapes.summable(m.metrics[mid]["expression"]["sql"]):
                m.metric_ext[mid] = ext.model_copy(update={"additivity": "non_additive"})
        self._m = m
        self.tenant = m.tenant
        self.views = {v.name: v for v in m.views}
        self.rules = m.rules                     # calculated rules (item 19)
        self.glossary = m.glossary               # item 3
        self.levels = m.levels                   # item 7
        self.roles = {r.name: r for r in m.tenant.roles}
        lineage = Lineage(m)
        self.blocks = {r.name: lineage.expand(r.column_blocks) for r in m.tenant.roles}
        self.datasets = list(m.ds)
        self.dataset_of_ident = {tuple(e.ident.parts): name for name, e in m.ds_ext.items()}
        self.kinds: dict[str, str] = {}
        self.dim_ext: dict[str, DimensionExt] = {}
        for mid in m.metrics:
            self.kinds[mid] = "measure"
        for mid, fe in m.field_ext.items():
            is_time = fe["time"] is not None or \
                bool((m.fields[mid].get("dimension") or {}).get("is_time"))
            if is_time:
                self.kinds[mid] = "time_dimension"
            elif fe["dimension"] is not None:
                self.kinds[mid] = "dimension"
            if fe["dimension"] is not None:
                self.dim_ext[mid] = fe["dimension"]
        self.member_views: dict[str, list[str]] = {}
        for v in m.views:
            for mid in (*v.measures, *v.dimensions, *v.time_dimensions):
                self.member_views.setdefault(mid, []).append(v.name)
        # grants per dataset (names): row grants and deny rules
        self.grants_by_ds: dict[str, list] = {}
        self.deny_by_ds: dict[str, list] = {}
        for g in m.tenant.row_grants:
            self.grants_by_ds.setdefault(self.dataset_of_ident[tuple(g.dataset.parts)], []).append(g)
        for r in m.tenant.roles:
            for g in r.deny_rules:
                self.deny_by_ds.setdefault(self.dataset_of_ident[tuple(g.dataset.parts)], []).append(g)

    @property
    def personal(self) -> personal.Personal:
        """Which columns are protected and which numbers count people (item 18)."""
        return personal.of(self._m)

    # --- members ---
    def field(self, member_id: str) -> dict | None:
        return self._m.fields.get(member_id) or self._m.metrics.get(member_id)

    # --- read-only accessors (B7); return the loader's mappings, do not mutate them ---
    def is_field(self, member_id: str) -> bool:
        """A dataset column (any field, dimension or not)."""
        return member_id in self._m.fields

    def is_metric(self, member_id: str) -> bool:
        return member_id in self._m.metrics

    def field_datatype(self, member_id: str) -> str | None:
        return self._m.fields[member_id].get("datatype")

    def metric_ext(self, member_id: str):
        """MetricExt of a measure, or None."""
        return self._m.metric_ext.get(member_id)

    def field_extension(self, member_id: str, kind: str):
        """The field's `kind` ext ("field" | "dimension" | "time"), or None."""
        fe = self._m.field_ext.get(member_id)
        return fe.get(kind) if fe is not None else None

    def view_members(self, view: str) -> list[str]:
        v = self.views[view]
        return [*v.measures, *v.dimensions, *v.time_dimensions]

    def dataset_of(self, member_id: str) -> str:
        return member_id.split(".", 1)[0]

    # --- glossary and levels ---
    def glossary_names(self, member_id: str) -> list[str]:
        """The term and the other words of every glossary term that links this member (SRP-30)."""
        return list(dict.fromkeys(w for t in self.glossary if member_id in t.linked
                                  for w in (t.term, *t.other_words)))

    def visible_terms(self, user: UserContext) -> list:
        """A term without links, or with at least one linked member that the user may see. Without the words that
        name a value of a linked column which this user may not see; without its term, the whole entry is left out."""
        seen = member_views(self, user)
        out = []
        for t in self.glossary:
            if t.linked and not any(m in seen for m in t.linked):
                continue
            if not _may_name(self, user, seen, t.linked, t.term):
                continue
            others = [w for w in t.other_words if _may_name(self, user, seen, t.linked, w)]
            out.append(t if len(others) == len(t.other_words) else t.model_copy(update={"other_words": others}))
        return out

    def visible_levels(self, user: UserContext) -> list[tuple[str, list[str]]]:
        """(name, the members the user may see, top first) of every level list with at least two of them."""
        seen = member_views(self, user)
        lists = ((x.name, [m for m in x.members if m in seen]) for x in self.levels)
        return [(name, members) for name, members in lists if len(members) > 1]

    # --- helpers for S2 ---
    def table(self, ds: str) -> str:
        return self._m.table(ds)

    def expr(self, member_id: str) -> str:
        ds, name = member_id.split(".", 1)
        return self._m.expr(ds, name)

    def governed(self, ds: str) -> bool:
        return ds in self.grants_by_ds or ds in self.deny_by_ds


_CACHE: list[tuple[dict, ModelInfo]] = []


def get_model(model) -> ModelInfo:
    if isinstance(model, ModelInfo):
        return model
    for doc, info in _CACHE:
        if doc == model:
            return info
    # Keep a snapshot so an in-place change cannot reuse stale policy.
    snapshot = deepcopy(model)
    info = ModelInfo(snapshot)
    _CACHE.append((snapshot, info))
    del _CACHE[:-8]
    return info


# ---------- users: ONE pure resolver (spec 16, amendment 6, "Role scope") ----------
# No database access. S2, S3, B3 and (Step 3b) rls.py all take policy decisions from here.
AccessKind = Literal["UNRESTRICTED", "ALL_ROWS", "GRANTS", "DENIED"]


@dataclass(frozen=True)
class Predicate:
    key: str                     # "<dataset>.<column>"
    op: str
    values: frozenset[str]
    ordered_values: tuple[str, ...] = ()   # the same values in declared order (between: (low, high))


@dataclass(frozen=True)
class Access:
    kind: AccessKind             # UNRESTRICTED: dataset not governed; ALL_ROWS; GRANTS; DENIED
    predicates: tuple[Predicate, ...] = ()    # GRANTS: OR of these
    denies: tuple = ()           # deny rules of ALL the user's roles on the dataset (ANDed)
    blocked: frozenset[str] = frozenset()     # column blocks of ALL the user's roles (ANDed)


def _user_roles(info: ModelInfo, user: UserContext) -> list:
    return [info.roles[n] for n in dict.fromkeys(user.roles) if n in info.roles]


def _eligible(info: ModelInfo, user: UserContext, view: str) -> list:
    """Roles that count for `view`: allowed_views None, or containing it ([] = zero views).

    Eligibility depends ONLY on allowed_views (amendment 6; owner, 19 Dec 2026): a grants role with no row grant
    entry, or with grants that have no values, keeps its views; resolve denies it per governed dataset.
    A user with zero known roles has no eligible role, so no view (L9, B1 zero_grant_roles)."""
    return [r for r in _user_roles(info, user) if r.allowed_views is None or view in r.allowed_views]


def grant_values(g, user: UserContext) -> tuple[str, ...]:
    """The values of a row grant or deny rule for `user`, in declared order; () when it cannot be stated.

    The ONE value rule for policy.py and rls.py (they must never disagree). () = no values (fail closed):
    - a blank user-attribute value is no value; entitlement_table is deferred and gives nothing;
    - gte / lte need exactly one distinct value (Cube keeps only values[0] and drops the rest);
    - between needs exactly two values (low, high); [a, a] is valid.
    A grant with () grants nothing; rls refuses a deny rule with ()."""
    if g.value_source == "literal":
        vals = tuple(str(v) for v in g.values)
    elif g.value_source == "user_attribute":
        vals = tuple(v for v in (str(v) for v in user.attributes.get(g.attribute or "", [])) if v.strip())
    else:
        return ()
    if g.op in ("gte", "lte") and len(set(vals)) != 1:
        return ()
    if g.op == "between" and len(vals) != 2:
        return ()
    return vals


ordered_values = grant_values        # step 3c name: the same ONE value rule, in declared order


def _values(g, user: UserContext) -> frozenset[str]:
    return frozenset(grant_values(g, user))


def resolve(model, user: UserContext, view: str, dataset: str) -> Access:
    """Row access of `user` on `dataset` through `view`.

    1. eligible roles: allowed_views is None or contains the view;
    2. per eligible role on a governed dataset: all_rows = all rows; grants = OR of that role's
       grants on the dataset, none = FALSE; a grant without values = FALSE, so a governed dataset
       where no predicate has values (or no grant at all) is DENIED; the role stays eligible for
       ungoverned datasets;
    3. OR across eligible roles; none gives access = DENIED (also when no role is eligible);
    4. deny rules and column blocks of ALL the user's roles are ANDed (never weakened);
    5. an ungoverned dataset is UNRESTRICTED for an eligible user."""
    info = get_model(model)
    roles = _user_roles(info, user)
    names = {r.name for r in roles}
    blocked = frozenset(b for r in roles for b in info.blocks[r.name])
    denies = tuple(g for g in info.deny_by_ds.get(dataset, []) if g.role in names)
    eligible = _eligible(info, user, view)
    if not eligible or view not in info.views:
        return Access("DENIED", (), denies, blocked)
    if not info.governed(dataset):
        return Access("UNRESTRICTED", (), denies, blocked)
    if any(r.access_scope == "all_rows" for r in eligible):
        return Access("ALL_ROWS", (), denies, blocked)
    elig = {r.name for r in eligible}
    preds = tuple(Predicate(f"{dataset}.{g.column}", g.op, _values(g, user), ordered_values(g, user))
                  for g in info.grants_by_ds.get(dataset, []) if g.role in elig)
    # a predicate without values gives no rows: GRANTS only when one predicate has values (fail closed)
    return Access("GRANTS" if any(p.values for p in preds) else "DENIED", preds, denies, blocked)


def allowed_views(model, user: UserContext) -> set[str]:
    info = get_model(model)
    return {v for v in info.views if _eligible(info, user, v)}


def member_views(model, user: UserContext) -> dict[str, list[str]]:
    """{member id: allowed views (model order) in which the user may see it}. A member is
    visible when an allowed view that contains it gives access to its dataset and no role blocks
    it."""
    info = get_model(model)
    out: dict[str, list[str]] = {}
    for v in info.views:
        if not _eligible(info, user, v):
            continue
        for m in info.view_members(v):
            acc = resolve(info, user, v, info.dataset_of(m))
            if acc.kind != "DENIED" and m not in acc.blocked:
                out.setdefault(m, []).append(v)
    return out


def allowed_members(model, user: UserContext) -> set[str]:
    """Visible member ids plus the ids of the allowed views ("view:<name>")."""
    info = get_model(model)
    return set(member_views(info, user)) | {view_member_id(v) for v in allowed_views(info, user)}


def _may_name(info: ModelInfo, user: UserContext, seen: dict, linked: list[str], word: str) -> bool:
    """VAL-23: `word` is no value with a meaning of a linked column, or the user may see it in one of them. With a
    right on another column nothing can be checked here (no value index): a stored code is left out, as in
    `s2.word_of`; the business word stays."""
    named = False
    form = value_meaning.match_form(word)
    for member in linked:
        meanings = value_meaning.of(info, member)
        business = value_meaning.to_word(meanings, word)
        is_word = value_meaning.match_form(business) == form
        if business not in meanings:
            continue
        named = True
        if member not in seen:
            continue
        preds = value_predicates(info, user, member)
        if preds is None:
            return True
        granted = {value_meaning.match_form(str(v)) for key, vals in preds if key == member for v in vals}
        asked = {value_meaning.match_form(v) for v in (word, *meanings[business])} if is_word else {form}
        if granted & asked or (is_word and any(key != member for key, _ in preds)):
            return True
    return not named


def value_predicates(model, user: UserContext, dimension_id: str,
                     ) -> list[tuple[str, frozenset[str]]] | None:
    """How a dimension's values are limited for the user: None = no limit; else the list of
    (grant column key, allowed values) to OR against a value's policy tags ([] = no value).
    A view whose dataset has deny rules gives nothing (fail closed: those dimensions are live)."""
    info = get_model(model)
    ds = info.dataset_of(dimension_id)
    preds: list[tuple[str, frozenset[str]]] = []
    for v in member_views(info, user).get(dimension_id, []):
        acc = resolve(info, user, v, ds)
        if acc.denies:
            continue
        if acc.kind in ("UNRESTRICTED", "ALL_ROWS"):
            return None
        preds += [(p.key, p.values) for p in acc.predicates if p.op in ("eq", "in")]
    return preds


def value_visible(policy_tags: dict | None, model, user: UserContext, dimension_id: str) -> bool:
    """Is a value of `dimension_id` (with these policy tags) visible to the user?"""
    preds = value_predicates(model, user, dimension_id)
    if preds is None:
        return True
    tags = policy_tags or {}
    return any(vals & {str(t) for t in tags.get(key, [])} for key, vals in preds)
