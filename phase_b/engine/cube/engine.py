"""CubeEngine (B8): the Cube adapter.

compile: IR -> Cube query (translate) -> security context (rls.py: fails closed) -> POST /v1/sql through the ONE
choke point that sets cache=no-cache (client.py) -> the SEC-3 AST check on Cube's SQL (sql_checks.py) -> the
gateway's bind form (bind.py).
run: compile, then the gateway (SEC-12: Cube never runs a data query; every statement passes the gateway)."""
from __future__ import annotations

import asyncio
import re
import sqlglot

from phase_b.contracts.ir import IRv1
from phase_b.contracts.user import UserContext
from phase_b.engine import deferred, rls, semi_additive
from phase_b.engine.base import CompiledQuery, EngineResult, Status
from phase_b.engine.cube import translate
from phase_b.engine.cube.bind import gateway_form
from phase_b.engine.cube.client import CubeClient, CubeCompileError
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy
from phase_b.s1.errors import LoaderRefusal

_DIALECT = {"postgres": "postgres", "mssql": "tsql"}


class EngineRefusal(Exception):
    """A query that must not run. `status` is the EngineResult status; `code` is stable."""

    def __init__(self, status: Status, code: str, detail: str | None = None):
        super().__init__(f"{status}: {code} {detail or ''}".strip())
        self.status, self.code, self.detail = status, code, detail


class CubeEngine:
    def __init__(self, process: CubeProcess, gateway: Gateway):
        self._proc = process
        self._gateway = gateway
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
                today=None) -> CompiledQuery:
        """`slice_filters=False` drops the IR's own filters only (SEC-9 unfiltered share denominator): the RLS
        predicate, the time range and the view's default filters stay."""
        manifest = self._manifest(ctx, user)
        code = deferred.deferred_code(ir, manifest)            # not built: refused before any Cube request
        if code is not None:
            raise EngineRefusal("not_covered", code)
        try:
            query = translate.ir_to_cube_query(ir, manifest, today=today, slice_filters=slice_filters,
                                               timezone=user.timezone, dialect=self.dialect)
        except translate.SchemaDrift as e:
            raise EngineRefusal("schema_drift", e.code, e.member) from None
        except translate.TranslateError as e:
            raise EngineRefusal("error", e.code, e.member) from None
        try:
            prepared = semi_additive.prepare(ir, manifest, query, self.dialect)
        except semi_additive.SemiRefusal as e:
            raise EngineRefusal("error", e.code, e.detail) from None
        if prepared is not None:
            return self._compile(prepared[0], ir.view, user, ctx, prepared[1])
        return self._compile(query, ir.view, user, ctx)

    def compile_query(self, query: dict, view: str, user: UserContext, ctx: GatewayContext) -> CompiledQuery:
        """A Cube query on one view -> checked SQL. Used by the live lookup. A semi-additive measure is refused here:
        its SUM over snapshot dates is wrong, only `compile` (from an IR) builds the right query."""
        manifest = self._manifest(ctx, user)
        info = policy.get_model(manifest)
        semi = {translate.member_name(*m.split(".", 1)) for m in info._m.metric_ext
                if info._m.metric_ext[m].additivity == "semi_additive"}
        if any(x.split(".", 1)[-1] in semi for x in query.get("measures", [])):
            raise EngineRefusal("error", "semi_additive_needs_an_ir")
        return self._compile(query, view, user, ctx)

    def _compile(self, query: dict, view: str, user: UserContext, ctx: GatewayContext,
                 plan: semi_additive.Plan | None = None) -> CompiledQuery:
        manifest = self._manifest(ctx, user)
        try:
            sc = rls.security_context(manifest, user, [view], ctx.tenant_id, ctx.model_version)
            policies = rls.view_policies(manifest, user, view, ctx.tenant_id)
        except rls.RlsRefusal as e:
            raise EngineRefusal("policy_denied", e.code) from None
        try:
            compiled = self.client.sql(query, self._proc.token(sc))
        except CubeCompileError as e:
            status: Status = {"schema_drift": "schema_drift", "policy_denied": "policy_denied"}.get(e.code, "error")
            raise EngineRefusal(status, e.code, e.message) from None
        info = policy.get_model(manifest)
        tables = {ds: ".".join(info._m.ds_ext[ds].ident.parts) for ds in policies}
        text, meta = compiled.sql, None
        if plan is None:
            cols = _columns(compiled, self.dialect, view)
        else:
            try:
                text, cols, meta = semi_additive.build(compiled, self.dialect, plan)
            except semi_additive.SemiRefusal as e:
                raise EngineRefusal("error", e.code, e.detail) from None
        try:
            check_policy_sql(text, compiled.params, self.dialect, policies, tables)   # the SQL that will run
        except SqlCheckRefusal as e:
            raise EngineRefusal("error", "sec3_check_failed", e.code) from None     # never run
        sql, params = gateway_form(text, compiled.params, self.dialect)
        return CompiledQuery(sql, params, self.dialect, [view], tuple(cols), compiled.sql, compiled.params, meta)

    # ---- run
    async def run(self, ir: IRv1, user: UserContext, ctx: GatewayContext, *, slice_filters: bool = True,
                  today=None) -> EngineResult:
        try:
            cq = await asyncio.to_thread(self.compile, ir, user, ctx, slice_filters=slice_filters, today=today)
        except EngineRefusal as e:
            return EngineResult([], [], e.status, e.code)
        return await self.execute(cq, ctx)

    async def execute(self, cq: CompiledQuery, ctx: GatewayContext) -> EngineResult:
        try:
            res = await self._gateway.run(cq.sql, cq.params, ctx)
        except (GatewayRefusal, LoaderRefusal) as e:
            return EngineResult([], list(cq.columns), "error", e.code, cq.sql, cq.params)
        rows, notes = res.rows, []
        if cq.semi is not None:
            k = cq.semi.tail
            seen = [r[-k] for r in rows if r[-k] is not None]
            if seen and max(seen) >= cq.semi.cap:           # Cube cut the inner rows: the picked rows could be wrong
                return EngineResult([], list(cq.columns), "error", "semi_additive_inner_truncated", cq.sql, cq.params)
            days = sorted({_iso(r[-1]) for r in rows if r[-1] is not None}) if cq.semi.notes_for else []
            notes = [f"{m}: latest snapshot {d}" for d in days for m in cq.semi.notes_for]
            rows = [tuple(r[:-k]) for r in rows]
        status: Status = "ok" if rows else "empty"
        return EngineResult(rows, list(cq.columns), status, None, res.executed_sql, cq.params, res.from_cache, notes)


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
