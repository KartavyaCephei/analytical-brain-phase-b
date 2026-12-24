"""B7 validate: ordered checks on one planned card (spec 3.1 B7, 1.4, 4.4, 7A, 8.2; plan Step 4b
section 5). The first failure wins; one card never blocks a sibling.

1. policy (index/policy.py, per side, SEC-14) -> policy_denied + one security_audit row (SEC-8).
   Every path (owner decisions 7, 1, 3; fix-branch answer 1 "quiet everywhere for unknown
   ids"): data plan sides (filters, compare filters, combine), clarify option patches (on
   clarify_base), resumed cards, explain_members, distinct_values. An id that is not in the
   model is a quiet not_covered no_matching_member (no audit row, returned after step 2); a
   known view or member the user may not see is policy_denied + audit (known ids only). Both
   give the same text and the same refused sides (denied_sides).
   Note for 4f: map both results to the same user card; policy_denied shows only in audit/logs.
2. PII `hide` in dimensions, filters, distinct_values -> policy_denied + one audit row (Q6);
   the text is routes.PII_TEXT, shared by every PII refusal (fix-branch answer 2). With an
   unknown id in the same card the user sees what a hidden id at that spot gives (step 1 text
   and sides; no existence oracle); the audit row stays pii_hidden with known ids only.
3. deferred features used at question time -> not_covered deferred_feature (4.4)
4. contract gaps the Pydantic validators miss (incl. a distinct_values dimension that is not
   a dimension or time dimension) -> error (logged); shared_dimensions vs the dispatch
   case is checked right after step 6 (it needs the dispatch)
5. filter on a numeric fact column that is not row_filterable -> row_level_fact_filter_v1_1
4c. personal data (flow/b7_personal.py, spec 5.2, 5.3) -> not_covered with the code of the rule, also for the options of
    a clarify card
4b. declarations of the model that are not built yet (flow/b7_gates.py, spec 3.5), for the warehouse routes; a
    clarify card gets the two text gates before its question is asked
6. cross-view: closed op set, unit_mismatch, non_additive_op (R1), grain, dispatch case 1-4
7. cost: estimated statements of the card > max_total_warehouse_statements_per_turn (Q1)

B7 builds no SQL, no RLS predicate (3b) and no stitching (3c). It only decides and refuses.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Collection, Literal, Sequence

from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import TERM_PREFIX, PlannedSubQuestion, PlanOutput
from phase_b.db import connect
from phase_b.engine import capabilities
from phase_b.flow import b7_gates, b7_personal, security_audit
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b5_clarify import merge_patch
from phase_b.flow.routes import DISTINCT_REFUSED_TEXT, NO_DEFINITION_TEXT, PII_TEXT
from phase_b.index import policy

log = logging.getLogger("phase_b.b7")

# short code texts for the card (owner Q6); no member or value names (no existence oracle)
POLICY_TEXT = "Not available: this question uses a view or field you have no access to."
# PII_TEXT (every PII refusal, owner answer 2): imported from routes above, defined once there
# explain refusals (unknown or hidden member): the same text as the explain route card
EXPLAIN_REFUSED_TEXT = NO_DEFINITION_TEXT
# distinct_values refusals (unknown or hidden view / member): DISTINCT_REFUSED_TEXT, imported
# from routes above, the same text as the route card

UNIT_OPS = frozenset({"diff", "abs_diff", "pct_diff", "sum"})                  # same unit only
DERIVED = frozenset({"diff", "abs_diff", "pct_diff", "ratio", "sum"})          # not member ids
GRAIN_ORDER = {"day": 0, "week": 1, "month": 2, "quarter": 3, "year": 4}
CALENDAR_GRAINS = frozenset({"quarter", "year"})   # grains where fiscal and Gregorian differ
NUMERIC_TYPES = frozenset({"integer", "int", "smallint", "bigint", "biginteger", "long",
                           "decimal", "numeric", "number", "float", "double", "real"})
TOTAL_PURPOSES = frozenset({"grand_total", "scalar_total"})
WAREHOUSE_ROUTES = frozenset({"data", "why", "distinct_values"})
DIM_KINDS = frozenset({"dimension", "time_dimension"})        # distinct_values targets

# the fixed sentence of every contract code. It goes back to the planner on its one retry, so it never holds a
# member, view or value of the question (spec PLN-2, PLN-3)
CONTRACT_HELP: dict[str, str] = {
    "invalid_output": "The output did not match the required structure.",
    "combine_not_on_data": "Only a sub-question with route data may compare query plans.",
    "plan_names_invalid": "plan_names needs one different, non-empty name for each query plan.",
    "unknown_plan_name": "Every side and the baseline must be a name from plan_names.",
    "plan_name_used_twice": "A name may appear only once in sides.",
    "side_count_invalid": (f"A comparison needs 2 to {LIMITS.max_planned_queries_per_card} sides."),
    "baseline_not_a_side": "The baseline must be one of the sides.",
    "side_index_out_of_range": "A compared side must be one of the query plans.",
    "side_indices_not_unique": "A query plan may be compared only once.",
    "shared_dimensions_mismatch": "The compared query plans and their shared dimensions do not agree.",
    "distinct_values_wrong_route": "Only route distinct_values takes a distinct_values request.",
    "distinct_values_not_a_dimension": "distinct_values needs a dimension or a time dimension.",
    "explain_members_wrong_route": "Only route explain takes explain_members.",
    "explain_members_missing": "Route explain needs at least one entry in explain_members.",
    "clarify_options_wrong_route": "Only route clarify takes clarify_options.",
    "clarify_patch_invalid": "Each clarify option needs a patch that is a complete, valid query plan.",
    "not_covered_reason_wrong_route": "Only route not_covered takes a not_covered_reason.",
    "filter_on_measure": "A filter takes a dimension or a column, not a measure. Limit a measure with having.",
}

Status = Literal["ok", "clarify", "policy_denied", "not_covered", "error"]


@dataclass(frozen=True)
class Dispatch:
    """Cross-view dispatch (spec 7A.3). shared_keys: shared_dimension_id (or the member id when
    the same member is on every side) of the aligned grouping dimensions, case 2 only.
    rollup_grain: case 2 with different time grains, the common (coarsest) grain."""
    case: int
    shared_keys: tuple[str, ...] = ()
    rollup_grain: str | None = None


@dataclass(frozen=True)
class ValidateResult:
    status: Status
    code: str | None = None          # reason code (not_covered), error code, or denial code
    detail: str = ""
    statements: int = 0              # estimated warehouse statements of the card
    dispatch: Dispatch | None = None
    offered_alternative: str | None = None     # "case_3" with no_shared_dimension
    denied_sides: tuple[int, ...] = ()         # query_plans indexes refused by policy / PII
    notice: str | None = None                  # text for the user of a gate of the model's declarations


class _Stop(Exception):
    def __init__(self, result: ValidateResult):
        super().__init__(result.code)
        self.result = result


@dataclass(frozen=True)
class _Ref:
    member: str
    kind: str          # measure | group | filter | time | other
    side: int | None   # index in query_plans; None for distinct_values / clarify options


# ---------------------------------------------------------------- references
def _plan_refs(info: policy.ModelInfo, ir: IRv1, side: int | None) -> list[_Ref]:
    out: list[_Ref] = [_Ref(m, "measure", side) for m in ir.measures]
    out += [_Ref(d, "group", side) for d in ir.dimensions]
    filters = list(ir.filters)
    if ir.compare is not None:
        filters += [*ir.compare.filter_left, *ir.compare.filter_right]
    out += [_Ref(f.member, "filter", side) for f in filters]
    periods = [ir.time] + ([ir.compare.period_a, ir.compare.period_b] if ir.compare else [])
    explicit = [p.time_dim for p in periods if p is not None and p.time_dim]
    out += [_Ref(t, "time", side) for t in explicit]
    # the view's default time dimension is used implicitly by a period without time_dim and
    # by a time grain without an explicit time_dim
    implicit = any(p is not None and not p.time_dim for p in periods) or (
        ir.time_grain is not None and not (ir.time is not None and ir.time.time_dim))
    if implicit and ir.view in info.views:
        out.append(_Ref(info.views[ir.view].ext.default_time_dim, "time", side))
    for h in ir.having:
        if h.measure not in DERIVED:
            out.append(_Ref(h.measure, "measure", side))
    if ir.rank is not None:
        if ir.rank.by not in DERIVED:
            out.append(_Ref(ir.rank.by, "other", side))
        out += [_Ref(p, "group", side) for p in ir.rank.partition_by]
    if ir.share is not None:
        out += [_Ref(ir.share.measure, "measure", side), _Ref(ir.share.by, "group", side)]
    out += [_Ref(k, "other", side) for k, _ in ir.order_by if k not in DERIVED]
    return out


def _time_dim(info: policy.ModelInfo, ir: IRv1) -> str | None:
    if ir.time is not None and ir.time.time_dim:
        return ir.time.time_dim
    v = info.views.get(ir.view)
    return v.ext.default_time_dim if v is not None else None


def _patched(sq: PlannedSubQuestion, base: IRv1 | None) -> list[IRv1 | None]:
    """Each clarify option's patch applied to the paused IR (or to an empty document)."""
    doc = base.model_dump(mode="json") if base is not None else {}
    out: list[IRv1 | None] = []
    for opt in sq.clarify_options:
        try:
            out.append(IRv1.model_validate(merge_patch(doc, opt.ir_patch)))
        except (ValidationError, TypeError, ValueError):
            out.append(None)
    return out


