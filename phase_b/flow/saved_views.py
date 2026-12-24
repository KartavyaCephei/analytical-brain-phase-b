"""Step 15 (spec block EF 6.1): runs a stored plan for a viewer. The steps are those of a question (B6, filter values,
B7, engine, gateway, shape, visuals: flow/turn.py), with no AI: the LLM of a run raises when called (SAV-2). The run
uses the rights of the viewer only; the check user of the plan runner (flow/run_plan.py) is never used here.

Rights of a run, in this order: B1 (the caller), `names_status` (gone or not allowed), `check_filters` (dimension and
value), B7 and the engine inside the card."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, replace
from datetime import datetime

from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.plan import DistinctValuesRequest, PlannedSubQuestion
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.contracts.ui import BlockResult, ViewRun
from phase_b.db import views as db_views
from phase_b.flow import b6_resolve, b7_validate, card_view, fmt, naming, problems, routes, turn
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.steps import Narration, NoConversations, NoEvidence, NoProgress, ShapedRun
from phase_b.index import policy

LISTS = ("kpi_cards", "charts", "tables")
PERIOD = "Period"                                     # in filters_not_used, when period_days cannot be applied
NEUTRAL_TITLE = "Saved view"
NO_ACCESS = "You do not have access to this view."
UNAVAILABLE = "This view is not available."
FAILED = "This block could not be loaded."
NO_DATA = "No data for this period."


class Refused(Exception):
    """A request that gets no block: the HTTP status and the code of the error body."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


NOT_FOUND = (404, "not_found")
INVALID = (422, "invalid_request")


@dataclass
class Ran:
    """One finished run: the card, the shaped runs (rows in memory) and what the block says about it."""
    sq: PlannedSubQuestion
    card: AnswerCard
    shaped: dict[str, ShapedRun]
    runs: list[QueryRun]                              # every run of the card, also a failed one
    not_used: list[str]
    period_applied: bool
    head: dict                                        # period_text, data_as_of_text, stale_text, warnings, notes


# ================================================================ rights and names
def names_status(ctx: LoadedContext, irs: list[IRv1]) -> str:
    """SAV-4: "unavailable" when a name of the plan is not in today's model, else "no_access" when this user may not
    see one, else "ok". B7 refuses both in the same way, so the two are told apart here; B7 still runs."""
    info = policy.get_model(ctx.manifest)
    refs = [(ir.view, ref) for ir in irs for ref in b7_validate._plan_refs(info, ir, None)]
    for area, ref in refs:
        view = info.views.get(area)
        if view is None:
            return "unavailable"
        there = info.dataset_of(ref.member) in view.datasets if b7_validate._is_plain_field(info, ref.member) \
            else ref.member in info.view_members(area)
        if not there:
            return "unavailable"
    allowed = policy.allowed_views(info, ctx.user)
    visible = policy.member_views(info, ctx.user)
    for area, ref in refs:
        if area not in allowed or not b7_validate._ok_in_view(info, ctx.user, visible, ref, area):
            return "no_access"
    return "ok"


def filter_dimension(ctx: LoadedContext, dimension: str) -> list[str]:
    """The areas in which this user may filter by `dimension`. 422 for one that does not exist, is not visible or is
    personal data: the reply does not tell which."""
    info = policy.get_model(ctx.manifest)
    areas = policy.member_views(info, ctx.user).get(dimension, [])
    if info.kinds.get(dimension) != "dimension" or not areas or info.personal.kind(dimension) != "allow":
        raise Refused(*INVALID)
    return areas


def _grouped_by(sq: PlannedSubQuestion, ir: IRv1, dimension: str) -> bool:
    """A comparison whose groups are made by `dimension` (SAV-16)."""
    def on(filters):
        return sorted(f.model_dump_json() for f in filters if f.member == dimension)

    if ir.compare is not None and ir.compare.kind == "segments" \
            and (on(ir.compare.filter_left) or on(ir.compare.filter_right)):
        return True
    if sq.combine is None:
        return False
    return len({tuple(on(sq.query_plans[i].filters)) for i in sq.combine.side_indices}) > 1


async def _check_value(t, view: str, dimension: str, value: str) -> None:
    """SAV-9: exactly a value that this user may see, asked with the value list route (its row rules apply)."""
    req = DistinctValuesRequest(view=view, dimension=dimension,
                                filters=[Filter(member=dimension, op="eq", values=[value])])
    res = await t.db(routes.distinct_values, t.ctx, req, t.distinct)
    if value not in [str(v) for v in res.values or [] if v is not None]:
        raise Refused(*INVALID)


