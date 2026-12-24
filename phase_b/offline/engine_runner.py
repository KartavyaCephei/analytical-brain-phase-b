"""The plan runner (spec 4b.1, PRN-1 to PRN-9): runs one stored plan on exactly one stored model version, with the
steps of a question (B6, B7, engine, gateway) and no AI. It fails closed: `PlanRunRefused` has a code, never a value.

    uv run python -m phase_b.cli replay ... --runner phase_b.offline.engine_runner:RUNNER

RUNNER reads PHASE_B_FABRIC_PREFIX and <prefix>_FABRIC_HOST / _DATABASE / _USER / _PASSWORD on its first run."""
from __future__ import annotations

import asyncio
import atexit
import dataclasses
import math
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from phase_b import config
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.run import RowsMeta
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.engine import capabilities
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.live_lookup import live_for
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.period_sides import split_compare, to_compare_rows
from phase_b.flow import b1_load, b6_resolve, b7_gates, b7_validate, dates, plan_build
from phase_b.flow.b10_shape import Shaper
from phase_b.flow.turn import _apply_values, _resolve_all, _total_columns, gateway_context
from phase_b.gateway.gateway import Gateway
from phase_b.index import policy, s2
from phase_b.offline.replay import PlanRunRefused, RunnerNotReady
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.fabric_runner import FabricReadOnlyRunner, fabric_settings

CHECK_USER = "plan_runner"           # the user id in the audit rows of a run
FABRIC_PREFIX_ENV = "PHASE_B_FABRIC_PREFIX"
_OK = ("ok", "empty")


