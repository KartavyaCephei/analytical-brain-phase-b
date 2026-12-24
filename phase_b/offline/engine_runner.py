"""The plan runner of the checks (spec 4b.1, PRN-1 to PRN-9): runs one stored plan on exactly one stored model version
with a check user that sees all rows. The run itself is flow/run_plan.py. It fails closed: `PlanRunRefused` has a code,
never a value.

    uv run python -m phase_b.cli replay ... --runner phase_b.offline.engine_runner:RUNNER

RUNNER reads PHASE_B_FABRIC_PREFIX and <prefix>_FABRIC_HOST / _DATABASE / _USER / _PASSWORD on its first run."""
from __future__ import annotations

import asyncio
import atexit
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date

from phase_b import config
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b1_load
from phase_b.flow.run_plan import PlanRun
from phase_b.gateway.gateway import Gateway
from phase_b.index import policy
from phase_b.offline.replay import PlanRunRefused, RunnerNotReady
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.fabric_runner import FabricReadOnlyRunner, fabric_settings

CHECK_USER = "plan_runner"           # the user id in the audit rows of a run
FABRIC_PREFIX_ENV = "PHASE_B_FABRIC_PREFIX"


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
        return await PlanRun(self._engine, self._store_connect).run(ctx, stored, as_of)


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