def _is_plain_field(info: policy.ModelInfo, m: str) -> bool:
    """A dataset column that is neither a measure nor a (time) dimension."""
    return info.is_field(m) and m not in info.kinds


# ---------------------------------------------------------------- 1 + 2: policy and PII
def _deny(conn, ctx: LoadedContext, sq, turn_id, code, text, sides, members, views,
          shown_sides=None):
    """One policy_denied audit row (known ids, denied sides) and the refusal. `shown_sides`: the
    sides the user sees refused (default: `sides`); it may add sides with an unknown id."""
    info = policy.get_model(ctx.manifest)
    shown = sides if shown_sides is None else shown_sides
    known = sorted({m for m in members if info.is_field(m) or info.is_metric(m)
                    or m in info.kinds})
    # sub_question_id is an untrusted LLM string: store only its hash (as B5 does for state ids)
    payload = {"code": code, "turn_id": turn_id,
               "sub_question_id_sha256": hashlib.sha256(sq.sub_question_id.encode()).hexdigest(),
               # plan sides only: a dv / explain / clarify-patch ref has no side (None), which
               # must not reach sorted() next to ints (that raised before the audit row)
               "denied_sides": sorted({s for s in sides if s is not None}), "members": known,
               "views": sorted({v for v in views if v in info.views})}
    with connect.tenant_scope(conn, ctx.tenant_id):
        security_audit.write_event(conn, ctx.tenant_id, ctx.user.user_id, "policy_denied",
                                   payload)
    log.warning("b7 policy_denied: %s", code)
    raise _Stop(ValidateResult("policy_denied", code, text,
                               denied_sides=tuple(sorted({s for s in shown if s is not None}))))


