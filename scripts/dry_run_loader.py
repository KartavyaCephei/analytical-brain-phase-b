"""Dry-run the S1 loader against a local DuckDB copy of a warehouse (client-neutral).

    uv run python -m scripts.dry_run_loader --model MODEL.yaml --duckdb WH.duckdb \
        --budget 200 --timeout 30 --sampling model --out result.json

Nothing is published and the model file is never written: the budget, the statement timeout and
the sampling flag are overridden in memory only. `load()` stops at the first refusal, so the
script also runs the loader once per dataset on a reduced model (that dataset, the views that use
only it, the row grants on it, roles with `allowed_views` trimmed, relationships touching other
datasets dropped, references to members of other datasets dropped). Each dataset then gets its
own result.

--sampling: `model` keeps the model's value; `on` / `off` force it.
--out: JSON {"runs": [{run, ok, refusal_code, refusal_detail, items:[{name,status,evidence}],
elapsed_seconds, statements}]}. A refusal detail may hold counts and object names; no row value
is printed to stdout (a short table only).
Exit code: 0 when the runs were done (a refusal is a result, not an error), 2 for bad input.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from pathlib import Path
from typing import Sequence

import yaml

from phase_b.s1.duckdb_runner import DuckDbReadOnlyRunner
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from phase_b.s1.ossie import VENDOR_NAME

EXIT_OK, EXIT_USAGE = 0, 2


def _model_ext(doc: dict) -> dict:
    for e in doc.get("nonportable_extensions", []):
        if e.get("vendor_name") == VENDOR_NAME:
            return e["data"]
    raise ValueError("the model has no CEPHEI extension")


def _ds_ext(dataset: dict) -> dict:
    for e in dataset.get("nonportable_extensions", []):
        if e.get("vendor_name") == VENDOR_NAME:
            return e["data"]
    return {}


def apply_overrides(doc: dict, budget: int | None, timeout: int | None,
                    sampling: str) -> dict:
    """A copy of `doc` with the warehouse policy overridden (never the input)."""
    doc = copy.deepcopy(doc)
    policy = _model_ext(doc)["tenant"].setdefault("warehouse_policy", {})
    if budget is not None:
        policy["loader_query_budget"] = budget
    if timeout is not None:
        policy["statement_timeout_seconds"] = timeout
    if sampling != "model":
        policy["loader_sampling"] = sampling == "on"
    return doc


def reduce_model(doc: dict, dataset: str) -> dict:
    """A copy of `doc` with only `dataset` and what belongs to it alone."""
    doc = copy.deepcopy(doc)
    keep = next((d for d in doc["datasets"] if d["name"] == dataset), None)
    if keep is None:
        raise ValueError("unknown dataset")
    doc["datasets"] = [keep]
    doc["relationships"] = [r for r in doc.get("relationships", [])
                            if r["from"] == dataset and r["to"] == dataset]
    data = _model_ext(doc)
    tenant = data["tenant"]
    data["views"] = [v for v in data.get("views", []) if set(v["datasets"]) == {dataset}]
    kept_views = {v["name"] for v in data["views"]}
    if tenant.get("default_view") not in kept_views:
        tenant["default_view"] = None
    ident = _ds_ext(keep).get("ident", {}).get("parts")
    on_it = lambda g: g["dataset"]["parts"] == ident          # noqa: E731
    tenant["row_grants"] = [g for g in tenant.get("row_grants", []) if on_it(g)]
    members = {f"{dataset}.{x['name']}" for x in keep.get("fields", []) + keep.get("metrics", [])}
    for role in tenant.get("roles", []):
        if role.get("allowed_views") is not None:
            role["allowed_views"] = [v for v in role["allowed_views"] if v in kept_views]
        role["deny_rules"] = [g for g in role.get("deny_rules", []) if on_it(g)]
        role["column_blocks"] = [m for m in role.get("column_blocks", []) if m in members]
    for metric in keep.get("metrics", []):                     # references to other datasets
        for e in metric.get("nonportable_extensions", []):
            if e.get("vendor_name") == VENDOR_NAME:
                for key in ("drivers", "benchmarks"):
                    if key in e["data"]:
                        e["data"][key] = [m for m in e["data"][key] if m in members]
    return doc


def run_once(name: str, doc: dict, duckdb_path: str, budget: int, timeout: int) -> dict:
    runner = DuckDbReadOnlyRunner(duckdb_path, budget=budget, timeout_seconds=timeout)
    result = {"run": name, "ok": False, "refusal_code": None, "refusal_detail": None,
              "items": [], "elapsed_seconds": 0.0, "statements": 0}
    start = time.monotonic()
    try:
        report = load(doc, runner)           # never publishes
        result["ok"] = True
        result["items"] = [{"name": i.name, "status": i.status, "evidence": i.evidence}
                           for i in report.items]
    except LoaderRefusal as e:
        result["refusal_code"], result["refusal_detail"] = e.code, e.detail
    finally:
        runner.close()
        result["elapsed_seconds"] = round(time.monotonic() - start, 3)
        result["statements"] = runner.statements
    return result


def _table(runs: list[dict]) -> str:
    rows = [("run", "result", "code", "items", "statements", "seconds")]
    for r in runs:
        rows.append((r["run"], "ok" if r["ok"] else "refused", r["refusal_code"] or "-",
                     str(len(r["items"])), str(r["statements"]), f"{r['elapsed_seconds']:.2f}"))
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths)) for row in rows)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dry-run the S1 loader on a local DuckDB file.")
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--duckdb", required=True, type=Path)
    ap.add_argument("--budget", type=int, default=None, help="loader_query_budget override")
    ap.add_argument("--timeout", type=int, default=None, help="statement_timeout_seconds override")
    ap.add_argument("--sampling", choices=("model", "on", "off"), default="model")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    if not args.model.is_file() or not args.duckdb.is_file():
        print("error: --model and --duckdb must be existing files", file=sys.stderr)
        return EXIT_USAGE
    if (args.budget is not None and args.budget < 1) or \
            (args.timeout is not None and args.timeout < 1):
        print("error: --budget and --timeout must be positive", file=sys.stderr)
        return EXIT_USAGE

    base = yaml.safe_load(args.model.read_text(encoding="utf-8"))
    base = apply_overrides(base, args.budget, args.timeout, args.sampling)
    policy = _model_ext(base)["tenant"].get("warehouse_policy", {})
    budget = policy.get("loader_query_budget", 200)
    timeout = policy.get("statement_timeout_seconds", 10)

    runs = [run_once("full", base, str(args.duckdb), budget, timeout)]
    for ds in [d["name"] for d in base["datasets"]]:
        runs.append(run_once(f"dataset:{ds}", reduce_model(base, ds), str(args.duckdb),
                             budget, timeout))
    args.out.write_text(json.dumps({"runs": runs}, indent=2, default=str), encoding="utf-8")
    print(_table(runs))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