async def check_filters(t, sq: PlannedSubQuestion, choices) -> tuple[PlannedSubQuestion, list[str]]:
    """SAV-9, SAV-16. Returns the plan with the filters in it and the labels of the dimensions left out."""
    info = policy.get_model(t.ctx.manifest)
    visible = policy.member_views(info, t.ctx.user)
    plans, not_used = list(sq.query_plans), []
    for choice in choices:
        areas = filter_dimension(t.ctx, choice.dimension)
        own = next((p.view for p in plans if p.view in areas), areas[0])
        await _check_value(t, own, choice.dimension, choice.value)
        if not all(p.view in visible[choice.dimension] and not _grouped_by(sq, p, choice.dimension) for p in plans):
            not_used.append(naming.display_name(info, choice.dimension))
            continue
        new = Filter(member=choice.dimension, op="eq", values=[choice.value])
        plans = [p.model_copy(update={"filters": [*(f for f in p.filters if f.member != choice.dimension), new]})
                 for p in plans]
    return sq.model_copy(update={"query_plans": plans}), not_used


# ================================================================ period and sort
def with_period(sq: PlannedSubQuestion, days: int) -> tuple[PlannedSubQuestion, bool]:
    """SAV-15: the last `days` complete days in every plan. False: not applied (two named periods, or plans whose
    periods differ)."""
    times = {None if p.time is None else p.time.model_dump_json() for p in sq.query_plans}
    if len(times) > 1 or any(p.compare and p.compare.kind == "arbitrary_periods" for p in sq.query_plans):
        return sq, False
    plans = []
    for p in sq.query_plans:
        keep = {} if p.time is None else {"time_dim": p.time.time_dim, "calendar": p.time.calendar}
        time = TimeRange(kind="relative", unit="day", n=days, anchor="completed", **keep)
        plans.append(p.model_copy(update={"time": time}))
    return sq.model_copy(update={"query_plans": plans}), True


def fixed_period(irs: list[IRv1]) -> bool:
    """SAV-5: exact dates, so the result does not move with today."""
    return any((p.time is not None and p.time.kind == "absolute")
               or (p.compare is not None and p.compare.kind == "arbitrary_periods") for p in irs)


def with_sort(sq: PlannedSubQuestion, column: str, direction: str) -> PlannedSubQuestion:
    """SAV-10: the warehouse orders all rows before the cut. A plan with a rank or a limit keeps its own order (it
    decides which rows there are); only the shown rows are then ordered."""
    if not any(column in (*p.dimensions, *p.measures) for p in sq.query_plans):
        raise Refused(*INVALID)
    plans = [p.model_copy(update={"order_by": [(column, direction)]})
             if sq.combine is None and p.rank is None and p.limit is None and p.compare is None
             and column in (*p.dimensions, *p.measures) else p for p in sq.query_plans]
    return sq.model_copy(update={"query_plans": plans})


# ================================================================ the run
class _NoAI:
    async def run(self, *a, **kw):
        raise AssertionError("a run of a view must use no AI")


class _NoNarrate:
    async def narrate(self, *a, **kw):
        return Narration(text=None)


def quiet(deps):
    """SAV-2: the deps of a run: no AI, no evidence, no progress, no stored turn."""
    return replace(deps, llm=_NoAI(), narrate=_NoNarrate(), progress=NoProgress(), evidence=NoEvidence(),
                   conversations=NoConversations(), rerank_fn=None)


async def _freshness(t, irs: list[IRv1]):
    """SAV-7: read before the data statements. The cache key holds the newest date of EACH table, so that new data
    in one table never meets an old row. No date: no cache."""
    if t.fresh is None:
        return None
    found = await t.fresh.for_card(irs, t.now)
    if found is None:
        return None
    dates = sorted((name, task.result()[0]) for name, task in t.fresh._tables.items())
    t.gctx = replace(t.gctx, data_freshness=";".join(f"{name}={day}" for name, day in dates))
    return found


def _rebind(t) -> None:
    """The value sources of the run with today's gateway context (it holds the freshness, so their cache works)."""
    t.live, t.distinct = t.deps.live_for(t.ctx, t.gctx), t.deps.distinct_for(t.ctx, t.gctx)


