"""The questions of scripts/accept_v11.py, one test each. Not part of the suite: the file name is not test_*.py."""
from __future__ import annotations

import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
import yaml

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CrossFactCombine
from phase_b.flow.b10_shape import TIME_KEY
from phase_b.flow.naming import split_side
from tests.fixtures.companies import add_company, load_company
from tests.step3b_common import ctx as gateway_ctx
from tests.test_v11_companies import engine_of, published, warehouses       # noqa: F401  (fixtures)
from tests.test_v11_compare import company_ctx, run_plans

FOLDER, NAME = Path(os.environ["PHASE_B_ACCEPT_FOLDER"]), "outside"
QUESTIONS = yaml.safe_load((FOLDER / "questions.yaml").read_text(encoding="utf-8"))["questions"]
GRAINS = ("day", "week", "month", "quarter", "year")
add_company(NAME, FOLDER / "company")


@pytest.fixture(scope="module")
def world(warehouses, published, pb_db):                                       # noqa: F811
    dsn, pub = warehouses(NAME), published(NAME)
    with engine_of(dsn, pb_db, pub) as engine, psycopg.connect(dsn, autocommit=True) as conn:
        yield SimpleNamespace(pub=pub, engine=engine, company=load_company(NAME, conn))


@pytest.fixture(scope="module")
def report():
    lines = ["| question | result | expected | detail |", "|---|---|---|---|"]
    yield lines
    out = Path(os.environ["PHASE_B_ACCEPT_REPORT"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join([*lines, ""]), encoding="utf-8")


def _value(row: dict, column: str):
    """The value of one column of the question; a joined run names a side value "a:<measure>"."""
    name = TIME_KEY if column in GRAINS else column
    keys = [name] if name in row else [k for k in row if split_side(k)[0] and split_side(k)[1] == name
                                       or k.startswith(f"{name}:")]
    assert len(keys) == 1, f"column {column}: {keys or sorted(row)}"
    return row[keys[0]]


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    return round(float(value), 4) + 0.0 if isinstance(value, (int, float, Decimal)) else value


def _rows(rows) -> list[tuple]:
    return sorted((tuple(map(_plain, r)) for r in rows), key=lambda r: [(v is None, str(v)) for v in r])


@pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])
def test_question(world, report, q):
    expected = q["expect"].get("refusal") or q["expect"]["query"]
    if q.get("refused_by") == "planner":
        report.append(f"| {q['id']} | not run | {expected} | only the planner (LLM) can refuse this |")
        pytest.skip("only the planner refuses it")
    result, detail = "error", ""
    try:
        ctx = company_ctx(NAME, world.pub.manifest, q["user"], world.pub.version)
        gctx = gateway_ctx(world.pub.tenant, world.pub.version, policy_hash=q["user"])
        out = run_plans(ctx, gctx, world.engine, [IRv1(**p) for p in q["plans"]], q["today"],
                        combine=CrossFactCombine(**q["combine"]) if q.get("combine") else None)
        run, sr = out.runs[0], out.sr
        code = next((r.error_code for r in out.runs if r.error_code), None) or \
            next((r.status for r in out.runs if r.status not in ("ok", "empty")), None)
        if "refusal" in q["expect"]:
            result, detail = "right" if code == expected else "WRONG", f"code {code}"
        elif code is not None:
            result, detail = "refused", code
        else:
            shown = [{**run.derived_metrics, **r} for r in sr.rows]
            got = _rows([_value(r, c) for c in q["columns"]] for r in shown)
            want = _rows(world.company.expected(expected))
            only_got, only_want = [r for r in got if r not in want], [r for r in want if r not in got]
            result = "right" if got == want else "WRONG"
            detail = "" if got == want else f"only shown: {only_got[:4]}; only in the SQL: {only_want[:4]}"
    except Exception as e:                      # the report lists it, the assert below fails the question
        detail = f"{type(e).__name__}: {e}"
    report.append(f"| {q['id']} | {result} | {expected} | {detail.replace('|', '/')[:600]} |")
    assert result == "right", detail