class EngineRunner:
    """`offline.replay.PlanRunner`. `store_connect` opens an app-role connection; `role` names the check role."""

    def __init__(self, engine, store_connect, role: str | None = None):
        self._engine, self._store_connect, self._role = engine, store_connect, role

    def run(self, *, tenant_id: str, model_version: int, payload: dict, as_of_date: date) -> dict:
        stored = payload.get("plan")
        if not stored:
            raise PlanRunRefused("no_stored_plan")
        try:
            # a thread of its own: works with and without an event loop in the caller's thread
            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, self._run(tenant_id, model_version, stored, as_of_date)).result()
        except PlanRunRefused:
            raise
        except LoaderRefusal as e:
            raise PlanRunRefused(e.code) from None
        except Exception as e:      # noqa: BLE001 - the class only: the text could hold SQL, a value or a DSN
            raise PlanRunRefused(f"run_error:{type(e).__name__}") from None

    # ---- the version and the check user
    def _load(self, tenant_id: str, version: int) -> b1_load.LoadedContext:
        with closing(self._store_connect()) as conn, connect.tenant_scope(conn, tenant_id):
            row = conn.execute("SELECT manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
                               (tenant_id, version)).fetchone()
        if row is None:
            raise PlanRunRefused("version_not_loaded")
        manifest = row[0]
        user = UserContext(tenant_id=tenant_id, user_id=CHECK_USER, roles=[self._check_role(manifest)])
        user = user.model_copy(update={"policy_hash": b1_load.policy_hash(tenant_id, version, manifest, user)})
        return b1_load.LoadedContext(user=user, tenant_id=tenant_id, model_version=version, manifest=manifest,
                                     settings=b1_load._explicit_settings(manifest),
                                     allowed_views=policy.allowed_views(manifest, user), session_turns=[])

    def _check_role(self, manifest: dict) -> str:
        """PRN-5: a role that sees all rows of all areas, with no limit of any kind."""
        info = policy.get_model(manifest)
        limited = {g.role for g in info.tenant.row_grants}
        full = sorted(
            name for name, r in info.roles.items()
            if r.access_scope == "all_rows" and (r.allowed_views is None or set(info.views) <= set(r.allowed_views))
            and not (r.deny_rules or r.column_blocks or info.blocks[name] or r.column_masks or name in limited))
        if self._role is not None:
            full = [n for n in full if n == self._role]
        if not full:
            raise PlanRunRefused("no_full_access_role")
        return full[0]

    # ---- one run
    async def _run(self, tenant_id: str, version: int, stored: dict, as_of: date) -> dict:
        ctx = await asyncio.to_thread(self._load, tenant_id, version)
        try:
            sq = PlannedSubQuestion.model_validate(stored)
        except ValueError:
            raise PlanRunRefused("stored_plan_invalid") from None
        if sq.route != "data":
            raise PlanRunRefused("route_not_data")
        # the words of the question go nowhere: no check and no statement needs them
        sq = sq.model_copy(update={"question_span": ""})
        if plan_build.pending_baseline(sq):          # a question would ask; a check never guesses
            raise PlanRunRefused("compare_baseline_missing")
        if (tenant_id, version) not in self._engine._models:
            await asyncio.to_thread(self._engine.register, tenant_id, version, ctx.manifest)
        turn_id = uuid.uuid4().hex
        gctx = gateway_context(ctx, turn_id)         # no data freshness: the result cache is not used (PRN-4)

        # ---- the dates of the measures, before B6 (as in turn._data_card)
        split = dates.split(policy.get_model(ctx.manifest), ctx.user, sq)
        if isinstance(split, b7_gates.Refused):
            await asyncio.to_thread(self._validate, ctx, sq, turn_id)        # B7 first: its refusal wins
            raise PlanRunRefused(split.code)
        if len(split.query_plans) != len(sq.query_plans):       # the form of several plans is not decided yet
            raise PlanRunRefused("date_split_not_supported")
        sq = split

        # ---- B6: dates and defaults, then filter values (as in turn._data_card)
        try:
            resolved = [b6_resolve.resolve_ir(p, ctx, now=_noon(p, ctx, as_of)) for p in sq.query_plans]
        except b6_resolve.ResolveError as e:
            await asyncio.to_thread(self._validate, ctx, sq, turn_id)        # B7 first: its refusal wins
            raise PlanRunRefused(e.reason) from None
        live = live_for(self._engine)(ctx, gctx)

        def values() -> list:
            with closing(self._store_connect()) as conn:
                return _resolve_all(conn, live, _without_index_live(conn, ctx), [r.ir for r in resolved])

        try:
            found = await asyncio.to_thread(values)
        except s2.LookupFailed as e:                # not read: never "no value matches"
            await asyncio.to_thread(self._validate, ctx, sq.model_copy(update={"query_plans": [r.ir for r in resolved]}),
                                    turn_id)
            raise PlanRunRefused(e.code) from None
        outs = [_apply_values(r.ir, res) for r, res in zip(resolved, found)]
        irs = [o.ir if o.kind == "ok" else r.ir for o, r in zip(outs, resolved)]
        await asyncio.to_thread(self._validate, ctx, sq.model_copy(update={"query_plans": irs}), turn_id)
        # ---- a value is never changed or left out in silence
        for o in outs:
            if o.kind == "refused":
                raise PlanRunRefused(f"deferred_feature:value_resolution_{o.codes[0]}")
            if o.kind == "clarify":
                raise PlanRunRefused("value_ambiguous")
            if o.kind == "ok" and o.dropped:
                raise PlanRunRefused("value_no_match")
        empty = {i for i, o in enumerate(outs) if o.kind == "empty"}       # nothing matches: no statement, no rows

        # ---- engine and gateway (as in turn._run_plans). A limit of the question goes: with equal values at the cut its
        # rows are not fixed, so all rows are compared; only the row limit of the engine cuts, and that is refused
        irs = [ir.model_copy(update={"limit": None}) for ir in irs]
        cross = sq.combine.side_indices if sq.combine is not None else []
        tables = []
        if cross:
            tables.append(([], []) if empty else
                          await self._cross(ctx, gctx, irs, sq.combine, resolved[cross[0]].today))
        for i, ir in enumerate(irs):
            if i in cross:
                continue
            if i in empty:
                tables.append(([*ir.dimensions, *ir.measures], []))
            elif ir.compare is None:
                tables.append(await self._single(ctx, gctx, ir, resolved[i].today))
            else:
                tables.append(await self._compared(ctx, gctx, ir, resolved[i]))
        return _result(tables)

    def _validate(self, ctx, sq: PlannedSubQuestion, turn_id: str) -> None:
        """B7. Any result that is not ok stops the run, with the full code of B7."""
        with closing(self._store_connect()) as conn:
            vr = b7_validate.validate(conn, ctx, sq, turn_id=turn_id)
        if vr.status == "ok":
            return
        if (vr.detail or "").startswith("deferred_feature:"):
            raise PlanRunRefused(vr.detail)
        raise PlanRunRefused(vr.code or vr.status)

    async def _single(self, ctx, gctx, ir: IRv1, today: date) -> tuple[list[str], list]:
        res = await self._engine.run(ir, ctx.user, gctx, today=today)
        if res.status not in _OK:
            raise PlanRunRefused(res.error_code or res.status)
        if res.truncated:
            raise PlanRunRefused("result_truncated")
        # Top N of one view: the engine gives every row and B10 cuts. A share needs the other rows: all are kept.
        if ir.rank is None or "." not in ir.rank.by or ir.share is not None or not res.rows:
            return res.columns, res.rows
        rows, _ = Shaper._rank_cut(ir, [dict(zip(res.columns, r)) for r in res.rows],
                                   RowsMeta(row_count=len(res.rows), truncated=False, grand_total=None))
        columns = [c for c in res.columns if c in rows[0]] if rows else res.columns
        return columns, [tuple(r[c] for c in columns) for r in rows]

    async def _compared(self, ctx, gctx, ir: IRv1, resolved) -> tuple[list[str], list]:
        """A comparison inside one query plan, with the refusals of turn._compared."""
        code = capabilities.refusal(ir, None, ctx.manifest, self._engine.dialect)
        if ir.compare.kind == "segments" and ir.compare.filter_left == ir.compare.filter_right:
            code = code or capabilities.SINGLE_VIEW_COMPARE
        elif ir.compare.kind != "segments" and ir.time_grain \
                and None in (resolved.compare.current, resolved.compare.previous):
            code = code or "incompatible_grain"
        if code is not None:
            raise PlanRunRefused(code)
        sides, combine = split_compare(ir, resolved.compare)
        res = await self._joined(ctx, gctx, sides, combine, resolved.today, by_position=True,
                                 requested_grain=ir.time_grain)
        return to_compare_rows(res, ir)

    async def _cross(self, ctx, gctx, irs: list[IRv1], combine, today: date) -> tuple[list[str], list]:
        """Several sides, as turn._cross: the joined rows, or one row with the total of each side."""
        res = await self._joined(ctx, gctx, irs, combine, today)
        if res.case == 2:
            return res.columns, res.rows
        idx = combine.side_indices
        totals = tuple(res.side_totals.get(i, {}).get(m) for i in idx for m in irs[i].measures)
        return _total_columns(irs, idx), [totals]

    async def _joined(self, ctx, gctx, sides, combine, today: date, **how):
        res = await run_crossview(self._engine, sides, combine, ctx.user, gctx, today=today, card=True, **how)
        if res.truncated_sides:
            raise PlanRunRefused("result_truncated")
        if res.status not in _OK:
            raise PlanRunRefused(res.error_code or res.status)
        return res


