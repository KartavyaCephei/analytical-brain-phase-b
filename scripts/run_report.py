"""Run report of the spec 13 measures, per question and per llm_adapter.

Reads a run-record JSONL (phase_b.run_log) and, with --db, verdicts, turn ratings and the store
statement count. Writes <out>.md and <out>.json, only under logs/ (git-ignored).
Run: uv run python scripts/run_report.py --records logs/runs.jsonl [--db NAME] [--out logs/run_reports/NAME]
Exit codes: 0 done, 2 refused or bad input."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase_b.flow.turn import NOTICE_NUMBER_CHECK  # noqa: E402  (the one 4e notice text; never a copy)
SUMS = ("llm_calls", "tool_calls", "tokens_in", "tokens_out", "cost_usd", "latency_ms", "cache_hits",
        "statements", "clarify_count", "policy_denials", "empty", "number_check_failures",
        "schema_drift_errors", "partial", "overflow_clause_count", "cards")

DEFINITIONS = {
    "verdicts": "owner verdict per card (phase_b.verdicts); unjudged_cards = cards with no verdict",
    "rating": "mean owner rating of the turn (phase_b.turn_ratings)",
    "statements": "warehouse statements: phase_b.turn_statements if present, else the turn metric",
    "llm_calls / tool_calls / tokens_in / tokens_out / cost_usd / cache_hits": "TurnMetrics of the turn",
    "latency_ms": "time of the turn; per_step_ms is in the JSON record",
    "clarify_count": "cards with status clarify",
    "policy_denials": "cards with status policy_denied",
    "empty_result_rate": "cards with status empty / all cards",
    "number_check_failure_rate": "cards whose summary was withheld by the number check / all cards",
    "schema_drift_errors": "cards with status schema_drift",
    "partial_rca_rate": "cards with partial=true / all cards",
    "overflow_clause_count": "clauses of the question that were not answered (overflow)",
    "not_covered_reasons": "count of not_covered_reason over the cards",
    "not recorded": "cross_view_case and clarify_resolved_rate are not in the turn response; "
                    "they need a trace or a follow-up turn and are not reported here",
}


def load_records(path) -> list[dict]:
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _db_facts(dbname: str, recs: list[dict]) -> dict:
    from phase_b.db import connect
    facts: dict = {}
    conn = connect.connect_app(dbname)
    try:
        for tenant in sorted({r["tenant_id"] for r in recs}):
            with connect.tenant_scope(conn, tenant):
                v = conn.execute("SELECT verdict_target_id, verdict FROM phase_b.verdicts "
                                 "WHERE tenant_id=%s", (tenant,)).fetchall()
                r_ = conn.execute("SELECT turn_id, avg(rating)::float FROM phase_b.turn_ratings "
                                  "WHERE tenant_id=%s GROUP BY turn_id", (tenant,)).fetchall()
                s = conn.execute("SELECT turn_id, statements FROM phase_b.turn_statements "
                                 "WHERE tenant_id=%s", (tenant,)).fetchall()
            facts[tenant] = ({a: b for a, b in v}, dict(r_), dict(s))
    finally:
        conn.close()
    return facts


def _rate(n, d) -> float:
    return n / d if d else 0.0


def build_report(recs: list[dict], dbname: str | None = None) -> dict:
    facts = _db_facts(dbname, recs) if dbname else {}
    questions = []
    for r in recs:
        m, cards = r["metrics"], r["cards"]
        verdicts_by_card, ratings, stmts = facts.get(r["tenant_id"], ({}, {}, {}))
        vc = Counter(verdicts_by_card[c["verdict_target_id"]] for c in cards
                     if c["verdict_target_id"] in verdicts_by_card)
        st = Counter(c["status"] for c in cards)
        questions.append({
            "question_id": r["question_id"], "question": r["question"], "turn_id": r["turn_id"],
            "llm_adapter": r["llm_adapter"], "llm_model": r["llm_model"],
            "verdicts": dict(vc), "unjudged_cards": len(cards) - sum(vc.values()) if dbname else None,
            "rating": ratings.get(r["turn_id"]),
            "statements": stmts.get(r["turn_id"], m["warehouse_statements"]),
            "llm_calls": m["llm_calls"], "tool_calls": m["tool_calls"], "tokens_in": m["tokens_in"],
            "tokens_out": m["tokens_out"], "cost_usd": m["cost_usd"], "cache_hits": m["cache_hits"],
            "latency_ms": m["latency_ms"], "per_step_ms": m["per_step_ms"], "cards": len(cards),
            "clarify_count": st["clarify"], "policy_denials": st["policy_denied"], "empty": st["empty"],
            "number_check_failures": sum(c["narrative_notice"] == NOTICE_NUMBER_CHECK for c in cards),
            "schema_drift_errors": st["schema_drift"], "partial": sum(bool(c["partial"]) for c in cards),
            "overflow_clause_count": len(r["overflow_clauses"]),
            "not_covered_reasons": dict(Counter(c["not_covered_reason"] for c in cards
                                                if c["not_covered_reason"])),
        })
    adapters: dict = {}
    for q in questions:
        a = adapters.setdefault(q["llm_adapter"], {"questions": 0, "verdicts": Counter(),
                                                    "not_covered_reasons": Counter(),
                                                    **{k: 0 for k in SUMS}})
        a["questions"] += 1
        for k in SUMS:
            a[k] += q[k]
        a["verdicts"].update(q["verdicts"])
        a["not_covered_reasons"].update(q["not_covered_reasons"])
    for a in adapters.values():
        a["verdicts"], a["not_covered_reasons"] = dict(a["verdicts"]), dict(a["not_covered_reasons"])
        a["rates"] = {
            "empty_result_rate": _rate(a["empty"], a["cards"]),
            "number_check_failure_rate": _rate(a["number_check_failures"], a["cards"]),
            "partial_rca_rate": _rate(a["partial"], a["cards"]),
        }
    return {"questions": questions, "adapters": adapters}


def render_md(rep: dict) -> str:
    out = ["# Run report", "", "## Definitions", ""]
    out += [f"- **{k}**: {v}" for k, v in DEFINITIONS.items()]
    cols = ["question_id", "llm_adapter", "verdicts", "rating", "statements", "llm_calls", "tool_calls",
            "tokens_in", "tokens_out", "latency_ms", "cost_usd", "cache_hits", "clarify_count",
            "policy_denials", "empty", "number_check_failures", "schema_drift_errors", "partial",
            "overflow_clause_count", "not_covered_reasons"]
    out += ["", "## Per question", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for q in rep["questions"]:
        out.append("| " + " | ".join(str(q[c]) for c in cols) + " |")
    out += ["", "Question texts:", ""] + [f"- {q['question_id']}: {q['question']}" for q in rep["questions"]]
    out += ["", "## Per llm_adapter", ""]
    for name, a in rep["adapters"].items():
        out.append(f"### {name}")
        out += [f"- {k}: {a[k]}" for k in ("questions", *SUMS, "verdicts", "not_covered_reasons")]
        out += [f"- {k}: {v:.3f}" for k, v in a["rates"].items()] + [""]
    return "\n".join(out) + "\n"


def _resolve_out(out: str | None) -> Path:
    logs = (ROOT / "logs").resolve()
    p = Path(out) if out else logs / "run_reports" / datetime.now().strftime("%Y%m%d_%H%M%S")
    p = (p if p.is_absolute() else ROOT / p).resolve()
    if logs not in p.parents:
        raise ValueError("--out must be under logs/")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="run_report")
    ap.add_argument("--records", required=True)
    ap.add_argument("--db", default=None, help="store database name (verdicts, ratings, statements)")
    ap.add_argument("--out", default=None, help="path without extension, under logs/")
    args = ap.parse_args(argv)
    try:
        out = _resolve_out(args.out)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    rep = build_report(load_records(args.records), dbname=args.db)
    out.parent.mkdir(parents=True, exist_ok=True)
    Path(f"{out}.md").write_text(render_md(rep), encoding="utf-8")
    Path(f"{out}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out}.md and {out}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
