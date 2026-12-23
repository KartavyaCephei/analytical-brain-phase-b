"""Thin admin CLI for the offline loop and tenant deletion (plan Step 6).

    uv run python -m phase_b.cli approve|retire --tenant T --question Q
    uv run python -m phase_b.cli replay --tenant T --from N --to M --profile P --as-of YYYY-MM-DD
                                       --runner module:attr [--allow-empty --reason R]
    uv run python -m phase_b.cli publish --tenant T --from N --to M [--override --reason R]  (actor = OS login user)
    uv run python -m phase_b.cli delete-tenant --tenant T --confirm T
    uv run python -m phase_b.cli confirm-add --tenant T --file F
    uv run python -m phase_b.cli confirm-retire --tenant T --number I
    uv run python -m phase_b.cli confirm-check --tenant T --version N --runner module:attr --out F
    uv run python -m phase_b.cli load-data-problems --tenant T --file F   (replaces the whole list of the client)

approve and retire use the RLS-bound app role (tenant scope). replay, publish and delete-tenant use
the admin DSN (STORE_DSN), as do the confirm-* commands: the publish gate
tables must not be writable by the runtime role.
`replay` and `confirm-check` need an engine: `--runner module:attr` names an object with
`run(tenant_id=, model_version=, payload=, as_of_date=)`; the one of the product is
`phase_b.offline.engine_runner:RUNNER`.
`replay --allow-empty --reason R`: a replay that compared nothing (no approved question, or no data on both versions)
passes; the login user and the reason are stored.
Exit codes: 0 done, 2 refused or bad input, 3 blocked by a regression or a wrong confirmed number. Output holds no
client value: the confirmed values and the found ones go only to the report file of `confirm-check --out`. Inside the
repository, or another clone or worktree of it, --file and --out may only be in tenants/, logs/ or exports/; inside any
other repository they are refused.
"""
from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

import psycopg

from phase_b import config
from phase_b.admin import delete_tenant as dt
from phase_b.db import connect, migrate
from phase_b.flow import b1_load
from phase_b.index.scope import scoped
from phase_b.offline import candidate, confirmed, data_problems, replay

OK, REFUSED, BLOCKED = 0, 2, 3
REPO = Path(__file__).resolve().parents[1]
CLIENT_FOLDERS = ("tenants", "logs", "exports")          # git-ignored
NO_NUMBERS = "no confirmed numbers: nothing was checked"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="phase_b.cli")
    p.add_argument("--db", default=config.DEV_DB, help="database name")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("approve", "retire"):
        s = sub.add_parser(name)
        s.add_argument("--tenant", required=True)
        s.add_argument("--question", required=True)
    s = sub.add_parser("replay")
    s.add_argument("--tenant", required=True)
    s.add_argument("--from", dest="from_v", type=int, required=True)
    s.add_argument("--to", dest="to_v", type=int, required=True)
    s.add_argument("--profile", required=True)
    s.add_argument("--as-of", required=True, help="run date for questions with no stored date")
    s.add_argument("--runner", help="module:attr of the plan runner")
    s.add_argument("--allow-empty", action="store_true", help="let a replay that compared nothing pass; needs --reason")
    s.add_argument("--reason")
    s = sub.add_parser("publish")
    s.add_argument("--tenant", required=True)
    s.add_argument("--from", dest="from_v", type=int, required=True)
    s.add_argument("--to", dest="to_v", type=int, required=True)
    s.add_argument("--override", action="store_true")
    s.add_argument("--reason")
    s = sub.add_parser("load-data-problems")
    s.add_argument("--tenant", required=True)
    s.add_argument("--file", required=True)
    s = sub.add_parser("delete-tenant")
    s.add_argument("--tenant", required=True)
    s.add_argument("--confirm", required=True, help="repeat the tenant id to confirm")
    s = sub.add_parser("confirm-add")
    s.add_argument("--tenant", required=True)
    s.add_argument("--file", required=True, help="YAML or JSON list of confirmed numbers")
    s = sub.add_parser("confirm-retire")
    s.add_argument("--tenant", required=True)
    s.add_argument("--number", required=True)
    s = sub.add_parser("confirm-check")
    s.add_argument("--tenant", required=True)
    s.add_argument("--version", type=int, required=True)
    s.add_argument("--runner", help="module:attr of the plan runner")
    s.add_argument("--out", required=True, help="file of the full report (holds client values)")
    return p