def _known(info: policy.ModelInfo, m: str) -> bool:
    return info.is_field(m) or info.is_metric(m) or m in info.kinds


def _ok_in_view(info: policy.ModelInfo, user, mv: dict, r: _Ref, view: str) -> bool:
    if r.kind == "filter" and _is_plain_field(info, r.member):
        ds = info.dataset_of(r.member)
        if ds not in info.views[view].datasets:
            return False
        acc = policy.resolve(info, user, view, ds)
        return acc.kind != "DENIED" and r.member not in acc.blocked
    return view in mv.get(r.member, [])


def restricted(plan: PlanOutput, info: policy.ModelInfo, user) -> bool:
    """True when the plan names something the user may not see: a hidden or unknown view or member, or a PII `hide`
    member. Such a plan is never retried (spec PLN-3): B7 refuses it and writes the audit row. A hidden and an
    unknown id give the same result."""
    views_ok = policy.allowed_views(info, user)
    mv = policy.member_views(info, user)
    allowed = policy.allowed_members(info, user)
    for sq in plan.sub_questions:
        groups = [(p.view, _plan_refs(info, p, None)) for p in [*sq.query_plans, *_patched(sq, None)]
                  if p is not None]
        if sq.distinct_values is not None:
            dv = sq.distinct_values
            groups.append((dv.view, [_Ref(dv.dimension, "group", None)] +
                           [_Ref(f.member, "filter", None) for f in dv.filters]))
        if any(m not in allowed and not m.startswith(TERM_PREFIX) for m in sq.explain_members):
            return True
        for view, refs in groups:
            if view not in views_ok:
                return True
            for r in refs:
                ext = info.dim_ext.get(r.member)
                if not _known(info, r.member) or not _ok_in_view(info, user, mv, r, view) \
                        or (r.kind != "measure" and ext is not None and ext.pii == "hide"):
                    return True
    return False


