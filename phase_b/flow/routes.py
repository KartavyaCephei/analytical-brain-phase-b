"""Utility routes (plan Step 4b, section 6): catalog_overview, acknowledge, explain,
distinct_values. Each builds an AnswerCard in plain code: no LLM call, no SQL compile.
Everything is filtered by the policy of ctx.user (index/policy.py). catalog_overview, acknowledge
and explain run 0 statements. distinct_values runs exactly one, through a DistinctValuesSource.

B7 (b7_validate) runs before the route and applies the same policy and PII rules. The route
re-checks them as defence in depth, with the same rules: a member (or filter member) must be
visible in the view (a plain dataset field in a filter counts when the user's dataset access
allows it, as in B7); `pii: hide` is policy_denied; `pii: mask` is not_covered
(personal_data_no_filter). Owner decision (3): an id that is not in the model (view, dimension
or filter member) is refused quietly (no audit row); a known member the user may not see is
policy_denied with exactly one security_audit event (SEC-8) that holds known ids only. Both show
the same card."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol, Sequence

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter
from phase_b.contracts.plan import TERM_PREFIX, DistinctValuesRequest
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun, RowsMeta, TableSpec, VisualData
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.engine import capabilities
from phase_b.flow import security_audit
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b4_tools import definition as _definition
from phase_b.flow.naming import display_name, member_names
from phase_b.index import policy

ACKNOWLEDGE_TEXT = "You are welcome. Ask another question about your data when you are ready."
# distinct_values refusals, here and in B7 (owner decision 3): unknown and hidden members give
# this same text (no existence oracle); a measure as dimension (shape error) uses it too
DISTINCT_REFUSED_TEXT = "This list of values is not available to you."
# every PII refusal (pii: hide and pii: mask, here and in B7), owner answer 2: one shared text,
# defined only here (b7_validate imports it; routes never imports b7, so no cycle)
PII_TEXT = "Not available: this field holds private data. It cannot be shown, listed or filtered."
EMPTY_TEXT = "No values are available to you."
NO_DEFINITION_TEXT = "No matching definition was found."

_DEFINITION_KINDS = ("measure", "dimension", "time_dimension")
_DIM_KINDS = ("dimension", "time_dimension")

# type of one policy predicate: (grant column key "<dataset>.<column>", allowed values)
Predicates = list[tuple[str, frozenset[str]]] | None


class DistinctValuesSource(Protocol):
    """The one query behind distinct_values. The engine (step 3b) will implement it and the core
    team wires it in step 4c; step 4b uses a test fake. The source must return at most `limit`
    distinct values of `dimension` in `view`, restricted by `filters`, and it must keep only the
    values the user may see: `predicates` is policy.value_predicates (None = no value limit;
    else the grant column keys and values to OR). It counts as one warehouse statement."""

    def fetch(self, *, user: UserContext, view: str, dimension: str, filters: list[Filter],
              predicates: Predicates, limit: int) -> Sequence[object]: ...


@dataclass
class DistinctValuesResult:
    card: AnswerCard
    run: QueryRun | None
    values: list = field(default_factory=list)
    statements: int = 0          # real warehouse statements run (0 or 1)
    llm_calls: int = 0


def _card(route: str, status: str, sub_question_id: str, question_span: str, **kw) -> AnswerCard:
    return AnswerCard(sub_question_id=sub_question_id, question_span=question_span, route=route,
                      status=status, narrative=kw.pop("narrative", None), narrative_notice=None,
                      how_made=None, verdict_target_id=sub_question_id, **kw)


# ---------- catalog_overview ----------
def catalog_overview(ctx: LoadedContext, *, sub_question_id: str = "sq_1",
                     question_span: str = "") -> AnswerCard:
    """The views the user may see and, for each, its allowed measures (one table per view: title
    = view name, columns = measure ids). No dimensions, no blocked members. 0 statements."""
    info = policy.get_model(ctx.manifest)
    mviews = policy.member_views(info, ctx.user)
    views = policy.allowed_views(info, ctx.user)
    tables = []
    for name, view in info.views.items():
        if name not in views:
            continue
        measures = [m for m in view.measures
                    if info.kinds.get(m) == "measure" and name in mviews.get(m, [])]
        title = display_name(info, policy.view_member_id(name))
        labels = VisualData(columns=measures, rows=[], column_labels=member_names(info, measures, mviews))
        tables.append(TableSpec(run_id=f"{sub_question_id}_catalog_{name}", title=title,
                                columns=measures, truncated=False, grand_total=None, data=labels))
    return _card("catalog_overview", "ok", sub_question_id, question_span, tables=tables)


# ---------- acknowledge ----------
def acknowledge(ctx: LoadedContext | None = None, *, sub_question_id: str = "sq_1",
                question_span: str = "") -> AnswerCard:
    """A fixed generic text. 0 statements, 0 LLM calls."""
    return _card("acknowledge", "ok", sub_question_id, question_span, narrative=ACKNOWLEDGE_TEXT)


# ---------- explain ----------
def explain_definitions(ctx: LoadedContext, members: Sequence[str]) -> list[dict]:
    """Safe definitions (name, description, unit, additivity, allowed dimensions) of the allowed
    members, in request order without duplicates. A not-allowed or unknown member is skipped
    in the same way. Never an expression or SQL."""
    info = policy.get_model(ctx.manifest)
    allowed = policy.allowed_members(info, ctx.user)
    out, seen = [], set()
    for m in members:
        if m in seen:
            continue
        seen.add(m)
        if m in allowed and info.kinds.get(m) in _DEFINITION_KINDS:
            out.append(_definition(info, m, ctx.user))
    return out


def _definition_text(d: dict, names: dict[str, str]) -> str:
    parts = [f"{names[d['name']]}: {d['description'] or 'no description'}."]
    if d["unit"]:
        parts.append(f"Unit: {d['unit']}.")
    if d["additivity"]:
        parts.append(f"Additivity: {d['additivity']}.")
    if d["dimensions"]:
        parts.append("Dimensions: " + ", ".join(names[m] for m in d["dimensions"]) + ".")
    if d.get("rules"):
        rules = "; ".join(r.strip().removesuffix(".") for r in d["rules"])
        parts.append(f"Business rules: {rules}" + ("" if rules.endswith(("!", "?")) else "."))
    return " ".join(parts)


def _term_text(info: policy.ModelInfo, user, asked: str) -> str | None:
    """"<Term>: <meaning>" for "term:<word>" when the user may see the term, else None (SRP-33, SRP-34)."""
    word = asked.removeprefix(TERM_PREFIX).strip().casefold()
    for t in info.visible_terms(user):
        if word in (w.casefold() for w in (t.term, *t.other_words)):
            also = f" (also: {', '.join(t.other_words)})" if t.other_words else ""
            return f"{t.term}{also}: {t.meaning}"
    return None


def explain(ctx: LoadedContext, members: Sequence[str], *, sub_question_id: str = "sq_1",
            question_span: str = "") -> AnswerCard:
    """The definitions of the allowed members, as code text. 0 statements, 0 LLM calls.
    Owner decision (1): when any asked member is not allowed (unknown, or known but hidden), the
    whole card is refused, with the card of an unknown member: no partial view, no existence
    oracle. B7 writes the audit row for a hidden member; this route writes none."""
    info = policy.get_model(ctx.manifest)
    allowed = policy.allowed_members(info, ctx.user)
    terms = [_term_text(info, ctx.user, m) for m in dict.fromkeys(members) if m.startswith(TERM_PREFIX)]
    fields = [m for m in members if not m.startswith(TERM_PREFIX)]
    ok = all(terms) and all(m in allowed for m in fields)
    defs = explain_definitions(ctx, fields) if ok else []
    if not ok or not (defs or terms):
        return _card("explain", "not_covered", sub_question_id, question_span,
                     narrative=NO_DEFINITION_TEXT, not_covered_reason="no_matching_member")
    names = member_names(info, [m for d in defs for m in (d["name"], *d["dimensions"])],
                         policy.member_views(info, ctx.user))
    return _card("explain", "ok", sub_question_id, question_span,
                 narrative="\n".join([*terms, *(_definition_text(d, names) for d in defs)]))


# ---------- distinct_values ----------
def _denied(text: str, sub_question_id: str, question_span: str) -> DistinctValuesResult:
    return DistinctValuesResult(
        card=_card("distinct_values", "policy_denied", sub_question_id, question_span,
                   narrative=text), run=None)


def _pii(info: policy.ModelInfo, member: str) -> str | None:
    kind = info.personal.kind(member)
    return None if kind == "allow" else kind


def _hash(value: object) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _audit_denied(conn, ctx: LoadedContext, code: str, sub_question_id: str,
                  members: Sequence[str], views: Sequence[str]) -> None:
    """One policy_denied row. `members` and `views`: the known denied ids, in plain. An id that
    is not in the model is never stored (owner decision 3); the untrusted sub_question_id only
    as its full sha256."""
    payload = {"code": code, "route": "distinct_values",
               "sub_question_id_sha256": _hash(sub_question_id),
               "members": sorted(set(members)), "views": sorted(set(views))}
    with connect.tenant_scope(conn, ctx.tenant_id):
        security_audit.write_event(conn, ctx.tenant_id, ctx.user.user_id, "policy_denied", payload)


def distinct_values(conn, ctx: LoadedContext, req: DistinctValuesRequest,
                    source: DistinctValuesSource, *, sub_question_id: str = "sq_1",
                    question_span: str = "") -> DistinctValuesResult:
    """One query through `source`, limit = LIMITS.distinct_values_limit (the source is asked for
    limit + 1 to detect truncation), the user's value predicates passed in. Refused with no
    source call, in this order (as B7):
    1. a known view, dimension or filter member the user may not see -> policy_denied, one
       security_audit row with the known denied ids only (unknown ids next to them are dropped);
    2. a member is `pii: hide` -> policy_denied (pii_hidden), one audit row; when an id that is
       not in the model is also asked, the card is the one of 1 (a hidden id at that spot stops
       at 1), so the card does not tell unknown from hidden; the audit row stays pii_hidden;
    3. an id that is not in the model -> the same card as 1, no audit row (owner decision 3);
    4. a member is protected personal data (s1/personal.py) -> not_covered (personal_data_no_filter);
    5. the dimension is a measure -> error (distinct_values_not_a_dimension), no audit row.
    With a view that is not in the model, a known member is hidden when no allowed view shows it."""
    info = policy.get_model(ctx.manifest)
    user = ctx.user
    mviews = policy.member_views(info, user)
    views_ok = policy.allowed_views(info, user)
    dim = req.dimension
    asked = [(dim, False), *((f.member, True) for f in req.filters)]
    members = [m for m, _ in asked]

    def known(member: str) -> bool:
        return info.is_field(member) or info.is_metric(member) or member in info.kinds

    def visible_in(view: str, member: str, is_filter: bool) -> bool:
        if is_filter and info.is_field(member) and member not in info.kinds:
            ds = info.dataset_of(member)        # plain dataset field: same rule as B7
            if ds not in info.views[view].datasets:
                return False
            acc = policy.resolve(info, user, view, ds)
            return acc.kind != "DENIED" and member not in acc.blocked
        return view in mviews.get(member, [])

    def visible(member: str, is_filter: bool) -> bool:
        if req.view in info.views:
            return visible_in(req.view, member, is_filter)
        return any(visible_in(v, member, is_filter) for v in views_ok)

    refused = _denied(DISTINCT_REFUSED_TEXT, sub_question_id, question_span)

    def deny(code: str, card: DistinctValuesResult, denied: Sequence[str],
             views: Sequence[str] = ()) -> DistinctValuesResult:
        _audit_denied(conn, ctx, code, sub_question_id, denied, views)
        return card

    view_known = req.view in info.views
    if view_known and req.view not in views_ok:
        return deny("view_not_allowed", refused, [], [req.view])
    hidden = [m for m, is_filter in asked if known(m) and not visible(m, is_filter)]
    if hidden:
        return deny("member_not_allowed", refused, hidden, [req.view] if view_known else [])
    unknown = not view_known or not all(known(m) for m in members)
    pii_hide = [m for m in members if _pii(info, m) == "hide"]
    if pii_hide:          # no existence oracle: with an unknown id, the card of a hidden one
        return deny("pii_hidden",
                    refused if unknown else _denied(PII_TEXT, sub_question_id, question_span),
                    pii_hide, [req.view] if view_known else [])
    if unknown:
        return refused                              # quiet: no audit row, same card as 1
    if any(_pii(info, m) is not None for m in members):
        card = _card("distinct_values", "not_covered", sub_question_id, question_span,
                     narrative=PII_TEXT, not_covered_reason="deferred_feature",
                     not_covered_detail=f"deferred_feature:{capabilities.NO_PERSONAL_FILTER}")
        return DistinctValuesResult(card=card, run=None)
    if info.kinds.get(dim) not in _DIM_KINDS:       # visible, but a measure: a shape error
        card = _card("distinct_values", "error", sub_question_id, question_span,
                     narrative=DISTINCT_REFUSED_TEXT)
        return DistinctValuesResult(card=card, run=None)

    run_id = f"{sub_question_id}_distinct_values"
    predicates = policy.value_predicates(info, user, dim)
    if predicates:        # one entry per distinct (key, values), in order (several views repeat it)
        predicates = list(dict.fromkeys(predicates))
    limit = LIMITS.distinct_values_limit
    if predicates == []:      # fail closed: the policy leaves no visible value; nothing to ask
        card = _card("distinct_values", "empty", sub_question_id, question_span,
                     narrative=EMPTY_TEXT)
        return DistinctValuesResult(card=card, run=None)
    raw = list(source.fetch(user=user, view=req.view, dimension=dim, filters=list(req.filters),
                            predicates=predicates, limit=limit + 1))
    truncated = len(raw) > limit
    values = raw[:limit]
    run = QueryRun(run_id=run_id, sub_question_id=sub_question_id, purpose="distinct_values",
                   ir=None, sql=None, params=None, statements=1,
                   rows_meta=RowsMeta(row_count=len(values), truncated=truncated,
                                      grand_total=None),
                   shape="value_list" if values else "empty",
                   status="ok" if values else "empty")
    table = TableSpec(run_id=run_id, title=display_name(info, dim), columns=[dim], truncated=truncated,
                      grand_total=None)
    card = _card("distinct_values", "ok" if values else "empty", sub_question_id, question_span,
                 tables=[table])
    return DistinctValuesResult(card=card, run=run, values=values, statements=1)