def _without_index_live(conn, ctx: b1_load.LoadedContext) -> b1_load.LoadedContext:
    """The context for the value lookup. A version under check may have no value index: a dimension without indexed
    values is asked in the warehouse, so that a missing index never reads as "no value matches"."""
    with connect.tenant_scope(conn, ctx.tenant_id):
        indexed = {r[0] for r in conn.execute(
            "SELECT DISTINCT dimension_id FROM phase_b.value_index WHERE tenant_id = %s AND model_version = %s",
            (ctx.tenant_id, ctx.model_version))}
    info = policy.ModelInfo(ctx.manifest)          # a copy of its own: the shared one is not changed
    for member, ext in info.dim_ext.items():
        if member not in indexed:
            info.dim_ext[member] = ext.model_copy(update={"lookup_mode": "live"})
    return dataclasses.replace(ctx, manifest=info)


def _noon(ir: IRv1, ctx, as_of: date) -> datetime:
    """An instant that is `as_of` in the time zone of the area of `ir` (PRN-3)."""
    cal = b6_resolve.calendar_of(ctx.settings)
    view = policy.get_model(ctx.manifest).views.get(ir.view)
    if view is None:        # not in this version
        raise PlanRunRefused("no_matching_member")
    tz = b6_resolve.effective_timezone(view.ext.timezone, ctx.user.timezone, cal.timezone)
    return datetime.combine(as_of, time(12), ZoneInfo(tz))


