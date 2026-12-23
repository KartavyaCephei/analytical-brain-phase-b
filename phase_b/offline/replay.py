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


class PlanRunRefused(Exception):
    """A runner did not run a plan. It has a code, never a value."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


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
           default_as_of: date, profile: str, allow_empty: bool = False,
           reason: str | None = None, actor: str | None = None) -> ReplayRun:
    """F4. Each question runs at its stored `as_of_date`, else at `default_as_of` (a fixed run
    date given by the caller).
    A replay with no approved questions is refused by default: it is stored as blocked.
    Only an explicit owner flag (`allow_empty=True`, with a non-empty reason AND actor) allows it;
    the run is stored as passed. Only publish() flips the gate — replay() never writes "published"."""
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT question_id, status, payload, as_of_date, plan FROM phase_b.approved_questions "
            "WHERE tenant_id = %s ORDER BY question_id", (tenant_id,)).fetchall()
        loaded = dict(conn.execute(
            "SELECT version, created_at FROM phase_b.model_versions WHERE tenant_id = %s AND "
            "version IN (%s, %s)", (tenant_id, from_version, to_version)).fetchall())
    approved = [r for r in rows if r[1] == "active" and r[2].get("approved")]
    versions_loaded = from_version in loaded and to_version in loaded
    if not approved and not allow_empty:
        run = ReplayRun(f"run_{uuid.uuid4().hex[:12]}", "blocked", 0, len(rows),
                        [{"reason": "no_approved_questions"}])
        _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run)
        return run
    if not approved and allow_empty:
        if not reason or not reason.strip() or not actor or not actor.strip():
            run = ReplayRun(f"run_{uuid.uuid4().hex[:12]}", "blocked", 0, len(rows),
                            [{"reason": "allow_empty_requires_reason_and_actor"}])
            _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run)
            return run
    compared, skipped, regressions = 0, 0, []
    try:
        for qid, status, payload, as_of, plan in rows:
            if status != "active" or not payload.get("approved"):
                skipped += 1
                continue
            when = as_of or default_as_of
            # PRN-8: only the runner gets the stored plan; without one it gets none (the real runner refuses that)
            payload = {k: v for k, v in payload.items() if k != "plan"} | ({} if plan is None else {"plan": plan})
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
    these checks; it only accepts a regression.
    The check and the flip run in one transaction with a row lock on the version row, so two
    concurrent publishes of the same pair cannot both flip the gate."""
    if override is not None and (not override.actor.strip() or not override.reason.strip()):
        raise ValueError("an override needs an actor and a reason")
    blocked_reason: str | None = None
    with scoped(conn, tenant_id):
        # Row lock on the version row: one publish at a time per (tenant, to_version).
        conn.execute(
            "SELECT version FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s "
            "FOR UPDATE", (tenant_id, to_version)).fetchone()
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
            blocked_reason = "a version of this pair is not loaded"
        elif row is None:
            blocked_reason = "no replay of this pair since the new version was loaded"
        else:
            already = conn.execute(
                "SELECT 1 FROM phase_b.publish_log WHERE tenant_id = %s AND to_version = %s "
                "AND outcome IN ('published', 'overridden') LIMIT 1",
                (tenant_id, to_version)).fetchone()
            if already is not None:
                blocked_reason = f"version {to_version} is already current"
            else:
                run_id, status = row
                if status == "passed":
                    _log(conn, tenant_id, from_version, to_version, run_id, "published")
                    return "published"
                if override is None:
                    blocked_reason = "the replay found a regression"
                else:
                    _log(conn, tenant_id, from_version, to_version, run_id, "overridden",
                         override.actor.strip(), override.reason.strip())
                    return "overridden"
        _log(conn, tenant_id, from_version, to_version, None, "blocked")
    if blocked_reason is not None:
        raise PublishBlocked(blocked_reason)
    raise PublishBlocked("the replay found a regression")
