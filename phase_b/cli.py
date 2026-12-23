"""Thin admin CLI for the offline loop and tenant deletion (plan Step 6).

    uv run python -m phase_b.cli approve|retire --tenant T --question Q
    uv run python -m phase_b.cli replay --tenant T --from N --to M --profile P --as-of YYYY-MM-DD
    uv run python -m phase_b.cli publish --tenant T --from N --to M [--override --reason R]  (actor = OS login user)
    uv run python -m phase_b.cli delete-tenant --tenant T --confirm T
    uv run python -m phase_b.cli load-data-problems --tenant T --file F   (replaces the whole list of the client)

approve and retire use the RLS-bound app role (tenant scope). replay, publish and delete-tenant use
the admin DSN (STORE_DSN): the publish gate tables must not be writable by the runtime role. `replay` needs an engine: `--runner module:attr` names an object with
`run(tenant_id=, model_version=, payload=, as_of_date=)`; until Step 4c merges, none ships.
Exit codes: 0 done, 2 refused or bad input, 3 blocked by a regression. Output holds no client value.
"""
from __future__ import annotations

import argparse
import getpass
import importlib
import sys
from datetime import date

import psycopg

from phase_b import config
from phase_b.admin import delete_tenant as dt
from phase_b.db import connect, migrate
from phase_b.offline import candidate, data_problems, replay

OK, REFUSED, BLOCKED = 0, 2, 3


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
    return p


def _load_runner(spec: str):
    mod, _, attr = spec.partition(":")
    return getattr(importlib.import_module(mod), attr)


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
        admin_cmd = args.cmd in ("replay", "publish")      # they write the publish gate tables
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
                run = replay.replay(conn, args.tenant, args.from_v, args.to_v, r,
                                    default_as_of=date.fromisoformat(args.as_of),
                                    profile=args.profile)
                print(f"replay {run.run_id}: {run.status}, compared {run.compared}, "
                      f"skipped {run.skipped}, regressions {len(run.regressions)}")
                return BLOCKED if run.status == "blocked" else OK
            elif args.cmd == "publish":
                if args.override and not (args.reason or "").strip():
                    print("refused: --override needs --reason", file=sys.stderr)
                    return REFUSED
                # who: the OS login user, never free text
                ov = replay.Override(getpass.getuser(), args.reason) if args.override else None
                print(replay.publish(conn, args.tenant, args.from_v, args.to_v, override=ov))
        return OK
    except data_problems.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return REFUSED
    except replay.PublishBlocked as e:
        print(f"blocked: {e}", file=sys.stderr)
        return BLOCKED
    except (candidate.CandidateRefused, ValueError, dt.NotAdminRole) as e:
        print(f"refused: {e}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
