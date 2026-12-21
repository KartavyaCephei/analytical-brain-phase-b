"""F4/F5 (the connection must be the admin one: the app role cannot write replay_runs or
publish_log, so the runtime cannot forge a "passed" replay): replay approved questions on model versions N and N+1 at the same `as_of_date`, then gate
the publish. The engine is injected (a `PlanRunner`); today's date is never an input, so an old
"last quarter" question gives the same answer on both versions (no false regression).
Retired and unapproved entries are skipped. A regression blocks the publish unless an override
(who, why) is logged. Results are compared by value; only hashes of results are stored."""
from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from psycopg.types.json import Jsonb

from phase_b.index.scope import scoped

REL_TOL = 1e-9
ABS_TOL = 1e-9


class PlanRunner(Protocol):
    def run(self, *, tenant_id: str, model_version: int, payload: dict,
            as_of_date: date) -> Any: ...


class PublishBlocked(Exception):
    pass


@dataclass(frozen=True)
class Override:
    actor: str
    reason: str


@dataclass
class ReplayRun:
    run_id: str
    status: str
    compared: int
    skipped: int
    regressions: list[dict] = field(default_factory=list)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b if isinstance(a, bool) and isinstance(b, bool) else False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def replay(conn, tenant_id: str, from_version: int, to_version: int, runner: PlanRunner, *,
           default_as_of: date, profile: str) -> ReplayRun:
    """F4. Each question runs at its stored `as_of_date`, else at `default_as_of` (a fixed run
    date given by the caller)."""
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT question_id, status, payload, as_of_date FROM phase_b.approved_questions "
            "WHERE tenant_id = %s ORDER BY question_id", (tenant_id,)).fetchall()
    compared, skipped, regressions = 0, 0, []
    try:
        for qid, status, payload, as_of in rows:
            if status != "active" or not payload.get("approved"):
                skipped += 1
                continue
            when = as_of or default_as_of
            old = runner.run(tenant_id=tenant_id, model_version=from_version, payload=payload,
                             as_of_date=when)
            new = runner.run(tenant_id=tenant_id, model_version=to_version, payload=payload,
                             as_of_date=when)
            compared += 1
            if not _same(old, new):
                regressions.append({"question_id": qid, "as_of_date": when.isoformat(),
                                    "from_hash": _digest(old), "to_hash": _digest(new)})
    except Exception as e:     # a failed replay must not leave an older "passed" run in force
        regressions.append({"error": type(e).__name__})
        _store(conn, tenant_id, from_version, to_version, default_as_of, profile,
               ReplayRun(f"run_{uuid.uuid4().hex[:12]}", "blocked", compared, skipped, regressions))
        raise
    run = ReplayRun(f"run_{uuid.uuid4().hex[:12]}", "blocked" if regressions else "passed",
                    compared, skipped, regressions)
    _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run)
    return run


def _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run) -> None:
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.replay_runs (tenant_id, run_id, from_version, to_version, "
            "as_of_date, profile, status, compared, skipped, regressions) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, run.run_id, from_version, to_version, default_as_of, profile, run.status,
             run.compared, run.skipped, Jsonb(run.regressions)))


def _log(conn, tenant_id, from_v, to_v, run_id, outcome, actor=None, reason=None) -> None:
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.publish_log (tenant_id, from_version, to_version, run_id, "
            "outcome, actor, reason) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, from_v, to_v, run_id, outcome, actor, reason))


def publish(conn, tenant_id: str, from_version: int, to_version: int,
            override: Override | None = None) -> str:
    """F5. Returns 'published' or 'overridden'. Raises PublishBlocked when the latest replay of
    this exact pair is missing or has a regression and no valid override is given.
    Step 7 (owner decision, 19 Dec 2026): the gate is bound to the STORED versions. Both versions
    must be loaded, and only a replay made after `to_version` was loaded counts. So a publish
    logged before a version exists can never make a later load current. An override cannot skip
    these checks; it only accepts a regression."""
    if override is not None and (not override.actor.strip() or not override.reason.strip()):
        raise ValueError("an override needs an actor and a reason")
    with scoped(conn, tenant_id):
        loaded = dict(conn.execute(
            "SELECT version, created_at FROM phase_b.model_versions WHERE tenant_id = %s AND "
            "version IN (%s, %s)", (tenant_id, from_version, to_version)).fetchall())
        row = None
        if from_version in loaded and to_version in loaded:
            row = conn.execute(
                "SELECT run_id, status FROM phase_b.replay_runs WHERE tenant_id = %s AND "
                "from_version = %s AND to_version = %s AND created_at >= %s "
                "ORDER BY created_at DESC, run_id DESC LIMIT 1",
                (tenant_id, from_version, to_version, loaded[to_version])).fetchone()
    if from_version not in loaded or to_version not in loaded:
        _log(conn, tenant_id, from_version, to_version, None, "blocked")
        raise PublishBlocked("a version of this pair is not loaded")
    if row is None:
        _log(conn, tenant_id, from_version, to_version, None, "blocked")
        raise PublishBlocked("no replay of this pair since the new version was loaded")
    run_id, status = row
    if status == "passed":
        _log(conn, tenant_id, from_version, to_version, run_id, "published")
        return "published"
    if override is None:
        _log(conn, tenant_id, from_version, to_version, run_id, "blocked")
        raise PublishBlocked("the replay found a regression")
    _log(conn, tenant_id, from_version, to_version, run_id, "overridden", override.actor.strip(),
         override.reason.strip())
    return "overridden"