async def run_card(deps, ctx: LoadedContext, sq: PlannedSubQuestion, request: ViewRun, *, now: datetime,
                   in_plan: tuple = ()) -> Ran | str:
    """SAV-6: a turn id of its own (so its own statement cap). Returns the status when there is no card to run.
    `in_plan`: filter choices that the caller already put into some plans; their values are checked here."""
    status = names_status(ctx, sq.query_plans)
    if status != "ok":
        return status
    register = getattr(deps.engine, "register", None)
    if register is not None and (ctx.tenant_id, ctx.model_version) not in getattr(deps.engine, "_models", {}):
        await asyncio.to_thread(register, ctx.tenant_id, ctx.model_version, ctx.manifest)
    t = turn._start(quiet(deps), ctx, uuid.uuid4().hex, now)
    await t.span("view_run", model_version=ctx.model_version)
    try:
        ran = await _run(t, sq, request, in_plan)
    except Refused:
        raise
    except Exception as e:      # noqa: BLE001 - a failed warehouse or store call; the class goes to the trace only
        await t.span("view_run_error", **turn._exc_fields(e))
        return "error"
    codes = [r.error_code for r in ran.runs if r.error_code]
    await t.span("view_run_end", status=ran.card.status, error_code=codes[0] if codes else None)
    return ran


async def _run(t, sq: PlannedSubQuestion, request: ViewRun, in_plan: tuple) -> Ran:
    ctx = t.ctx
    if request.filters or in_plan:                   # the value checks are cached too (SAV-7, HOM-9)
        await _freshness(t, sq.query_plans)
        _rebind(t)
    for choice in in_plan:
        areas = filter_dimension(ctx, choice.dimension)
        await _check_value(t, sq.query_plans[0].view if sq.query_plans[0].view in areas else areas[0],
                           choice.dimension, choice.value)
    sq, not_used = await check_filters(t, sq, request.filters)
    applied = False
    if request.period_days is not None:
        sq, applied = with_period(sq, request.period_days)
        if not applied:
            not_used.append(PERIOD)
    if request.sort is not None:
        sq = with_sort(sq, request.sort.column, request.sort.direction)
    found = await _freshness(t, sq.query_plans)
    _rebind(t)
    t.spans = (sq.question_span,)                    # SAV-2: the gates of B7 read the stored question part
    card, runs = await turn._data_card(t, sq, clarify_base=None, detect=False)
    card = card_view.with_texts(policy.get_model(ctx.manifest), card, t.shaped)     # as B14 does for a turn
    return Ran(sq, card, t.shaped, runs, not_used, applied, _head(ctx, sq, card, found, t.now))


def _head(ctx: LoadedContext, sq: PlannedSubQuestion, card: AnswerCard, found, now: datetime) -> dict:
    info = policy.get_model(ctx.manifest)
    locale = info.tenant.locale
    head: dict = {"notes": list(card.notes), "warnings": [w.text for w in card.warnings]}
    known = list(card.data_problems)
    if found is not None:
        head["data_as_of_text"] = card_view.DATA_UP_TO.format(date=fmt.local_date(found.day, locale))
        if now > found.stale_from:
            late = problems.with_late_warning(ctx.manifest, [], found.day)[0]
            head["stale_text"] = late.text
    head["warnings"] += [p.text for p in known]
    try:
        span = b6_resolve.resolve_ir(sq.query_plans[0], ctx, now=now).time
        head["period_text"] = card_view.ALL_TIME if span.start is None \
            else fmt.period((span.start, span.end), locale)          # the dates as a turn writes them
    except (b6_resolve.DeferredFeature, b6_resolve.ResolveError):
        pass                                          # the card already says that the run failed
    return head


def status_of(card: AnswerCard) -> str:
    return {"ok": "ok", "partial": "ok", "empty": "empty", "policy_denied": "no_access",
            "error": "error"}.get(card.status, "unavailable")


def no_block(view_id: str, status: str, title: str = NEUTRAL_TITLE, **more) -> BlockResult:
    """A block without data. For no_access and unavailable the title is neutral: a stored one can name a member that
    is gone or that this user may not see now (SAV-4)."""
    message = {"no_access": NO_ACCESS, "unavailable": UNAVAILABLE, "error": FAILED, "empty": NO_DATA}[status]
    if status in ("no_access", "unavailable"):
        title, more = NEUTRAL_TITLE, {}
    return BlockResult(view_id=view_id, title=title, subtitle="", status=status, message=message, **more)


