"""Run a file of read-only T-SQL proof queries against the Fabric warehouse (client-neutral).

    uv run python -m scripts.run_proofs --prefix <ENV_PREFIX> --sql <file> --out <jsonl>

The file holds blocks. A block starts with `-- id: <ID>`, then `-- claim: ...` and
`-- items: a, b` lines, then one SELECT. Every block is checked by the runner guard
(exactly one read-only SELECT) and run through `FabricReadOnlyRunner`. One JSON line per block
goes to --out: {id, claim, items, ok, rows, columns, error_code, error_sqlstate, ms}.
A failing block never stops the run. An error keeps only the code and the SQL state: the
message text is never stored or printed (the runner does not mark any message as safe).
stdout gets a summary table only, never a row value. --out must be under tenants/, logs/ or
exports/ (git-ignored). Connection variables: `<PREFIX>_FABRIC_{HOST,DATABASE,USER,PASSWORD}`.
"""
from __future__ import annotations

import argparse
import datetime
import decimal
import json
import math
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

from phase_b.config import LIMITS
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.fabric_runner import FabricReadOnlyRunner, fabric_settings
from phase_b.s1.runner import assert_single_select

ROOT = Path(__file__).resolve().parent.parent
IGNORED_FOLDERS = ("tenants", "logs", "exports")     # as in .gitignore
EXIT_OK, EXIT_SETTINGS, EXIT_USAGE = 0, 1, 2

_HEADER = re.compile(r"^--\s*(id|claim|items)\s*:\s*(.*?)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Block:
    id: str
    claim: str
    items: list[str]
    sql: str


def parse_blocks(text: str) -> list[Block]:
    """Split the file at `-- id:` lines. Text before the first one is ignored. Comment-only
    lines are dropped from the SQL; a trailing `;` is dropped."""
    raw: list[dict] = []
    for line in text.splitlines():
        m = _HEADER.match(line.strip())
        if m and m.group(1).lower() == "id":
            raw.append({"id": m.group(2), "claim": "", "items": "", "sql": []})
        elif not raw:
            continue
        elif m:
            raw[-1][m.group(1).lower()] = m.group(2)
        elif line.strip().startswith("--"):
            continue
        else:
            raw[-1]["sql"].append(line.rstrip())
    blocks, seen = [], set()
    for r in raw:
        if r["id"] in seen:
            raise ValueError(f"duplicate id: {r['id']}")
        seen.add(r["id"])
        sql = "\n".join(r["sql"]).strip().rstrip(";").rstrip()
        items = [i.strip() for i in r["items"].split(",") if i.strip()]
        blocks.append(Block(id=r["id"], claim=r["claim"], items=items, sql=sql))
    return blocks


def check_out_path(path: Path, root: Path = ROOT) -> Path:
    """Return the resolved path if it is under tenants/, logs/ or exports/ of `root`."""
    resolved = Path(path).resolve()
    for folder in IGNORED_FOLDERS:
        if resolved.is_relative_to((root / folder).resolve()):
            return resolved
    raise ValueError("--out must be under a git-ignored folder: " + ", ".join(IGNORED_FOLDERS))


def _json_safe(value: object) -> object:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            return str(value)
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    return str(value)


def _record(block: Block, **kw) -> dict:
    base = {"id": block.id, "claim": block.claim, "items": block.items, "ok": False,
            "rows": [], "columns": [], "error_code": None, "error_sqlstate": None, "ms": 0}
    base.update(kw)
    return base


def run_blocks(blocks: Sequence[Block], runner, timeout_seconds: int) -> list[dict]:
    """Run each block; never raise for a block failure. `runner` needs `run_described`."""
    results = []
    for block in blocks:
        started = time.perf_counter()
        try:
            assert_single_select(block.sql, dialect="tsql")        # the runner guard
            rows, columns = runner.run_described(block.sql, timeout_seconds=timeout_seconds)
            rec = _record(block, ok=True, columns=list(columns),
                          rows=[[_json_safe(v) for v in row] for row in rows])
        except LoaderRefusal as e:
            detail = e.detail if isinstance(e.detail, dict) else {}
            rec = _record(block, error_code=e.code, error_sqlstate=detail.get("sqlstate"))
        except Exception as e:                                   # no message text is kept
            rec = _record(block, error_code=type(e).__name__)
        rec["ms"] = round((time.perf_counter() - started) * 1000)
        results.append(rec)
    return results


def format_summary(results: Sequence[dict]) -> str:
    """id, ok, number of rows, ms (and the error code). No row value."""
    width = max([len(r["id"]) for r in results] + [2])
    lines = [f"{'id':<{width}}  {'ok':<5}  {'rows':>6}  {'ms':>8}  error"]
    for r in results:
        lines.append(f"{r['id']:<{width}}  {str(r['ok']):<5}  {len(r['rows']):>6}  "
                     f"{r['ms']:>8}  {r['error_code'] or ''}")
    failed = sum(not r["ok"] for r in results)
    lines.append(f"{len(results)} queries, {len(results) - failed} ok, {failed} failed")
    return "\n".join(lines)


def _default_factory(settings, budget, timeout_seconds):
    return FabricReadOnlyRunner(settings, budget=budget, timeout_seconds=timeout_seconds)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None,
         runner_factory: Callable | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.run_proofs", description=__doc__.split("\n")[0])
    ap.add_argument("--prefix", required=True, help="env var prefix: <PREFIX>_FABRIC_HOST ...")
    ap.add_argument("--sql", required=True, type=Path, help="file with `-- id:` blocks")
    ap.add_argument("--out", required=True, type=Path, help="JSON lines file (git-ignored folder)")
    args = ap.parse_args(argv)
    try:
        out = check_out_path(args.out)
        blocks = parse_blocks(args.sql.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        print(f"refused: {e}" if isinstance(e, ValueError) else "refused: cannot read --sql",
              file=sys.stderr)
        return EXIT_USAGE
    try:
        settings = fabric_settings(args.prefix, env=env)
    except LoaderRefusal as e:
        print(f"{e.code}: {e.detail}", file=sys.stderr)         # names of variables only
        return EXIT_SETTINGS
    factory = runner_factory or _default_factory
    runner = factory(settings, LIMITS.proof_total_statements, LIMITS.proof_query_timeout_seconds)
    try:
        results = run_blocks(blocks, runner, LIMITS.proof_query_timeout_seconds)
    finally:
        runner.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for rec in results:
            fh.write(json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n")
    print(format_summary(results))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