def _check_policy(conn, ctx, sq, turn_id, info, plan_refs, extra, dv_refs
                  ) -> ValidateResult | None:
    """Deny (one audit row) a view or member the user may not see. Owner decisions 7, 3 and
    answer 1 (fix branch): on every path (data plan sides, clarify patches, explain_members,
    distinct_values) an id that is not in the model is not denied here; the return value is then
    the quiet refusal (not_covered no_matching_member, the same text and refused sides as a
    hidden id on that path), returned by the caller after the PII check (a hidden or PII member
    next to an unknown one is still audited). None = nothing unknown."""
    user = ctx.user
    views_ok = policy.allowed_views(info, user)
    mv = policy.member_views(info, user)
    bad_views, bad_members, sides = [], [], []

    def ok_in_view(r: _Ref, view: str) -> bool:
        return _ok_in_view(info, user, mv, r, view)

    # data plans, clarify option patches (on clarify_base) and resumed cards (owner answer 1, fix
    # branch): the same rule. An id that is not in the model is quiet (its side is still refused,
    # so the user sees the same card); a known view or member the user may not see is denied.
    # With a view not in the model, a known member is hidden when no allowed view shows it.
    plan_unknown: list[int | None] = []
    for view, refs, side in plan_refs:
        if view in info.views and view not in views_ok:
            bad_views.append(view)
            sides.append(side)
            continue
        if view not in info.views:
            plan_unknown.append(side)
        for r in refs:
            if not _known(info, r.member):
                plan_unknown.append(side)
            elif not (ok_in_view(r, view) if view in info.views else
                      any(ok_in_view(r, v) for v in views_ok)):
                bad_members.append(r.member)
                sides.append(side)
    plan_bad = bool(bad_views or bad_members)
    # distinct_values (owner decision 3): a known view or member the user may not see is denied;
    # an id not in the model is quiet. With a view not in the model, a known member is hidden
    # when no allowed view shows it.
    dv_bad, dv_unknown = False, False
    if dv_refs is not None:
        view, refs = dv_refs
        if view in info.views and view not in views_ok:
            bad_views.append(view)
            sides.append(None)
            dv_bad = True
        else:
            dv_unknown = view not in info.views
            for r in refs:
                if not _known(info, r.member):
                    dv_unknown = True
                elif not (ok_in_view(r, view) if view in info.views else
                          any(ok_in_view(r, v) for v in views_ok)):
                    bad_members.append(r.member)
                    sides.append(None)
                    dv_bad = True
    # explain_members: any allowed view. Owner decision 7: an id that is not in the model is a
    # quiet no_matching_member (no audit row); a known member the user may not see is
    # policy_denied + audit. Both show the same text (no existence oracle).
    allowed = policy.allowed_members(info, user)
    explain_views, ex_unknown = [], False
    view_ids = {policy.view_member_id(v): v for v in info.views}
    for m in extra:
        if m in allowed or m.startswith(TERM_PREFIX):      # a term is no member: routes.explain answers it
            continue
        if m in view_ids:
            explain_views.append(view_ids[m])
        elif not _known(info, m):
            ex_unknown = True
            continue
        bad_members.append(m)
        sides.append(None)
    # the sides the user sees refused: hidden and unknown alike (no existence oracle); the audit
    # row lists only the sides with a hidden id
    shown_sides = {s for s in sides + plan_unknown if s is not None}
    if bad_views or bad_members:
        code = "view_not_allowed" if bad_views else "member_not_allowed"
        text = POLICY_TEXT if plan_bad or plan_unknown else (
            # an unknown dv id must pick the dv text, as a hidden one does (no existence oracle)
            DISTINCT_REFUSED_TEXT if dv_bad or dv_unknown else EXPLAIN_REFUSED_TEXT)
        _deny(conn, ctx, sq, turn_id, code, text, sides, bad_members, bad_views + explain_views,
              shown_sides)
    sides_t = tuple(sorted(shown_sides))
    if plan_unknown:
        return ValidateResult("not_covered", "no_matching_member", POLICY_TEXT,
                              denied_sides=sides_t)
    if dv_unknown:
        return ValidateResult("not_covered", "no_matching_member", DISTINCT_REFUSED_TEXT)
    if ex_unknown:
        return ValidateResult("not_covered", "no_matching_member", EXPLAIN_REFUSED_TEXT)
    return None