# ================================================================ a pinned visual (SAV-1, SAV-14)
def _plan_index(run_id: str) -> str:
    return run_id.rsplit("_r", 1)[-1]


def identity(listed: str, visual: dict, chart_kind: str | None) -> dict:
    """What a visual is found by again. `visual`: of the stored response, read as it is (UI-14)."""
    if listed == "tables":
        return {"columns": visual.get("columns") or [], "plan": _plan_index(visual.get("run_id") or "")}
    return {"measure": visual.get("measure"), "dimension": visual.get("dimension"),
            "series": visual.get("series") or [], "kind": visual.get("kind"), "chart_kind": chart_kind,
            "plan": _plan_index((visual.get("run_ids") or [""])[0])}


def _find(card: AnswerCard, listed: str, want: dict):
    """The visual of the same plan with the same names; the kind only chooses between several."""
    if listed == "tables":
        return next((x for x in card.tables
                     if x.columns == want["columns"] and _plan_index(x.run_id) == want["plan"]), None)
    # a line by category has one series for each category, and their number follows the data
    by_category = want["kind"] == "line" and bool(want["dimension"])
    same = [x for x in getattr(card, listed)
            if (x.measure, x.dimension) == (want["measure"], want["dimension"])
            and (x.series == want["series"] or by_category and x.kind == "line")
            and _plan_index(x.run_ids[0]) == want["plan"]]
    best = min(same, key=lambda x: x.kind != want["kind"], default=None)
    if best is None or want.get("chart_kind") in (None, best.kind):
        return best
    return next((a for a in best.alternatives if a.kind == want["chart_kind"]), best)


def ordered(data, column: str, direction: str):
    """The shown rows in the asked order, each with its texts; a cell that is no number (none, or hidden) is last in a
    number column."""
    if data is None or column not in data.columns:
        return data
    at = data.columns.index(column)
    numbers = any(isinstance(r[at], (int, float)) for r in data.rows)

    def sortable(i: int) -> bool:
        return isinstance(data.rows[i][at], (int, float)) if numbers else data.rows[i][at] is not None

    have = sorted((i for i in range(len(data.rows)) if sortable(i)), key=lambda i: data.rows[i][at],
                  reverse=direction == "desc")
    order = [*have, *(i for i in range(len(data.rows)) if not sortable(i))]
    moved = {name: [old[i] for i in order] for name in ("rows", "text", "tone", "share_text")
             if (old := getattr(data, name)) is not None}
    return data.model_copy(update=moved)


def _baseline_text(ctx: LoadedContext, sq: PlannedSubQuestion, now: datetime) -> str | None:
    """The dates that the first plan compares with; None: no comparison of two periods."""
    try:
        compare = b6_resolve.resolve_ir(sq.query_plans[0], ctx, now=now).compare
    except (b6_resolve.DeferredFeature, b6_resolve.ResolveError):
        return None
    if compare is None or compare.kind == "segments" or compare.previous is None:
        return None
    return fmt.period(compare.previous, policy.get_model(ctx.manifest).tenant.locale)


def pinned_block(ctx: LoadedContext, view: db_views.SavedView, ran: Ran, request: ViewRun,
                 now: datetime) -> BlockResult:
    status = status_of(ran.card)
    fixed = fixed_period(ran.sq.query_plans) and not ran.period_applied
    if status in ("no_access", "unavailable", "error"):
        return no_block(view.view_id, status, view.title, fixed_period=fixed)
    listed = view.kind
    found = _find(ran.card, listed, view.visual)
    plan = view.visual["plan"]
    if found is None:                                 # SAV-14: the table of the same plan, else unavailable
        if any(_plan_index(r.run_id) == plan and r.status not in ("ok", "empty") for r in ran.runs):
            return no_block(view.view_id, "error", view.title, fixed_period=fixed)
        listed, found = "tables", next((x for x in [*ran.card.tables, *ran.card.overflow_tables]
                                        if _plan_index(x.run_id) == plan), None)
    if found is None:
        if status == "empty":
            return no_block(view.view_id, "empty", view.title, fixed_period=fixed,
                            filters_not_used=ran.not_used, **ran.head)
        return no_block(view.view_id, "unavailable")
    data = found.data
    if request.sort is not None:
        data = ordered(data, request.sort.column, request.sort.direction)
        found = found.model_copy(update={"data": data})
    field = {"kpi_cards": "kpi", "charts": "chart", "tables": "table"}[listed]
    cut = bool(data and data.truncated) or bool(getattr(found, "truncated", False))
    head = dict(ran.head)
    before = _baseline_text(ctx, ran.sq, now)
    if before and "period_text" in head:
        head["period_text"] += card_view.SEPARATOR + card_view.COMPARED + before
    return BlockResult(view_id=view.view_id, title=found.title, subtitle="", status=status, **{field: found},
                       row_count=len(data.rows) if data else 0, truncated=cut, fixed_period=fixed,
                       filters_not_used=ran.not_used, **head)