def _load_runner(spec: str):
    mod, _, attr = spec.partition(":")
    return getattr(importlib.import_module(mod), attr)


def _client_path(text: str) -> Path:
    """CNF-9: the real path (links and `..` resolved). Inside this project only in a client folder: in this folder, and in
    every other clone or worktree of it. Inside another repository never: nobody knows what is ignored there. The nearest
    repository above the path counts. The folders are compared as files, not as text, so another spelling of the
    repository is the repository too. Git is not called: a clone has a folder `.git`, a worktree a file."""
    path = Path(os.path.realpath(text))
    for parent in path.parents:
        here = parent.exists() and os.path.samefile(parent, REPO)
        if here or (parent / ".git").exists():
            parts = path.relative_to(parent).parts
            ours = here or (parent / "phase_b" / "cli.py").is_file()
            if not ours or len(parts) < 2 or os.path.normcase(parts[0]) not in CLIENT_FOLDERS:
                raise confirmed.ConfirmedRefused("path_not_in_a_client_folder")
            break
    return path


def _print_replay(run: replay.ReplayRun) -> None:
    changed = [r["question_id"] for r in run.regressions if "from_hash" in r]
    print(f"replay {run.run_id}: {run.status}, compared {run.compared}, skipped {run.skipped}, "
          f"empty on both sides {run.empty}, could not run {run.refused}, regressions {len(changed)}")
    for question in changed:
        print(f"{question} another result")
    for r in run.regressions:
        if "code" in r:
            print(f"{r['question_id']} {r['code']} (version {r['version']})")
        elif "reason" in r:
            print(r["reason"])


def _confirm_add(conn, tenant: str, path: Path) -> None:
    try:
        numbers = confirmed.read_records(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError):
        raise confirmed.ConfirmedRefused("file_not_readable") from None
    try:
        with scoped(conn, tenant):                  # one transaction: all records or none
            ids = [confirmed.store(conn, tenant, n) for n in numbers]
    except psycopg.Error as e:                      # its text can quote a record
        raise confirmed.ConfirmedRefused(f"store_failed:{type(e).__name__}") from None
    for number_id in ids:
        print(f"stored {number_id}")
    print(f"{len(ids)} confirmed numbers stored")
    with scoped(conn, tenant):
        live = b1_load.served_version(conn, tenant)
        checked = live is None or conn.execute(
            "SELECT 1 FROM phase_b.confirmed_runs WHERE tenant_id = %s AND model_version = %s "
            "AND status <> 'nothing_checked' LIMIT 1",
            (tenant, live)).fetchone() is not None
    if not checked:
        print(f"version {live} is live and was never checked. Check it: uv run python -m phase_b.cli confirm-check "
              f"--tenant {tenant} --version {live} --runner phase_b.offline.engine_runner:RUNNER "
              f"--out logs/confirm_check_v{live}.json")


def _confirm_check(conn, tenant: str, version: int, runner, out: Path) -> int:
    run = confirmed.check(conn, tenant, version, runner)
    report = {"tenant": tenant, "version": version, "run_id": run.run_id, "status": run.status,
              "results": [asdict(r) for r in run.results]}
    try:
        out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    except OSError:
        raise confirmed.ConfirmedRefused("report_not_written", f"check {run.run_id} is stored, ") from None
    if run.status == "nothing_checked":
        print(NO_NUMBERS)
        return OK
    for r in run.results:
        print(" ".join(x for x in (r.number_id, r.area or "-", r.status, r.code) if x))
    states = [r.status for r in run.results]
    print(f"check {run.run_id}: {run.status}, ok {states.count('ok')}, wrong {states.count('wrong')}, "
          f"not_run {states.count('not_run')}")
    return BLOCKED if run.status == "blocked" else OK


