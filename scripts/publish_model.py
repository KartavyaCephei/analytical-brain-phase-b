"""Load an S1 model against a warehouse and publish it (client-neutral).

    uv run python -m scripts.publish_model --model M.yaml --tenant ID \
        (--prefix ENVPREFIX | --duckdb FILE) --dbname NAME --budget N --timeout S \
        --sampling {model,on,off} --out PATH.json

Order: validate input, prepare the target database (create if missing, migrate, open, trivial
read) BEFORE any warehouse statement, apply the overrides in memory (the model file is never
written), load, then publish. `load()` stops at the first refusal; a refusal is a result (exit 0)
and nothing is published. The --out JSON (git-ignored folders only) holds per-statement kind, ms,
ok, error code and the SQL text; it is written before publishing too, so a publish failure still
leaves the load evidence. stdout never gets SQL, row values, refusal detail or a DSN.
Exit code: 0 done (ok or refused), 1 database / settings / publish failure, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Callable, Sequence

import psycopg
import yaml

from phase_b import config
from phase_b.db import connect, migrate
from phase_b.s1.duckdb_runner import DuckDbReadOnlyRunner
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.fabric_runner import FabricReadOnlyRunner, fabric_settings
from phase_b.s1.loader import load
from phase_b.s1.publish import publish
from scripts.dry_run_loader import apply_overrides
from scripts.run_proofs import check_out_path

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2
_TEST_DB = re.compile(r"phase_b_test_[0-9a-f]{8}")


def kind_of(sql: str) -> str:
    """A neutral label for a loader statement, from its shape."""
    up = sql.upper()
    if "GROUP BY" in up:
        return "grain_repeats"
    if re.search(r"\bTOP\s+0\b", up) or re.search(r"\bLIMIT\s+0\b", up):
        return "members"
    if "IS NULL" in up:
        return "grain_null"
    return "measure"


class TimedRunner:
    """Delegates to a runner and records seq, kind, ms, ok, error code and SQL per statement."""

    def __init__(self, inner):
        self._inner = inner
        self.records: list[dict] = []

    @property
    def dialect(self):
        return self._inner.dialect

    @property
    def statements(self):
        return getattr(self._inner, "statements", len(self.records))

    def _record(self, kind: str, sql: str, started: float, error: BaseException | None) -> None:
        self.records.append({
            "seq": len(self.records) + 1, "kind": kind,
            "ms": round((time.perf_counter() - started) * 1000), "ok": error is None,
            "error_code": None if error is None else
            (getattr(error, "code", None) or type(error).__name__), "sql": sql})

    def _timed(self, kind: str, sql: str, call):
        before = getattr(self._inner, "statements", None)
        started = time.perf_counter()
        try:
            result = call()
        except BaseException as e:
            # a call refused before it reached the warehouse (budget, guard) is not a statement
            if before is None or getattr(self._inner, "statements", None) != before:
                self._record(kind, sql, started, e)
            raise
        self._record(kind, sql, started, None)
        return result

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        return self._timed(kind_of(sql), sql, lambda: self._inner.run(
            sql, params, budget=budget, timeout_seconds=timeout_seconds))

    def type_categories(self, probes, *, budget=None, timeout_seconds=None):
        text = "; ".join(f"{t} :: {e}" for t, e in probes)
        return self._timed("type_probe", text, lambda: self._inner.type_categories(
            probes, budget=budget, timeout_seconds=timeout_seconds))

    def close(self):
        self._inner.close()


def _prepare_db(dbname: str):
    """Create (if missing), migrate, open and read. Return the app connection."""
    with psycopg.connect(config.ADMIN_DSN, autocommit=True) as admin:
        exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                               (dbname,)).fetchone()
    if not exists:
        migrate.create_database(config.ADMIN_DSN, dbname)
    migrate.apply(config.ADMIN_DSN, dbname)
    conn = connect.connect_app(dbname)
    try:
        conn.execute("SELECT 1").fetchone()
        conn.rollback()
    except BaseException:
        conn.close()
        raise
    return conn


def _default_factory(args):
    if args.duckdb is not None:
        return DuckDbReadOnlyRunner(str(args.duckdb), budget=args.budget,
                                    timeout_seconds=args.timeout)
    return FabricReadOnlyRunner(fabric_settings(args.prefix), budget=args.budget,
                                timeout_seconds=args.timeout)


def _write(out: Path, result: dict) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")


def _summary(result: dict, timed: TimedRunner) -> str:
    recs = timed.records
    slow = sorted(recs, key=lambda r: r["ms"], reverse=True)[:3]
    counts: dict[str, int] = {}
    for i in result["items"]:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    lines = [f"result: {'ok' if result['ok'] else 'refused'}",
             f"refusal_code: {result['refusal_code'] or '-'}",
             f"statements: {len(recs)}",
             f"seconds: {result['elapsed_seconds']:.2f}",
             "slowest: " + (", ".join(f"{r['kind']} {r['seq']} {r['ms']}" for r in slow) or "-"),
             "items: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "-"),
             f"published_version: {result['published_version'] or '-'}"]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, runner_factory: Callable | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.publish_model",
                                 description="Load an S1 model and publish it.")
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--tenant", required=True)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--prefix", help="env var prefix: <PREFIX>_FABRIC_HOST ...")
    src.add_argument("--duckdb", type=Path)
    ap.add_argument("--dbname", required=True)
    ap.add_argument("--budget", required=True, type=int)
    ap.add_argument("--timeout", required=True, type=int)
    ap.add_argument("--sampling", choices=("model", "on", "off"), default="model")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)

    # 1. input
    problems = []
    if not args.model.is_file():
        problems.append("--model must be an existing file")
    if args.duckdb is not None and not args.duckdb.is_file():
        problems.append("--duckdb must be an existing file")
    if args.budget < 1 or args.timeout < 1:
        problems.append("--budget and --timeout must be positive")
    if not args.tenant.strip():
        problems.append("--tenant must not be empty")
    if args.dbname != config.DEV_DB and not _TEST_DB.fullmatch(args.dbname):
        problems.append("--dbname must be the dev database or a phase_b_test_<8 hex> database")
    try:
        out = check_out_path(args.out)
    except ValueError as e:
        problems.append(str(e))
        out = None
    if problems:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        return EXIT_USAGE

    # 2. the database, before any warehouse statement
    try:
        app_conn = _prepare_db(args.dbname)
    except Exception as e:
        print(f"database error: {type(e).__name__}", file=sys.stderr)
        return EXIT_FAIL

    runner = None
    try:
        # 3-4. model, overrides in memory, runner
        doc = yaml.safe_load(args.model.read_text(encoding="utf-8"))
        doc = apply_overrides(doc, args.budget, args.timeout, args.sampling)
        try:
            runner = (runner_factory or _default_factory)(args)
        except LoaderRefusal as e:
            print(f"{e.code}: {e.detail}", file=sys.stderr)          # variable names only
            return EXIT_FAIL
        timed = TimedRunner(runner)

        # 6. load
        result = {"ok": False, "refusal_code": None, "refusal_detail": None, "items": [],
                  "statements": timed.records, "elapsed_seconds": 0.0, "published_version": None}
        started = time.monotonic()
        report = None
        try:
            report = load(doc, timed)
        except LoaderRefusal as e:
            result["refusal_code"], result["refusal_detail"] = e.code, e.detail
        finally:
            timed.close()
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        if report is None:
            _write(out, result)
            print(_summary(result, timed))
            return EXIT_OK

        result["ok"] = True
        result["items"] = [{"name": i.name, "status": i.status, "evidence": i.evidence}
                           for i in report.items]
        _write(out, result)                                       # evidence before publishing

        # 7. publish
        try:
            result["published_version"] = publish(app_conn, args.tenant, report)
        except LoaderRefusal as e:                    # blockers of the model: codes and names, no data value
            print(f"publish error: {e.code}", file=sys.stderr)
            for b in e.detail.get("blockers", []):
                print(f"  {b['code']}: {b['name']}", file=sys.stderr)
            return EXIT_FAIL
        except Exception as e:
            print(f"publish error: {type(e).__name__}", file=sys.stderr)
            return EXIT_FAIL
        _write(out, result)
        print(_summary(result, timed))
        return EXIT_OK
    finally:
        if runner is not None:
            runner.close()
        app_conn.close()


if __name__ == "__main__":
    sys.exit(main())