# ---------------------------------------------------------------- the form of the result (PRN-7, PRN-7b)
def _value(x):
    if isinstance(x, Decimal):
        x = float(x)
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, datetime):             # a time bucket is a date
        return x.date().isoformat() if x.time() == time() else x.isoformat()
    return x.isoformat() if isinstance(x, date) else x


def _order(row: list) -> list:
    return [(x is None, isinstance(x, str), 0 if x is None else x) for x in row]


def _result(tables: list[tuple[list[str], list]]) -> dict:
    """Rows sorted by their values from the left, so by the split values first. Several query plans without `combine`:
    one result, each column name and each row starts with the number of its table."""
    if len(tables) == 1:
        columns, rows = tables[0]
        return {"columns": list(columns), "rows": sorted(([_value(x) for x in r] for r in rows), key=_order)}
    columns = [f"{n}:{c}" for n, (cols, _) in enumerate(tables) for c in cols]
    rows = [[n, *r] for n, (_, part) in enumerate(tables)
            for r in sorted(([_value(x) for x in row] for row in part), key=_order)]
    return {"columns": columns, "rows": rows}


# ---------------------------------------------------------------- command line (PRN-9)
class _FromSettings:
    """The runner of the command line: the warehouse wiring is built on the first run."""

    def __init__(self):
        self._runner: EngineRunner | None = None
        self._dbname = config.DEV_DB

    def use_store(self, dbname: str) -> None:
        """The store of the command (`--db`)."""
        self._dbname = dbname

    def run(self, *, tenant_id: str, model_version: int, payload: dict, as_of_date: date) -> dict:
        if self._runner is None:
            self._runner = self._build()
        return self._runner.run(tenant_id=tenant_id, model_version=model_version, payload=payload,
                                as_of_date=as_of_date)

    def _build(self) -> EngineRunner:
        prefix = os.environ.get(FABRIC_PREFIX_ENV)
        if not prefix:
            raise RunnerNotReady(f"setting_missing:{FABRIC_PREFIX_ENV}")
        if config.APP_PASSWORD is None:
            raise RunnerNotReady("setting_missing:PHASE_B_APP_PASSWORD")
        try:
            settings = fabric_settings(prefix)
        except LoaderRefusal as e:          # its detail holds setting names only
            names = [n for v in e.detail.values() for n in v]
            raise RunnerNotReady(f"{e.code}:{','.join(names)}") from None
        dbname = self._dbname
        store = lambda: connect.connect_app(dbname)           # noqa: E731
        warehouse = FabricReadOnlyRunner(settings, budget=sys.maxsize)    # the gateway caps each run
        try:
            proc = CubeProcess(engine="mssql").start()
        except Exception:       # noqa: BLE001 - its text holds the node log
            raise RunnerNotReady("cube_start_failed") from None
        atexit.register(warehouse.close)
        atexit.register(proc.stop)          # only the process that was started here
        return EngineRunner(CubeEngine(proc, Gateway(warehouse, store)), store)


RUNNER = _FromSettings()
