"""CubeEngine (B8): the Cube adapter.

compile: IR -> Cube query (translate) -> security context (rls.py: fails closed) -> POST /v1/sql through the ONE
choke point that sets cache=no-cache (client.py) -> the SEC-3 AST check on Cube's SQL (sql_checks.py) -> the
gateway's bind form (bind.py).
run: compile, then the gateway (SEC-12: Cube never runs a data query; every statement passes the gateway).

Event loops (step 4c, B1): the Gateway's B9 asyncio.Semaphore is bound to the first event loop that waits on it, so
one Gateway must never serve two loops. The engine keeps ONE Gateway PER EVENT LOOP (`LoopGateways`). Every per-loop
Gateway reuses the runner (one shared RunnerPool) and the store of the Gateway given to the engine; no pool is made
per loop. The map is per engine (not process-global): two engines on two warehouses never share a Gateway."""
from __future__ import annotations

import asyncio
import dataclasses
import re
import threading
import weakref
from collections.abc import Callable

import sqlglot

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.user import UserContext
from phase_b.engine import calculated_rules, capabilities, deferred, personal_rows, rls, semi_additive, unit_guard
from phase_b.engine.base import CompiledQuery, EngineResult, Status
from phase_b.engine.cube import translate
from phase_b.engine.cube.bind import gateway_form
from phase_b.engine.cube.client import CubeClient, CubeCompileError
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy
from phase_b.s1 import personal, value_meaning
from phase_b.s1.errors import LoaderRefusal

_DIALECT = {"postgres": "postgres", "mssql": "tsql"}


class EngineRefusal(Exception):
    """A query that must not run. `status` is the EngineResult status; `code` is stable."""

    def __init__(self, status: Status, code: str, detail: str | None = None, *, notice: str | None = None):
        super().__init__(f"{status}: {code} {detail or ''}".strip())
        self.status, self.code, self.detail, self.notice = status, code, detail, notice


class LoopGateways:
    """The engine's gateway: one Gateway per running event loop. `run` has the Gateway signature.

    `base` is a Gateway (its runner, store and clock are reused by the Gateway of every other loop; the first loop
    that asks gets `base` itself) or a factory that returns a new Gateway on the SHARED runner. Entries of closed loops
    are dropped on every call; that only forgets the Gateway object, the shared runner is never closed here."""

    def __init__(self, base: Gateway | Callable[[], Gateway]):
        if isinstance(base, Gateway):
            first: Gateway | None = base
            self._make = lambda: Gateway(base._runner, base._store_connect, now=base._now)
        elif callable(base):
            first, self._make = None, base
        else:
            raise TypeError("gateway must be a Gateway or a factory of Gateways")
        self._first = first
        self._lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Gateway] = weakref.WeakKeyDictionary()

    def current(self) -> Gateway:
        """The Gateway of the running loop (made once per loop)."""
        loop = asyncio.get_running_loop()
        with self._lock:
            for old in [lp for lp in list(self._by_loop.keys()) if lp.is_closed()]:
                self._by_loop.pop(old, None)       # its semaphore holds the loop: weak keys alone never free it
            gw = self._by_loop.get(loop)
            if gw is None:
                gw, self._first = (self._first, None) if self._first is not None else (self._make(), None)
                self._by_loop[loop] = gw
            return gw

    async def run(self, sql: str, params, ctx: GatewayContext, **kw):
        return await self.current().run(sql, params, ctx, **kw)