# ================================================================ create (SAV-1)
def read_turn_of(deps, ctx: LoadedContext, turn_id: str):
    """The stored turn of this user that it may still see (CNV-9). Else 404, also for another user."""
    record = deps.conversations.read_turn(ctx, turn_id)
    if record is None or not deps.access.allowed(ctx, record.access):
        raise Refused(*NOT_FOUND)
    return record


def rerun_of(record, card_id: str) -> PlannedSubQuestion | None:
    stored = (record.plans.get(card_id) or {}).get("rerun")
    try:
        return None if stored is None else PlannedSubQuestion.model_validate(stored)
    except ValidationError:                           # stored by another version of the product
        return None


def create(deps, ctx: LoadedContext, *, turn_id: str, card_id: str, listed: str, index: int,
           chart_kind: str | None) -> tuple[str, str, bool]:
    """(view_id, title, fixed_period). The plan and the names of the visual are copied from the stored turn."""
    record = read_turn_of(deps, ctx, turn_id)
    card = next((c for c in record.response.get("answers", []) if c.get("sub_question_id") == card_id), None)
    if card is None:
        raise Refused(*NOT_FOUND)
    sq = rerun_of(record, card_id)
    if sq is None:
        raise Refused(422, "not_pinnable")
    visuals = card.get(listed) or []
    if not 0 <= index < len(visuals):
        raise Refused(*INVALID)
    visual = visuals[index]
    kinds = {visual.get("kind"), *(a.get("kind") for a in visual.get("alternatives") or [])}
    if chart_kind is not None and (listed != "charts" or chart_kind not in kinds):
        raise Refused(*INVALID)
    view = db_views.SavedView(
        view_id=uuid.uuid4().hex, title=visual.get("title") or NEUTRAL_TITLE, area=sq.query_plans[0].view,
        kind=listed, visual=identity(listed, visual, chart_kind), plan=sq.model_dump(mode="json"),
        question_part=sq.question_span, model_version=ctx.model_version)
    db_views.save(deps.store_connect, ctx, view)
    return view.view_id, view.title, fixed_period(sq.query_plans)


async def run_pinned(deps, ctx: LoadedContext, view: db_views.SavedView, request: ViewRun) -> BlockResult:
    try:
        sq = PlannedSubQuestion.model_validate(view.plan)
    except ValidationError:
        return no_block(view.view_id, "unavailable")
    ran = await run_card(deps, ctx, sq, request, now=deps.now())
    if isinstance(ran, str):
        return no_block(view.view_id, ran)
    return pinned_block(ctx, view, ran, request, deps.now())


# ================================================================ GET /values
async def values(deps, ctx: LoadedContext, area: str, dimension: str) -> tuple[str, list[str], bool]:
    """(label, the values that this user may see, cut). Only the ranking and the filter dimension of the page."""
    info = policy.get_model(ctx.manifest)
    if area not in policy.allowed_views(info, ctx.user):
        raise Refused(*NOT_FOUND)
    page = info.views[area].ext.page
    if page is None or dimension not in (page.ranking_dimension, page.filter_dimension) \
            or area not in filter_dimension(ctx, dimension):
        raise Refused(*INVALID)
    t = turn._start(quiet(deps), ctx, uuid.uuid4().hex, deps.now())
    res = await t.db(routes.distinct_values, ctx, DistinctValuesRequest(view=area, dimension=dimension), t.distinct)
    if res.card.status not in ("ok", "empty"):
        raise Refused(*INVALID)
    cut = res.run is not None and res.run.rows_meta.truncated
    found = [str(v) for v in (res.values or [])[:LIMITS.distinct_values_limit] if v is not None]
    return naming.display_name(info, dimension), found, cut