def _check_pii(conn, ctx, sq, turn_id, info, plan_refs,
               quiet: ValidateResult | None = None) -> None:
    """Deny (one pii_hidden audit row, known ids only) a `pii: hide` member. `quiet`: the quiet
    refusal of an unknown id in the same card (step 1). No existence oracle: a hidden id at that
    spot stops at step 1 with the path's policy text and its own sides, so with an unknown id the
    user sees that same text and those same sides (the audit row still records the PII hit)."""
    hits, sides = [], []
    for _view, refs, side in plan_refs:
        for r in refs:
            ext = info.dim_ext.get(r.member)
            if r.kind != "measure" and ext is not None and ext.pii == "hide":
                hits.append(r.member)
                sides.append(side)
    if hits:
        if quiet is None:
            _deny(conn, ctx, sq, turn_id, "pii_hidden", PII_TEXT, sides, hits, [])
        else:
            _deny(conn, ctx, sq, turn_id, "pii_hidden", quiet.detail, sides, hits, [],
                  quiet.denied_sides)


# ---------------------------------------------------------------- 3: deferred
def _not_covered(code: str, detail: str = "", **kw) -> _Stop:
    return _Stop(ValidateResult("not_covered", code, detail, **kw))


def _check_deferred(ctx, info, sq, plan_refs) -> None:
    if sq.route not in WAREHOUSE_ROUTES:
        return
    t = info.tenant

    def need(name: str):
        code = capabilities.setting(name)
        if code is not None:
            raise _not_covered("deferred_feature", code)

    need(f"calendar:{t.calendar.type}")
    if t.min_group_size > 1:
        need("min_group_size")
    if t.warehouse_policy.max_bytes_scanned is not None:
        need("max_bytes_scanned")
    roles = [info.roles[n] for n in ctx.user.roles if n in info.roles]
    used_ds = {info.dataset_of(r.member) for _v, refs, _s in plan_refs for r in refs}
    grants = [g for g in t.row_grants if g.role in {r.name for r in roles}] + \
        [g for r in roles for g in r.deny_rules]
    if any(g.value_source == "entitlement_table" and
           info.dataset_of_ident.get(tuple(g.dataset.parts)) in used_ds for g in grants):
        need("entitlement_table")
    if any(r.column_masks for r in roles):
        need("column_masks")
    for _v, refs, _s in plan_refs:
        for r in refs:
            mext = info.metric_ext(r.member)
            if mext is not None and mext.semi_additive_rule is not None:
                need(f"semi_additive_rule:{mext.semi_additive_rule}")
            dext = info.dim_ext.get(r.member)
            if dext is not None and dext.pii in ("mask", "allow_aggregate_only"):
                need(f"pii:{dext.pii}")


# ---------------------------------------------------------------- 4: contract gaps
def _error(code: str) -> _Stop:
    log.warning("b7 contract error: %s", code)
    return _Stop(ValidateResult("error", code, code))


def _check_names(sq: PlannedSubQuestion) -> None:
    req, names, n = sq.combine_request, sq.plan_names, len(sq.query_plans)
    if sq.route != "data":
        raise _error("combine_not_on_data")
    if len(names) != n or len(set(names)) != n or not all(x.strip() for x in names):
        raise _error("plan_names_invalid")
    if any(x not in names for x in [*req.sides, *([req.baseline] if req.baseline is not None else [])]):
        raise _error("unknown_plan_name")
    if len(set(req.sides)) != len(req.sides):
        raise _error("plan_name_used_twice")
    if not 2 <= len(req.sides) <= LIMITS.max_planned_queries_per_card:
        raise _error("side_count_invalid")
    if req.baseline is not None and req.baseline not in req.sides:
        raise _error("baseline_not_a_side")


