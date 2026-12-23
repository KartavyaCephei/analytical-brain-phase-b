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
from collections import Counter
from collections.abc import Iterable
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


class RunnerNotReady(PlanRunRefused):
    """The runner itself cannot start (a setting is missing): no question can run."""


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
    regressions: list[dict] = field(default_factory=list)     # why it is blocked: ids, codes and hashes, no values
    empty: int = 0                  # questions with no data on both versions: they prove nothing
    refused: int = 0                # questions that could not run


def _is_empty(result: Any) -> bool:
    """No rows, or only empty values (a total without data is one row with an empty value)."""
    return isinstance(result, dict) and "rows" in result and all(x is None for row in result["rows"] for x in row)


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
    A question that the runner refuses is recorded with its id and code, the others still run, and the run is blocked.
    A question with no data on both versions is counted apart (`empty`), not as compared.
    A replay that compared nothing is refused by default: it is stored as blocked.
    Only an explicit owner flag (`allow_empty=True`, with a non-empty reason AND actor) allows it;
    the run is stored as passed, with both. Only publish() flips the gate — replay() never writes "published"."""
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT question_id, status, payload, as_of_date, plan FROM phase_b.approved_questions "
            "WHERE tenant_id = %s ORDER BY question_id", (tenant_id,)).fetchall()
    run = ReplayRun(f"run_{uuid.uuid4().hex[:12]}", "blocked", 0, 0)
    question = None
    try:
        for question, status, payload, as_of, plan in rows:
            if status != "active" or not payload.get("approved"):
                run.skipped += 1
                continue
            when = as_of or default_as_of
            # PRN-8: only the runner gets the stored plan; without one it gets none (the real runner refuses that)
            payload = {k: v for k, v in payload.items() if k != "plan"} | ({} if plan is None else {"plan": plan})
            results = []
            try:
                for version in (from_version, to_version):
                    results.append(runner.run(tenant_id=tenant_id, model_version=version, payload=payload,
                                              as_of_date=when))
            except RunnerNotReady:
                raise
            except PlanRunRefused as e:
                run.refused += 1
                run.regressions.append({"question_id": question, "code": e.code, "version": version})
                continue
            old, new = results
            if _is_empty(old) and _is_empty(new):
                run.empty += 1
                continue
            run.compared += 1
            if not _same(old, new):
                run.regressions.append({"question_id": question, "as_of_date": when.isoformat(),
                                        "from_hash": _digest(old), "to_hash": _digest(new)})
    except Exception as e:     # a failed replay must not leave an older "passed" run in force
        run.regressions.append({"question_id": question, "error": type(e).__name__})
        _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run)
        raise
    allowed_by = (None, None)
    if not run.compared and not run.regressions:
        named = bool((reason or "").strip() and (actor or "").strip())
        if allow_empty and named:
            allowed_by = (actor.strip(), reason.strip())
        else:
            run.regressions.append({"reason": "allow_empty_requires_reason_and_actor" if allow_empty else
                                    "nothing_compared" if run.empty else "no_approved_questions"})
    if not run.regressions:
        run.status = "passed"
    _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run, *allowed_by)
    return run


def _store(conn, tenant_id, from_version, to_version, default_as_of, profile, run, actor=None, reason=None) -> None:
    """`actor`, `reason`: who allowed a replay that compared nothing, and why."""
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.replay_runs (tenant_id, run_id, from_version, to_version, "
            "as_of_date, profile, status, compared, skipped, empty, regressions, actor, reason) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, run.run_id, from_version, to_version, default_as_of, profile, run.status,
             run.compared, run.skipped, run.empty, Jsonb(run.regressions), actor, reason))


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
    reasons: list[str]


@dataclass(frozen=True)
class _Replayed:
    run_id: str
    passed: bool
    reasons: list[str]


@dataclass(frozen=True)
class Published:
    outcome: str                    # 'published' or 'overridden'
    accepted: list[str]             # what the override accepted, as text; ids and values are not in it


def _by_code(codes: Iterable[str]) -> str:
    return ", ".join(f"{code}: {n}" for code, n in sorted(Counter(codes).items()))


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
    not_run = {r["number_id"]: r["code"] for r in reversed(results)       # a number counts once, with its first code
               if r["status"] == "not_run" and r["number_id"] not in wrong}
    reasons = []
    if wrong:
        reasons.append("confirmed numbers: 1 number is wrong" if len(wrong) == 1 else
                       f"confirmed numbers: {len(wrong)} numbers are wrong")
    if not_run:
        reasons.append(f"confirmed numbers: {len(not_run)} number{'s' * (len(not_run) > 1)} could not run "
                       f"({_by_code(not_run.values())})")
    return _Checked(run_id, status == "passed", len(wrong), len(not_run), reasons)


def _why_blocked(regressions: list[dict]) -> list[str]:
    """The reasons of a blocked replay, with counts."""
    changed = sum("from_hash" in r for r in regressions)
    codes = [r["code"] for r in regressions if "code" in r]
    reasons = [f"replay: {r['reason']}" for r in regressions if "reason" in r]
    if changed:
        reasons.append("replay: 1 question gives another result" if changed == 1 else
                       f"replay: {changed} questions give another result")
    if codes:
        reasons.append(f"replay: {len(codes)} question{'s' * (len(codes) > 1)} could not run ({_by_code(codes)})")
    return reasons + [f"replay: it stopped ({r['error']})" for r in regressions if "error" in r]


def _replay_of(conn, tenant_id: str, from_version: int, to_version: int, loaded_at) -> _Replayed | None:
    """The latest replay of this exact pair since `to_version` was loaded."""
    row = conn.execute(
        "SELECT run_id, status, regressions FROM phase_b.replay_runs WHERE tenant_id = %s AND from_version = %s AND "
        "to_version = %s AND created_at >= %s ORDER BY created_at DESC, run_id DESC LIMIT 1",
        (tenant_id, from_version, to_version, loaded_at)).fetchone()
    return None if row is None else _Replayed(row[0], row[1] == "passed", _why_blocked(row[2]))


def publish(conn, tenant_id: str, from_version: int, to_version: int,
            override: Override | None = None) -> str:
    """`publish_report`, only its outcome: 'published' or 'overridden'."""
    return publish_report(conn, tenant_id, from_version, to_version, override).outcome


def publish_report(conn, tenant_id: str, from_version: int, to_version: int,
                   override: Override | None = None) -> Published:
    """F5 and PUG-3 to PUG-6. Raises PublishBlocked, with every reason, when the latest replay of
    this exact pair, or the latest check of the confirmed numbers on the new version, is missing or not passed and no
    valid override is given. `from_version` is the live version, and `to_version` is newer: else the replay compared
    with something that no user sees, or the version would be logged as published and never served.
    `from_version` 0: the tenant has no live version, so there is nothing to replay against.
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
        live = b1_load.served_version(conn, tenant_id) or 0
        missing: list[str] = []             # an override cannot replace it
        failed: list[str] = []              # an override accepts it
        if to_version not in loaded or not (first or from_version in loaded):
            missing.append("a version of this pair is not loaded")
        elif from_version != live:
            missing.append(f"version {live} is live: publish from that version" if live else
                           "no version is live: publish from 0")
        elif to_version <= live:
            missing.append(f"version {to_version} is not newer than the live version {live}")
        else:
            replayed = None if first else _replay_of(conn, tenant_id, from_version, to_version, loaded[to_version])
            checked = _check_of(conn, tenant_id, to_version, loaded[to_version])
            if not first and replayed is None:
                missing.append("no replay of this pair since the new version was loaded")
            if isinstance(checked, str):
                missing.append(checked)
                checked = None
            for run in (replayed, checked):
                if run is not None and not run.passed:
                    failed += run.reasons or ["a run did not pass"]
        if not missing and (override is not None or not failed):
            outcome = "overridden" if failed else "published"
            _log(conn, tenant_id, from_version, to_version, replayed and replayed.run_id, outcome,
                 override if failed else None, checked)
            return Published(outcome, failed)
        _log(conn, tenant_id, from_version, to_version, None, "blocked", checked=checked)
    raise PublishBlocked("; ".join(missing + failed))
