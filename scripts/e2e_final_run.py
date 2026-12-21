"""The v1.0-rc final live run, one command. Admin role only. All live flow checks, results in
logs/e2e/<timestamp>_v1rc/. The measures are written to measures.md BEFORE the run. No pass/fail on answers:
the owner judges them.

    uv run python scripts/e2e_final_run.py --hand-counts <path to the hand-count .md> [--questions <json>]

The hand-count file and the questions file are client facts: keep them under tenants/ (git-ignored).
Exit code: pytest's (flow-check failures), 2 for a refused path."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TESTS = ["tests/test_e2e_live_flow.py", "tests/test_e2e_live_date.py"]
MEASURES = [("route", "route of each card (data, clarify, not_covered, ...)"),
            ("outcome", "status of each card (ok, partial, empty, clarify, not_covered, policy_denied, error)"),
            ("narrative present", "y/n: the card has a narrative text"),
            ("notice", "the narrative notice, if any (why a narrative is missing)"),
            ("LLM calls", "TurnMetrics.llm_calls"),
            ("statements", "TurnMetrics.warehouse_statements"),
            ("latency", "TurnMetrics.latency_ms and per-step ms (per_step_ms)"),
            ("cost", "TurnMetrics.cost_usd, with tokens in/out")]


def default_out() -> Path:
    return ROOT / "logs" / "e2e" / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_v1rc"


def prepare(out: Path) -> Path:
    """Create the run folder and write the measures. Called BEFORE any test runs."""
    out.mkdir(parents=True, exist_ok=True)
    lines = ["# Measures of this run (defined before the run)", ""]
    lines += [f"- **{k}**: {v}" for k, v in MEASURES]
    lines += ["", "No pass/fail on answers: the owner judges the answers. The flow checks (status is not error, "
              "an ok card has a narrative or a notice, how_made filled, metrics recorded, no raw rows in S4 or "
              "traces) are the only automatic checks. Role: admin only."]
    (out / "measures.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def turn_table(turns) -> str:
    """turns: [(item, TurnResponse)] -> a markdown table of the measures."""
    head = ("| item | route | outcome | narrative | notice | LLM calls | statements | latency ms | cost USD |\n"
            "|---|---|---|---|---|---|---|---|---|\n")
    rows = []
    for item, r in turns:
        m = r.metrics
        notice = "; ".join(c.narrative_notice[:60] for c in r.answers if c.narrative_notice) or "-"
        rows.append(f"| {item} | {','.join(c.route for c in r.answers)} | {','.join(c.status for c in r.answers)} | "
                    f"{'y' if any(c.narrative for c in r.answers) else 'n'} | {notice} | {m.llm_calls} | "
                    f"{m.warehouse_statements} | {m.latency_ms} | {round(m.cost_usd, 4)} |")
    return head + "\n".join(rows) + "\n"


def command(out: Path, *, hand_counts: str, questions: str | None = None) -> tuple[dict, list[str]]:
    env = {"PHASE_B_LIVE_LLM": "1", "PHASE_B_E2E_ROLE": "admin", "PHASE_B_E2E_OUT_DIR": str(out),
           "PHASE_B_E2E_HAND_COUNTS": hand_counts}
    if questions:
        env["PHASE_B_E2E_QUESTIONS_FILE"] = questions
    return env, ["uv", "run", "pytest", *TESTS, "-q", "--tb=short", "-p", "no:cacheprovider", "-rxXs"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="e2e_final_run")
    ap.add_argument("--hand-counts", required=True, help="hand-count .md file (under tenants/)")
    ap.add_argument("--questions", default=None, help="JSON {item: question} file (under tenants/)")
    ap.add_argument("--out", default=None, help="run folder; default logs/e2e/<timestamp>_v1rc")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve() if a.out else default_out()
    logs = (ROOT / "logs").resolve()
    if logs not in out.parents:
        print("--out must be under logs/", file=sys.stderr)
        return 2
    for p in (a.hand_counts, a.questions):
        if p and not Path(p).is_file():
            print(f"not a file: {p}", file=sys.stderr)
            return 2
    prepare(out)
    env, cmd = command(out, hand_counts=str(Path(a.hand_counts).resolve()),
                       questions=str(Path(a.questions).resolve()) if a.questions else None)
    print(f"run folder: {out}")
    return subprocess.run(cmd, cwd=ROOT, env={**os.environ, **env}).returncode


if __name__ == "__main__":
    sys.exit(main())