def name_problem(sq: PlannedSubQuestion) -> str | None:
    """The contract code of the named sides of a sub-question with a combine_request, or None."""
    try:
        _check_names(sq)
    except _Stop as s:
        return s.result.code
    return None


def _check_contract(info, sq, patched, plan_refs) -> None:
    n = len(sq.query_plans)
    c = sq.combine
    req = sq.combine_request
    if c is None and req is not None:          # the planner's named sides, not turned into a combine
        _check_names(sq)
    if c is not None:
        if sq.route != "data":
            raise _error("combine_not_on_data")
        if any(not 0 <= i < n for i in c.side_indices):
            raise _error("side_index_out_of_range")
        if len(set(c.side_indices)) != len(c.side_indices):
            raise _error("side_indices_not_unique")
    if sq.distinct_values is not None and sq.route != "distinct_values":
        raise _error("distinct_values_wrong_route")
    # policy (step 1) already denied a member the user cannot see; an allowed member that is
    # not a dimension or time dimension (e.g. a measure) is a shape error, not a denial
    if sq.distinct_values is not None and \
            info.kinds.get(sq.distinct_values.dimension) not in DIM_KINDS:
        raise _error("distinct_values_not_a_dimension")
    if sq.explain_members and sq.route != "explain":
        raise _error("explain_members_wrong_route")
    if sq.route == "explain" and not sq.explain_members:
        raise _error("explain_members_missing")
    if sq.clarify_options and sq.route != "clarify":
        raise _error("clarify_options_wrong_route")
    if sq.route == "clarify" and any(p is None for p in patched):
        raise _error("clarify_patch_invalid")
    if sq.not_covered_reason is not None and sq.route != "not_covered":
        raise _error("not_covered_reason_wrong_route")
    for _v, refs, _s in plan_refs:
        if any(r.kind == "filter" and info.is_metric(r.member) for r in refs):
            raise _error("filter_on_measure")


# ---------------------------------------------------------------- 5: row-level fact filter
def _check_row_filter(info, plan_refs) -> None:
    for _v, refs, _s in plan_refs:
        for r in refs:
            if r.kind != "filter" or not _is_plain_field(info, r.member):
                continue
            dtype = str(info.field_datatype(r.member) or "").lower()
            fext = info.field_extension(r.member, "field")
            if dtype in NUMERIC_TYPES and not (fext is not None and fext.row_filterable):
                raise _not_covered("row_level_fact_filter_v1_1", r.member)


def contract_problems(plan: PlanOutput, info: policy.ModelInfo) -> list[str]:
    """The contract codes of a plan (at most one per sub-question). No database and no warehouse. validate() checks
    the same rules again."""
    out: list[str] = []
    for sq in plan.sub_questions:
        patched = _patched(sq, None)
        plan_refs = [(p.view, _plan_refs(info, p, i), i) for i, p in enumerate(sq.query_plans)]
        try:
            _check_contract(info, sq, patched, plan_refs)
            c = sq.combine
            if c is not None and set(c.shared_dimensions) != set(
                    shared_keys(info, [sq.query_plans[i] for i in c.side_indices])):
                raise _error("shared_dimensions_mismatch")
        except _Stop as s:
            out.append(s.result.code)
    return out


# ---------------------------------------------------------------- 6: cross-view
def _unit_key(info, m: str):
    e = info.metric_ext(m)
    return (None, None, None) if e is None else (e.unit, e.unit_column, e.currency_column)


def _view_grain(info, ir: IRv1) -> str:
    td = _time_dim(info, ir)
    te = info.field_extension(td, "time") if td else None
    return te.grain if te is not None else "day"


def _view_tz(ctx, info, view: str) -> str:
    v = info.views[view].ext.timezone
    return v or ctx.user.timezone or ctx.settings.get("timezone") or info.tenant.calendar.timezone


def _side_calendar(info, ir: IRv1):
    cal = info.tenant.calendar
    if ir.time is not None and ir.time.calendar == "fiscal" and cal.fiscal_year_start_month != 1:
        return ("fiscal", cal.fiscal_year_start_month)
    return ("gregorian", 1)       # owner Q13: fiscal on a start-month-1 tenant = Gregorian


