"""Publish an immutable S1 version (spec 4.6, step 1)."""
from __future__ import annotations

from dataclasses import asdict

from psycopg.types.json import Jsonb

from phase_b.db import connect
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import LoadReport


def publish(app_conn, tenant_id: str, report: LoadReport) -> int:
    """Write the next version for `tenant_id`; return it. A published version is never updated
    (the runtime role has no UPDATE or DELETE on the table: migration 002). The load report,
    including `skipped_unverified` items, is stored in the manifest under `_load_report`.
    A report with blockers is refused before anything is written (PUB-1): the live version keeps serving."""
    if report.blockers:
        raise LoaderRefusal("publish_blocked", {"blockers": [asdict(b) for b in report.blockers]})
    manifest = {**report.model, "_load_report": [asdict(i) for i in report.items]}
    with connect.tenant_scope(app_conn, tenant_id):
        # one publisher per tenant at a time: no two versions can get the same number
        app_conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (tenant_id,))
        version = app_conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM phase_b.model_versions "
            "WHERE tenant_id = %s", (tenant_id,)
        ).fetchone()[0]
        app_conn.execute(
            "INSERT INTO phase_b.model_versions (tenant_id, version, manifest) VALUES (%s, %s, %s)",
            (tenant_id, version, Jsonb(manifest)),
        )
    return version