class CubeEngine:
    def __init__(self, process: CubeProcess, gateway: Gateway | Callable[[], Gateway]):
        self._proc = process
        self._gateway = LoopGateways(gateway)
        self.client = CubeClient(process)
        self.dialect = _DIALECT[process.engine]
        self._models: dict[tuple[str, int], dict] = {}

    # ---- models
    def register(self, tenant_id: str, model_version: int, manifest: dict) -> None:
        """Translate the published model and hand it to the Cube service for (tenant_id, model_version)."""
        info = policy.get_model(manifest)
        self._proc.register_model(tenant_id, model_version, translate.to_cube_model(manifest, self.dialect),
                                  info.tenant.calendar.week_start)
        self._models[(tenant_id, model_version)] = manifest

    def _manifest(self, ctx: GatewayContext, user: UserContext) -> dict:
        if not ctx.tenant_id or not user.tenant_id:
            raise EngineRefusal("policy_denied", "missing_tenant")
        if ctx.tenant_id != user.tenant_id:
            raise EngineRefusal("policy_denied", "tenant_mismatch")
        m = self._models.get((ctx.tenant_id, ctx.model_version))
        if m is None:
            raise EngineRefusal("error", "model_not_registered", f"{ctx.tenant_id}/{ctx.model_version}")
        return m

    # ---- compile
    def compile(self, ir: IRv1, user: UserContext, ctx: GatewayContext, *, slice_filters: bool = True,
                today=None, guard: unit_guard.GuardPlan | None = None) -> CompiledQuery:
        """`slice_filters=False` drops the IR's own filters only (SEC-9 unfiltered share denominator): the RLS
        predicate, the time range and the view's default filters stay. `guard`: its hidden columns are added to the
        query; `execute` checks and removes them."""
        manifest = self._manifest(ctx, user)
        code = deferred.single_view_code(ir, manifest, self.dialect)    # not built: refused before any Cube request
        if code is not None:
            raise EngineRefusal("not_covered", code)
        if ir.rank is not None and policy.get_model(manifest).kinds.get(ir.rank.by, "measure") != "measure":
            raise EngineRefusal("error", "rank_by_unknown", ir.rank.by)
        ir = _with_rank(ir)
        info = policy.get_model(manifest)
        rows = personal_rows.plan_of(personal.of(info._m), ir)
        if rows is not None and rows.masks and not ir.order_by:
            named = ir.time.time_dim if ir.time is not None else None
            ir = personal_rows.ordered(ir, named or (info.views[ir.view].ext.default_time_dim
                                                     if ir.view in info.views else None))
            rows = personal_rows.plan_of(personal.of(info._m), ir)
        if ir.rules:
            return self._compile_rule(ir, manifest, user, ctx, slice_filters, today, guard, rows)
        query = self._query(ir, manifest, user, slice_filters, today, guard)
        if rows is not None:
            query = {**query, "measures": [*query["measures"], *(f"{ir.view}.{m}" for m in rows.hidden_measures)]}
        try:
            prepared = semi_additive.prepare(ir, manifest, query, self.dialect)
        except semi_additive.SemiRefusal as e:
            raise EngineRefusal("error", e.code, e.detail) from None
        query, plan = prepared if prepared is not None else (query, None)
        cq = self._compile(query, ir.view, user, ctx, plan)
        return cq if guard is None and rows is None else dataclasses.replace(cq, guard=guard, personal=rows)

    def _query(self, ir: IRv1, manifest: dict, user: UserContext, slice_filters: bool, today,
               guard: unit_guard.GuardPlan | None, person: str | None = None) -> dict:
        """The Cube query of one IR, with the hidden columns of its guard."""
        try:
            query = translate.ir_to_cube_query(ir, manifest, today=today, slice_filters=slice_filters,
                                               timezone=user.timezone, dialect=self.dialect, person=person)
        except translate.SchemaDrift as e:
            raise EngineRefusal("schema_drift", e.code, e.member) from None
        except translate.TranslateError as e:
            not_covered = e.code in capabilities.PERSONAL_CODES or e.code == value_meaning.ORDER_CODE    # VAL-16
            raise EngineRefusal("not_covered" if not_covered else "error", e.code, e.member) from None
        if guard is not None:
            hidden = dict.fromkeys(f"{ir.view}.{unit_guard.view_name(g.dataset, g.column, p)}"
                                   for g in guard.columns for p in unit_guard.PARTS)
            query = {**query, "measures": [*query["measures"], *hidden]}
        return query

    def _compile_rule(self, ir: IRv1, manifest: dict, user: UserContext, ctx: GatewayContext, slice_filters: bool, today,
                      guard: unit_guard.GuardPlan | None, rows: personal_rows.RowPlan | None) -> CompiledQuery:
        """A question with a calculated rule: two Cube queries, each with the row rights, in one outer query. SEC-3 reads
        the final text. `cube_sql` stays empty: a caller that joins it would lose the rule."""
        try:
            plan = calculated_rules.prepare(ir, manifest, user, today=today, dialect=self.dialect, people=rows)
            masks = [f"{ir.view}.{personal_rows.mask_name(*d.split('.', 1))}"
                     for d, _, _ in (plan.people.masks if plan.people is not None else ())]
            parts = []
            for side, own_guard, keep in ((plan.rule_ir, plan.rule_guard, True), (plan.ask_ir, guard, slice_filters)):
                code = deferred.single_view_code(side, manifest, self.dialect)
                if code is not None:
                    raise EngineRefusal("not_covered", code)
                query = self._query(side, manifest, user, keep, today, own_guard, plan.person)
                if side is plan.ask_ir:
                    query = {**query, "measures": [*query["measures"], *masks]}
                parts.append(self._send({**query, "order": [], "limit": LIMITS.rule_inner_cap}, ir.view, user, ctx))
            text, params, cols, meta = calculated_rules.build(parts[0], parts[1], self.dialect, plan, guard)
        except calculated_rules.RuleRefusal as e:
            raise EngineRefusal(e.status, e.code, notice=e.text) from None
        sql, params = self._checked(text, params, ir.view, user, ctx)
        return CompiledQuery(sql, params, self.dialect, [ir.view], cols, rule=meta, guard=guard, personal=plan.people)

    def guard_plan(self, ir: IRv1, user: UserContext, ctx: GatewayContext) -> unit_guard.GuardPlan | None:
        """The currency / unit guard of one IR, or None when no selected measure has a guard column."""
        cols = unit_guard.columns_of(policy.get_model(self._manifest(ctx, user)), ir.measures)
        return unit_guard.GuardPlan(cols, unit_guard.needs_one_unit(ir)) if cols else None

    def compile_query(self, query: dict, view: str, user: UserContext, ctx: GatewayContext) -> CompiledQuery:
        """A Cube query on one view -> checked SQL. Used by the live lookup. A semi-additive measure is refused here:
        its SUM over snapshot dates is wrong, only `compile` (from an IR) builds the right query."""
        manifest = self._manifest(ctx, user)
        info = policy.get_model(manifest)
        semi = {translate.member_name(*m.split(".", 1)) for m in info._m.metric_ext
                if info._m.metric_ext[m].additivity == "semi_additive"}
        if any(x.split(".", 1)[-1] in semi for x in query.get("measures", [])):
            raise EngineRefusal("error", "semi_additive_needs_an_ir")
        people = personal.of(info._m)
        closed = {translate.member_name(*x.split(".", 1)) for x in (*info._m.fields, *info._m.metrics)
                  if people.protected(x) or people.counts(x) is not None}
        if any(x in closed or x.startswith(personal_rows.PREFIX + "__")
               for x in (str(m).split(".", 1)[-1] for m in _members(query))):
            raise EngineRefusal("not_covered", capabilities.NO_PERSONAL_FILTER)      # PRV-11: only an IR is protected
        return self._compile(query, view, user, ctx)

    def _compile(self, query: dict, view: str, user: UserContext, ctx: GatewayContext,
                 plan: semi_additive.Plan | None = None) -> CompiledQuery:
        compiled = self._send(query, view, user, ctx)
        text, params, meta = compiled.sql, compiled.params, None
        if plan is None:
            cols = _columns(compiled, self.dialect, view)
        else:
            try:
                text, cols, meta = semi_additive.build(compiled, self.dialect, plan)
                params = [*params, *(number for *_, number in plan.having)]
            except semi_additive.SemiRefusal as e:
                raise EngineRefusal("error", e.code, e.detail) from None
        sql, params = self._checked(text, params, view, user, ctx)
        return CompiledQuery(sql, params, self.dialect, [view], tuple(cols), compiled.sql, compiled.params, meta)

    def _send(self, query: dict, view: str, user: UserContext, ctx: GatewayContext):
        """Cube's SQL of one query, compiled with the row rights of the user."""
        try:
            sc = rls.security_context(self._manifest(ctx, user), user, [view], ctx.tenant_id, ctx.model_version)
        except rls.RlsRefusal as e:
            raise EngineRefusal("policy_denied", e.code) from None
        try:
            return self.client.sql(query, self._proc.token(sc))
        except CubeCompileError as e:
            status: Status = {"schema_drift": "schema_drift", "policy_denied": "policy_denied"}.get(e.code, "error")
            raise EngineRefusal(status, e.code, e.message) from None

    def _checked(self, text: str, params: list, view: str, user: UserContext, ctx: GatewayContext) -> tuple[str, list]:
        """SEC-3 on the SQL that will run; then the form of the gateway."""
        info = policy.get_model(self._manifest(ctx, user))
        try:
            policies = rls.view_policies(info, user, view, ctx.tenant_id)
        except rls.RlsRefusal as e:
            raise EngineRefusal("policy_denied", e.code) from None
        tables = {ds: ".".join(info._m.ds_ext[ds].ident.parts) for ds in policies}
        try:
            check_policy_sql(text, params, self.dialect, policies, tables)
        except SqlCheckRefusal as e:
            raise EngineRefusal("error", "sec3_check_failed", e.code) from None     # never run
        return gateway_form(text, params, self.dialect)

    # ---- run
    async def run(self, ir: IRv1, user: UserContext, ctx: GatewayContext, *, slice_filters: bool = True,
                  today=None) -> EngineResult:
        """Run one IR. A result is never cut silently (B2): the statement asks for ONE row more than may be returned
        (n = the IR limit, held to gateway_row_limit - 1, or gateway_row_limit - 1 without one); when that row comes
        back the result is cut to n rows and marked `truncated`. A measure that only ranks is a column of the result:
        B10 ranks by it and removes it."""
        n = _row_cap(None if ir.rank is not None else ir.limit)   # a rank: B10 cuts N with the rank mode, not here
        asked = _with_rank(ir)
        try:
            guard = self.guard_plan(asked, user, ctx)
            hidden = {} if guard is None else {"guard": guard}      # no guard column: the same call as before
            cq = await asyncio.to_thread(self.compile, ir.model_copy(update={"limit": n + 1}), user, ctx,
                                         slice_filters=slice_filters, today=today, **hidden)
        except EngineRefusal as e:
            return EngineResult([], [], e.status, e.code, notice=e.notice)
        res = await self.execute(cq, ctx)
        cut = res.status == "ok" and len(res.rows) > n
        if cut and ir.rank is not None and (ir.rank.partition_by or ir.time_grain or asked.measures != ir.measures):
            return dataclasses.replace(res, rows=[], columns=[], status="not_covered", error_code="rank_incomplete",
                                       row_units={}, guard_units={})        # MEA-8
        if guard is not None and guard.one_for_all and (cut or (ir.having and res.status in ("ok", "empty"))):
            # CUR-5: the rows that are cut away or that a group filter hides were compared too, so the same question
            # without the groups needs one unit (the time grain goes in a second step: a stock measure reads other
            # rows without it)
            grain = ir.time_grain if ir.dimensions or ir.having else None
            whole = await self.run(asked.model_copy(update={
                "dimensions": [], "time_grain": grain, "rank": None, "share": None, "having": [],
                "order_by": [(ir.measures[0], "desc")] if grain else [], "limit": None}),
                user, ctx, slice_filters=slice_filters, today=today)
            if whole.status not in ("ok", "empty"):
                return dataclasses.replace(whole, rows=[], columns=[])
        if cut:
            res = dataclasses.replace(res, rows=list(res.rows[:n]), truncated=True,
                                      row_units={m: u[:n] for m, u in res.row_units.items()})
        return res

    async def read(self, sql: str, ctx: GatewayContext):
        """One value of one statement of the product's own (no Cube query, no parameters), through the gateway."""
        res = await self._gateway.run(sql, [], ctx, use_cache=False)
        return res.rows[0][0] if res.rows else None

    async def execute(self, cq: CompiledQuery, ctx: GatewayContext) -> EngineResult:
        try:
            res = await (self._gateway.run(cq.sql, cq.params, ctx) if cq.personal is None
                         else self._gateway.run(cq.sql, cq.params, ctx, use_cache=False))         # PRV-19
        except (GatewayRefusal, LoaderRefusal) as e:
            return EngineResult([], list(cq.columns), "error", e.code, cq.sql, cq.params)
        rows, notes, columns = res.rows, [], list(cq.columns)
        if cq.rule is not None:                                 # first: its hidden columns are the last ones
            try:
                rows, notes = calculated_rules.read(cq.rule, rows)
            except calculated_rules.RuleRefusal as e:           # nothing of the result leaves
                return EngineResult([], [], e.status, e.code, res.executed_sql, cq.params, res.from_cache, notice=e.text)
        if cq.personal is not None:
            columns, rows = personal_rows.finish(cq.personal, columns, rows)
        if cq.semi is not None:
            k = cq.semi.tail
            seen = [r[-k] for r in rows if r[-k] is not None]
            if seen and max(seen) >= cq.semi.cap:           # Cube cut the inner rows: the picked rows could be wrong
                return EngineResult([], list(cq.columns), "error", "semi_additive_inner_truncated", cq.sql, cq.params)
            days = sorted({_iso(r[-1]) for r in rows if r[-1] is not None}) if cq.semi.notes_for else []
            notes = [f"{m}: latest snapshot {d}" for d in days for m in cq.semi.notes_for]
            for at, m in enumerate(cq.semi.days_for, 1 - k):
                used = {r[at] for r in rows if r[at]}
                if used:
                    counts = " to ".join(str(n) for n in sorted({min(used), max(used)}))
                    notes.append(f"{m}: average over {counts} snapshot days")
            rows = [tuple(r[:-k]) for r in rows]
        units, found = {}, {}
        if cq.guard is not None:                                # cached rows pass here too
            code, columns, rows, units, found = unit_guard.check_result(cq.guard, columns, rows)
            if code is not None:                                # nothing of the result leaves, not even its columns
                return EngineResult([], [], "not_covered", code, res.executed_sql, cq.params, res.from_cache)
        status: Status = "ok" if rows else "empty"
        return EngineResult(rows, columns, status, None, res.executed_sql, cq.params, res.from_cache, notes,
                            row_units=units, guard_units=found)