def _aligned_keys(info, sides: list[IRv1]) -> tuple[str, ...] | None:
    """The shared keys of the grouping of all sides, or None when the sides do not group the same way."""
    def key(m: str) -> str:
        ext = info.dim_ext.get(m)
        return ext.shared_dimension_id if ext is not None and ext.shared_dimension_id else m

    keysets = [tuple(sorted(key(d) for d in p.dimensions)) for p in sides]
    timed = {p.time_grain is not None for p in sides}
    aligned = len(set(keysets)) == 1 and len(timed) == 1 and \
        all(len(set(k)) == len(k) for k in keysets)
    return keysets[0] if aligned else None


def shared_keys(info, sides: list[IRv1]) -> list[str]:
    """What combine.shared_dimensions must hold for these sides (spec 8.2)."""
    return list(_aligned_keys(info, sides) or ())


def _check_cross_view(ctx, info, sq) -> Dispatch | None:
    plans = sq.query_plans
    c = sq.combine
    # closed operator set (combine and same-view compares)
    ops_all = list(c.ops) if c is not None else []
    for p in plans:
        if p.compare is not None:
            ops_all += list(p.compare.ops)
    for op in ops_all:
        if (code := capabilities.op_refusal(info, op, [])) is not None:
            raise _not_covered(code)
    # units and R1
    calculated = [(op, p.measures) for p in plans if p.compare is not None for op in p.compare.ops]
    if c is not None:
        measures = [m for i in c.side_indices for m in plans[i].measures]
        if set(c.ops) & UNIT_OPS and len({_unit_key(info, m) for m in measures}) > 1:
            raise _not_covered("unit_mismatch")
        calculated += [(op, measures) for op in c.ops]
    for op, used in calculated:
        if (code := capabilities.op_refusal(info, op, used)) is not None:
            raise _not_covered(code)
    # a finer grain explicitly asked on a coarser view: never prorated down
    for p in plans:
        if p.time_grain is not None and \
                GRAIN_ORDER[p.time_grain] < GRAIN_ORDER[_view_grain(info, p)]:
            raise _not_covered("cannot_prorate_grain", p.time_grain)
    if c is None:
        return None
    sides = [plans[i] for i in c.side_indices]
    if not any(p.dimensions or p.time_grain for p in sides):
        return Dispatch(1)

    keys = _aligned_keys(info, sides)
    timed = {p.time_grain is not None for p in sides}
    if keys is None:
        if c.row_level_requested:
            raise _not_covered("no_shared_dimension", offered_alternative="case_3")
        return Dispatch(3)
    rollup = None
    if timed == {True}:
        if len({_view_tz(ctx, info, p.view) for p in sides}) > 1:
            raise _not_covered("incompatible_grain", "time_zone")
        grains = {p.time_grain for p in sides}
        common = max(grains, key=GRAIN_ORDER.__getitem__)
        if common in CALENDAR_GRAINS and len({_side_calendar(info, p) for p in sides}) > 1:
            raise _not_covered("incompatible_grain", "calendar")
        if len(grains) > 1:
            rollup = common
    return Dispatch(2, keys, rollup)


def _check_shared_dimensions(sq, dispatch: Dispatch | None) -> None:
    """Contract gap (spec 8.2): combine.shared_dimensions holds the shared_dimension_id values
    of the aligned dimensions. Case 2: the same set as dispatch.shared_keys; cases 1, 3: []."""
    if dispatch is None:
        return
    want = set(dispatch.shared_keys) if dispatch.case == 2 else set()
    if set(sq.combine.shared_dimensions) != want:
        raise _error("shared_dimensions_mismatch")


# ---------------------------------------------------------------- 7: cost
def _estimate(sq: PlannedSubQuestion, dispatch: Dispatch | None) -> int:
    n = sum(2 if p.compare is not None else 1 for p in sq.query_plans)
    if sq.route == "distinct_values":
        n += 1
    if dispatch is not None and dispatch.case == 3:
        sides = set(sq.combine.side_indices)
        totals = {p.view for j, p in enumerate(sq.query_plans)
                  if j not in sides and sq.purposes[j] in TOTAL_PURPOSES
                  and not p.dimensions and p.time_grain is None}
        n += sum(1 for i in sq.combine.side_indices if sq.query_plans[i].view not in totals)
    return n


