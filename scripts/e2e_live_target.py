"""E2E target for the live question flow (v1 lane).

    PHASE_B_E2E_TARGET=scripts.e2e_live_target:external_worlds

The target builds the live Fabric worlds that Developer 4's e2e hook hands to the
:mod:`tests.test_e2e_live_flow` harness, exactly as the live UI demo launcher does:

  Fabric reader DSN (<PHASE_B_FABRIC_PREFIX>_FABRIC_* env vars, phase_b.s1.fabric_runner.fabric_settings) -> Fabric runner -> Gateway
  -> CubeEngine (mssql/Fabric dialect) with the published model registered

The returned worlds carry the attributes the 4c worlds have (name, tenant, role, eng);
the harness mints the admin token and posts /ask / /clarify through
:mod:`phase_b.api.serve` build_app with the real LLM adapter.

The tenant id comes from PHASE_B_E2E_TENANT, never hard-coded. No client words appear
in code; client facts live only in tenants/, logs/, exports/.

Run nothing live: this module is imported and its `external_worlds` called only when
PHASE_B_E2E_TARGET is set and the Fabric warehouse + Cube server are reachable.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

from phase_b.s1.fabric_runner import fabric_settings
from phase_b import config
from phase_b.db import connect
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.gateway.gateway import Gateway

LLM_ADAPTER = "claude-sdk-test"


class FabricRunner:
    """Read-only runner for the Fabric warehouse (T-SQL dialect) through pyodbc.

    Implements the gateway's runner interface (`dialect`, `run_described`, `close`) so the
    Gateway routes warehouse statements through it. One connection per statement; read-only.
    """
    dialect = "tsql"

    def __init__(self, dsn: str, budget: int = 100_000,
                 timeout_seconds: int | None = None):
        self._dsn = dsn
        self.budget = budget
        self.timeout_seconds = timeout_seconds or config.LIMITS.per_query_timeout_seconds
        self.statements = 0
        self.log: list[str] = []

    def _connect(self):
        import pyodbc
        return pyodbc.connect(self._dsn, timeout=self.timeout_seconds)

    def run_described(self, sql: str, params: tuple | list | None = None, *,
                      budget: int | None = None, timeout_seconds: int | None = None):
        """Execute one SELECT; return (rows, columns). Used by the Gateway (preferred over
        `run` when present)."""
        effective = self.budget if budget is None else min(self.budget, budget)
        if self.statements >= effective:
            raise RuntimeError("loader_budget_exceeded")
        timeout = self.timeout_seconds if timeout_seconds is None \
            else min(self.timeout_seconds, timeout_seconds)
        self.statements += 1
        self.log.append(sql)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(sql, params or ())
            description = cur.description
            columns = [str(d[0]) for d in description] if description else []
            rows = [tuple(r) for r in cur.fetchall()] if description else []
            return rows, columns
        finally:
            conn.close()

    def close(self) -> None:
        pass  # one connection per statement; nothing to close


def _fabric_dsn() -> str:
    """The Fabric reader DSN from `<PHASE_B_FABRIC_PREFIX>_FABRIC_*` (the shared, client-neutral reader of
    phase_b.s1.fabric_runner). Reads names only; prints nothing; fails closed when a variable is missing."""
    s = fabric_settings(os.environ["PHASE_B_FABRIC_PREFIX"])
    return (
        f"Driver={{ODBC Driver 18 for SQL Server}};"
        f"Server=tcp:{s.host},1433;Database={s.database};Uid={s.user};Pwd={s.password};"
        f"Encrypt=yes;TrustServerCertificate=yes;Connection Timeout=30"
    )


def _current_model_version(pb_db: str, tenant_id: str) -> int:
    """The gated current model version for the tenant (the one B1 serves)."""
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, tenant_id):
            # the same rule as B1 (b1_load.load): the latest version that passed the publish gate, or the
            # tenant's first version; never a loaded version that did not pass
            row = conn.execute(
                "SELECT mv.version FROM phase_b.model_versions mv "
                "WHERE mv.tenant_id = %s AND (mv.version = (SELECT min(version) FROM "
                "phase_b.model_versions WHERE tenant_id = mv.tenant_id) OR EXISTS (SELECT 1 FROM "
                "phase_b.publish_log pl WHERE pl.tenant_id = mv.tenant_id AND pl.to_version = "
                "mv.version AND pl.outcome IN ('published', 'overridden'))) "
                "ORDER BY mv.version DESC LIMIT 1", (tenant_id,)).fetchone()
    finally:
        conn.close()
    version = row[0] if row else None
    if version is None:
        raise RuntimeError(f"no published model version for tenant {tenant_id!r}")
    return int(version)


def _manifest_for(pb_db: str, tenant_id: str, version: int) -> dict:
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, tenant_id):
            row = conn.execute(
                "SELECT manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
                (tenant_id, version)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise RuntimeError(
            f"no model manifest for tenant {tenant_id!r} version {version}")
    return row[0]


def _meta_from_manifest(manifest: dict) -> dict:
    """Read-only facts of the published model (view / measure / fact table) for the world's
    fx namespace. No client wording beyond what the tenant's own manifest already declares."""
    ext = {}
    for e in manifest.get("nonportable_extensions") or []:
        if e.get("vendor_name") == "CEPHEI":
            ext = e.get("data") or {}
            break
    views = ext.get("views") or []
    first_view = views[0] if views else {}
    measures = first_view.get("measures") or []
    datasets = ext.get("datasets") or []
    first_ds = datasets[0] if datasets else {}
    fact_table = (first_ds.get("source") or {}).get("identifier")
    fact_table = ".".join(fact_table) if fact_table else None
    measure = measures[0] if measures else None
    return {"fact": fact_table, "measure": measure}


def _world(pb_db: str, keys, tenant_id: str, role: str, name: str,
           manifest: dict, version: int, proc) -> SimpleNamespace:
    """Build one external world: CubeEngine on the Fabric reader with the published model."""
    engine = CubeEngine(proc, Gateway(FabricRunner(_fabric_dsn()),
                                      lambda: connect.connect_app(pb_db)))
    engine.register(tenant_id, version, manifest)
    fx = SimpleNamespace(
        name=name, meta=_meta_from_manifest(manifest),
        model=None, dsn=None)
    return SimpleNamespace(
        name=name, tenant=tenant_id, role=role, eng=engine, fx=fx, proc=proc,
        version=version)


def external_worlds(pb_db: str, keys) -> dict | None:
    """Developer 4's e2e target hook (tests/e2e_target.py).

    Returns {"main": world, "second": world|None} where each world has the attributes the
    4c worlds have (name, tenant, role, eng). Returns None when no external target is
    configured (the harness then builds the synthetic worlds).

    PHASE_B_E2E_TENANT names the tenant whose published model is served (never hard-coded).
    """
    tenant_id = os.environ.get("PHASE_B_E2E_TENANT")
    if not tenant_id:
        return None
    role = os.environ.get("PHASE_B_E2E_ROLE") or "role_all"

    version = _current_model_version(pb_db, tenant_id)
    manifest = _manifest_for(pb_db, tenant_id, version)

    proc = CubeProcess(_fabric_dsn(), engine="mssql").start()
    main = _world(pb_db, keys, tenant_id, role, "main", manifest, version, proc)
    return {"main": main, "second": None}