def _members(query: dict) -> list[str]:
    """Every member that a Cube query names."""
    out = [*query.get("measures", []), *query.get("dimensions", []), *(o[0] for o in query.get("order", []))]
    out += [t["dimension"] for t in query.get("timeDimensions", [])]
    todo = list(query.get("filters", []))
    while todo:
        f = todo.pop()
        out += [f["member"]] if "member" in f else []
        todo += [*f.get("or", []), *f.get("and", [])]
    return out


def _with_rank(ir: IRv1) -> IRv1:
    """A Top N reads its measure, also when it is not shown, and orders by it on EVERY path (the semi-additive outer
    query builds its ORDER BY from ir.order_by only): rank.by first, then the IR's own order on other members."""
    r = ir.rank
    if r is None or "." not in r.by:
        return ir
    rest = [(m, d) for m, d in ir.order_by if m != r.by]
    return ir.model_copy(update={"measures": list(dict.fromkeys([*ir.measures, r.by])),
                                 "order_by": [(r.by, r.direction), *rest]})


def _row_cap(limit: int | None) -> int:
    """The most rows a single-view run returns: the IR limit, held below the gateway row limit so that the one
    extra row asked for (truncation check) still fits under the gateway's own cap."""
    cap = LIMITS.gateway_row_limit - 1
    return cap if limit is None else min(limit, cap)


def _iso(d) -> str:
    return d.date().isoformat() if hasattr(d, "date") else d.isoformat()


def _columns(compiled, dialect: str, view: str) -> tuple[str, ...]:
    """IR member id of each output column of Cube's final SELECT, in order (aliasNameToMember maps the names)."""
    tree = sqlglot.parse_one(re.sub(r"\$\d+", "NULL", compiled.sql) if dialect == "postgres"
                             else re.sub(r"@_\d+", "NULL", compiled.sql), read=dialect)
    out = []
    for sel in tree.selects:
        member = compiled.alias_to_member.get(sel.alias_or_name, sel.alias_or_name)
        name = member.split(".", 2)[1] if member.startswith(view + ".") else member
        ds, _, field = name.partition("__")
        out.append(f"{ds}.{field}")
    return tuple(out)
