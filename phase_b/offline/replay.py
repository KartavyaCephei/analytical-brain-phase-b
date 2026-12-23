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

from phase_b.flow import b1_load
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


def _log(conn, tenant_id, from_v, to_v, run_id, outcome, override=None, checked=None) -> None:
    """`checked`: the check run of the confirmed numbers; its counts say what a person accepted (PUG-5)."""
    run, wrong, not_run = (None, None, None) if checked is None else (checked.run_id, checked.wrong, checked.not_run)
    actor, reason = (None, None) if override is None else (override.actor.strip(), override.reason.strip())
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.publish_log (tenant_id, from_version, to_version, run_id, outcome, actor, reason, "
            "check_run_id, numbers_wrong, numbers_not_run) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, from_v, to_v, run_id, outcome, actor, reason, run, wrong, not_run))


@dataclass(frozen=True)
class _Checked:
    run_id: str
    passed: bool
    wrong: int
    not_run: int


def _check_of(conn, tenant_id: str, version: int, loaded_at) -> _Checked | str | None:
    """PUG-4: the latest check run of the confirmed numbers on this version. None: the tenant has no active number, so
    no run is needed. Text: why there is no run that counts; an override cannot replace it. A run counts when it is
    newer than the version and calculated exactly the numbers that are active now: times alone would accept a number
    that was stored while the check was running."""
    active = {r[0] for r in conn.execute(
        "SELECT number_id FROM phase_b.confirmed_numbers WHERE tenant_id = %s AND status = 'active'", (tenant_id,))}
    if not active:
        return None
    row = conn.execute(
        "SELECT run_id, status, number_ids, results FROM phase_b.confirmed_runs WHERE tenant_id = %s AND "
        "model_version = %s AND created_at >= %s ORDER BY created_at DESC, run_id DESC LIMIT 1",
        (tenant_id, version, loaded_at)).fetchone()
    if row is None:
        return "no check of the confirmed numbers since the new version was loaded"
    run_id, status, calculated, results = row
    if set(calculated) != active:
        return "the confirmed numbers changed after the last check: run it again"
    wrong = {r["number_id"] for r in results if r["status"] == "wrong"}
    not_run = {r["number_id"] for r in results if r["status"] == "not_run"} - wrong
    return _Checked(run_id, status == "passed", len(wrong), len(not_run))


def _replay_of(conn, tenant_id: str, from_version: int, to_version: int, loaded_at) -> tuple[str, bool] | None:
    """The latest replay of this exact pair since `to_version` was loaded: (run id, passed)."""
    row = conn.execute(
        "SELECT run_id, status FROM phase_b.replay_runs WHERE tenant_id = %s AND from_version = %s AND "
        "to_version = %s AND created_at >= %s ORDER BY created_at DESC, run_id DESC LIMIT 1",
        (tenant_id, from_version, to_version, loaded_at)).fetchone()
    return None if row is None else (row[0], row[1] == "passed")


def publish(conn, tenant_id: str, from_version: int, to_version: int,
            override: Override | None = None) -> str:
    """F5 and PUG-3 to PUG-6. Returns 'published' or 'overridden'. Raises PublishBlocked when the latest replay of
    this exact pair, or the latest check of the confirmed numbers on the new version, is missing or not passed and no
    valid override is given. `from_version` 0: the tenant has no live version, so there is nothing to replay against.
    Step 7 (owner decision, 19 Dec 2026): the gate is bound to the STORED versions. Both versions
    must be loaded, and only a run made after `to_version` was loaded counts. So a publish
    logged before a version exists can never make a later load current. An override cannot skip
    these checks; it only accepts a regression or a number that is wrong or could not run.
    The check and the flip run in one transaction with a row lock on the versions of the tenant, so two
    concurrent publishes cannot both flip the gate."""
    if override is not None and (not override.actor.strip() or not override.reason.strip()):
        raise ValueError("an override needs an actor and a reason")
    with scoped(conn, tenant_id):
        loaded = dict(conn.execute(        # locked: one publish at a time per tenant
            "SELECT version, created_at FROM phase_b.model_versions WHERE tenant_id = %s ORDER BY version FOR UPDATE",
            (tenant_id,)).fetchall())
        first, replayed, checked = from_version == 0, None, None
        blocked: str | None = None
        if to_version not in loaded or not (first or from_version in loaded):
            blocked = "a version of this pair is not loaded"
        elif first and b1_load.served_version(conn, tenant_id) is not None:
            blocked = "a version is live: publish from that version"
        elif conn.execute(
                "SELECT 1 FROM phase_b.publish_log WHERE tenant_id = %s AND to_version = %s "
                "AND outcome IN ('published', 'overridden') LIMIT 1", (tenant_id, to_version)).fetchone():
            blocked = f"version {to_version} is already current"
        else:
            replayed = None if first else _replay_of(conn, tenant_id, from_version, to_version, loaded[to_version])
            checked = _check_of(conn, tenant_id, to_version, loaded[to_version])
            if not first and replayed is None:
                blocked = "no replay of this pair since the new version was loaded"
            elif isinstance(checked, str):
                blocked, checked = checked, None
            elif override is None and replayed is not None and not replayed[1]:
                blocked = "the replay found a regression"
            elif override is None and checked is not None and not checked.passed:
                blocked = f"confirmed numbers: {checked.wrong} wrong, {checked.not_run} could not run"
        if blocked is None:
            passed = (replayed is None or replayed[1]) and (checked is None or checked.passed)
            outcome = "published" if passed else "overridden"
            _log(conn, tenant_id, from_version, to_version, replayed and replayed[0], outcome,
                 None if passed else override, checked)
            return outcome
        _log(conn, tenant_id, from_version, to_version, None, "blocked", checked=checked)
    raise PublishBlocked(blocked)