def _gate_result(gate: b7_gates.Refused) -> ValidateResult:
    return ValidateResult("not_covered", gate.code, gate.text, notice=gate.text)


# ---------------------------------------------------------------- entry point
def validate(conn, ctx: LoadedContext, sq: PlannedSubQuestion, *, turn_id: str,
             clarify_base: IRv1 | None = None, question: str | None = None,
             spans: Sequence[str] = (), rules_removed: Collection[str] = ()) -> ValidateResult:
    """Validate one card. `conn` is an idle app connection (used only for the audit row).
    `clarify_base`: the paused IR the clarify option patches apply to (B5); None = empty.
    `question`: the whole question of the turn; `spans`: the question_span of every card of the turn.
    `rules_removed`: rules that this follow-up takes away from the earlier answer; the text may name them."""
    info = policy.get_model(ctx.manifest)
    patched = _patched(sq, clarify_base)
    plan_refs: list[tuple[str, list[_Ref], int | None]] = [
        (p.view, _plan_refs(info, p, i), i) for i, p in enumerate(sq.query_plans)]
    patch_refs = [(p.view, _plan_refs(info, p, None), None) for p in patched if p is not None]
    dv_refs = None
    if sq.distinct_values is not None:
        dv = sq.distinct_values
        dv_refs = (dv.view, [_Ref(dv.dimension, "group", None)] +
                   [_Ref(f.member, "filter", None) for f in dv.filters])
    try:
        quiet = _check_policy(conn, ctx, sq, turn_id, info, plan_refs + patch_refs,
                              sq.explain_members, dv_refs)
        plan_refs += ([(dv_refs[0], dv_refs[1], None)] if dv_refs is not None else []) + patch_refs
        _check_pii(conn, ctx, sq, turn_id, info, plan_refs, quiet)
        if quiet is not None:          # unknown id: no audit row (decisions 7, 3; answer 1)
            return quiet
        _check_deferred(ctx, info, sq, plan_refs)
        _check_contract(info, sq, patched, plan_refs)
        code = b7_personal.check(info, sq, [*sq.query_plans, *(p for p in patched if p is not None)])
        if code is not None:
            says = capabilities.SENTENCES[code]
            return ValidateResult("not_covered", code, says, notice=says)
        if sq.route == "not_covered":            # B4 reasons pass through unchanged
            return ValidateResult("not_covered", sq.not_covered_reason,
                                  sq.not_covered_detail or "")
        if sq.route == "clarify":
            # the answer keeps only the part of this card, so the text gates read the whole question now
            gate = b7_gates.check(info, ctx.user, sq, question=question, spans=spans, only=b7_gates.TEXT_GATES,
                                  plans=[p for p in (clarify_base, *patched) if p is not None]) or \
                b7_gates.rule_use(info, ctx.user, sq, question=question, spans=spans, removed=rules_removed,
                                  options=[p for p in patched if p is not None]) or \
                b7_gates.benchmark_use(info, ctx.user, sq, question=question, spans=spans,
                                       options=[p for p in (clarify_base, *patched) if p is not None])   # BEN-8
            if gate is not None:
                return _gate_result(gate)
            return ValidateResult("clarify")
        if sq.route in WAREHOUSE_ROUTES:
            gate = b7_gates.check(info, ctx.user, sq, question=question, spans=spans) or \
                b7_gates.word_order(info, sq) or \
                b7_gates.rule_use(info, ctx.user, sq, question=question, spans=spans, removed=rules_removed) or \
                b7_gates.benchmark_use(info, ctx.user, sq, question=question, spans=spans)
            if gate is not None:
                return _gate_result(gate)
        _check_row_filter(info, plan_refs)
        dispatch = _check_cross_view(ctx, info, sq)
        _check_shared_dimensions(sq, dispatch)
        n = _estimate(sq, dispatch)
        if n > LIMITS.max_total_warehouse_statements_per_turn:
            log.warning("b7 contract error: statement_budget")
            return ValidateResult("error", "statement_budget", "statement_budget", statements=n)
        return ValidateResult("ok", statements=n, dispatch=dispatch)
    except _Stop as s:
        return s.result
