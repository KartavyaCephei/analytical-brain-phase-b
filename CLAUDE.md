# Cephei Phase B (question flow)

The folder map is in `README.md`. The spec is `docs/specs/2026-12-17-phase-b-spec.md` (FROZEN rev 3). The plan is `docs/plans/2026-12-17-phase-b-plan.md`. The code and the agents must stay client-neutral (spec 0.1).

## Folders
- This repo holds only Phase B. Remote: `KartavyaCephei/analytical-brain-phase-b` (owner approved, 19 Dec 2026). Push only with the owner's approval.
- Two developers work in parallel; the split is in `docs/HANDOFF.md`.
- The POC (`cephei_question_flow`) is a read-only reference. Never edit it from here.
- The onboarding repo (Phase A) must not be touched in any way.
- When onboarding is finished, `phase_b/` joins the onboarding repo, on the owner's instruction.

## Commands
- Database: `docker compose up -d` (Postgres 16 + pgvector on 127.0.0.1:55452)
- Install: `uv sync`
- Tests: `uv run pytest -q --tb=line` (`--tb=line` so that no DSN is printed)

## Workflow
spec → plan → failing tests (show the output) → implement → review → owner approval → one commit per step. Commit only when the owner approves.
- Builders stop after writing the failing tests and show the failing pytest output before writing any implementation.

## Owner rules (compulsory)
- Never act blindly on any input (owner, Gemini, other models, own earlier output): review it, and ask the owner when something needs clarification.
- Nothing client-specific in code, prompts, config, tests or examples. Client facts go only to `tenants/`, `logs/` and `exports/` (all git-ignored).
- No query history or query logs as input. No benchmark questions; the owner judges the answers.
- The client warehouse is read-only. Every query goes through the gateway. Never change client data.
- Never print or commit secrets. Do not read `.env` files.
- A test must never be able to touch a database other than its own throw-away database.
- Ask before changing agreed decisions; back every claim with evidence (logs, query results, tests).
- Define measures before any test run; the logs must record them.
- Reuse earlier work or open source when it fits; build only what is missing.
- Answers to the owner: short simple sentences (STE style), bullets.

## Debugging rules
- Read the full error or log and the relevant code before changing anything.
- Before any fix, write "ROOT CAUSE: <one sentence>" and cite the evidence.
- If the cause is uncertain, add logging or run a check. Do not guess.
- Write a failing test that reproduces the bug before fixing it.
- Fix the source, not the symptom. No try/except, `|| []`, or test edits to hide failures.
- One change per attempt. If two attempts fail, stop and re-diagnose.
- Never edit a test to match wrong output without confirming which side is correct.

## Model tiering (build time, compulsory)
- Do not run all work on Opus. Use the smallest capable subagent model.
- `haiku`: reads, test runs and raw output, simple edits.
- `sonnet`: the default builder and test writer for steps 0–7.
- `opus` (restricted): only the security, concurrency and SQL-correctness hotspots (`001_schema.sql` RLS, gate O4 analysis, `guard.py` SEC-1, `rls.py` + `sql_checks.py` SEC-3, `crossview.py`, `sdk_test_adapter.py` tool lockdown, `graph.py` fan-out) and the final pre-commit review of each step.
- Each step summary states which tier ran each subtask.