def main(argv: list[str] | None = None, *, dbname: str | None = None, runner=None,
         langfuse_delete=None) -> int:
    """`dbname`, `runner` and `langfuse_delete` are test hooks."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return REFUSED if e.code else OK
    db = dbname or args.db
    try:
        if args.cmd == "delete-tenant":
            if not args.tenant.strip() or args.confirm != args.tenant:
                print("refused: --confirm must repeat the tenant id", file=sys.stderr)
                return REFUSED
            kw = {"langfuse_delete": langfuse_delete} if langfuse_delete else {}
            with psycopg.connect(migrate._dsn_for(config.ADMIN_DSN, db), autocommit=True) as conn:
                result = dt.delete_tenant(conn, args.tenant, **kw)
            print(f"deleted: {sum(result['deleted'].values())} rows in "
                  f"{sum(1 for v in result['deleted'].values() if v)} tables")
            return OK
        # they write the publish gate tables
        admin_cmd = args.cmd in ("replay", "publish", "confirm-add", "confirm-retire", "confirm-check")
        # CNF-9: the paths are checked before anything runs
        if args.cmd == "confirm-add":
            listing = _client_path(args.file)
        elif args.cmd == "confirm-check":
            out = _client_path(args.out)
            if out.is_dir() or not out.parent.is_dir():
                raise confirmed.ConfirmedRefused("out_is_not_a_file_in_a_folder")
        dsn = (migrate._dsn_for(config.ADMIN_DSN, db) if admin_cmd else connect.app_dsn(db))
        with psycopg.connect(dsn, autocommit=admin_cmd) as conn:
            if args.cmd == "approve":
                candidate.approve(conn, args.tenant, args.question)
            elif args.cmd == "retire":
                candidate.retire(conn, args.tenant, args.question)
            elif args.cmd == "load-data-problems":
                n = data_problems.replace(conn, args.tenant, data_problems.read_file(args.file))
                print(f"loaded data problems: {n}")
            elif args.cmd == "replay":
                r = runner or (_load_runner(args.runner) if args.runner else None)
                if r is None:
                    print("refused: no plan runner (--runner module:attr)", file=sys.stderr)
                    return REFUSED
                if args.allow_empty and not (args.reason or "").strip():
                    print("refused: --allow-empty needs --reason", file=sys.stderr)
                    return REFUSED
                if hasattr(r, "use_store"):         # the runner reads the models of the same store
                    r.use_store(db)
                run = replay.replay(conn, args.tenant, args.from_v, args.to_v, r,
                                    default_as_of=date.fromisoformat(args.as_of),
                                    profile=args.profile, allow_empty=args.allow_empty, reason=args.reason,
                                    actor=getpass.getuser() if args.allow_empty else None)     # never free text
                _print_replay(run)
                return BLOCKED if run.status == "blocked" else OK
            elif args.cmd == "publish":
                if args.override and not (args.reason or "").strip():
                    print("refused: --override needs --reason", file=sys.stderr)
                    return REFUSED
                # who: the OS login user, never free text
                ov = replay.Override(getpass.getuser(), args.reason) if args.override else None
                done = replay.publish_report(conn, args.tenant, args.from_v, args.to_v, override=ov)
                print(done.outcome)
                for reason in done.accepted:
                    print(f"accepted: {reason}")
            elif args.cmd == "confirm-add":
                _confirm_add(conn, args.tenant, listing)
            elif args.cmd == "confirm-retire":
                confirmed.retire(conn, args.tenant, args.number)
                print(f"retired {args.number}")
            elif args.cmd == "confirm-check":
                r = runner or (_load_runner(args.runner) if args.runner else None)
                if r is None:
                    print("refused: no plan runner (--runner module:attr)", file=sys.stderr)
                    return REFUSED
                if hasattr(r, "use_store"):
                    r.use_store(db)
                return _confirm_check(conn, args.tenant, args.version, r, out)
        return OK
    except data_problems.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return REFUSED
    except replay.PublishBlocked as e:
        print(f"blocked: {e}", file=sys.stderr)
        return BLOCKED
    except (candidate.CandidateRefused, confirmed.ConfirmedRefused, replay.PlanRunRefused, ValueError,
            dt.NotAdminRole) as e:
        print(f"refused: {e}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
