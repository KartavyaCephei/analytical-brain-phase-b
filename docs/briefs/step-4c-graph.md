# Brief for Claude Builder: Step 4c, LangGraph fan-out graph (first thin end-to-end flow)

## Plain words first
- 4c connects every built part into one question flow:
  - B0 auth → B1 load → B2 normalize → B3 retrieve → B4 plan;
  - then, per card: B5 clarify / B6 resolve / B7 validate → engine (3b/3c) → gateway (3a);
  - then fan-in to the answer.
- Each card (block) runs on its own: a failing card never blocks its siblings.
- The parts not built yet (4d shape, 4e narrate/number check, 4f answer/session/traces) are plugged in as small fakes behind interfaces. The second developer replaces them.
- **Goal today:** one question runs end to end on F-α and F-β, with the recorded fake LLM.

## Read first
- `CLAUDE.md`, `docs/HANDOFF.md`.
- **Spec:** the flow table B0–B15, the 3-level response model (Turn → AnswerBlock → QueryRun), the 3 LangGraph invariants (non-blocking clarify, B9 semaphore, keyed fan-in), section 8 contracts, SEC-4, SEC-8, SEC-12, §16 amendments 6–10.
- **Plan:** Step 4c, and the HANDOFF open items for 4c:
  - `turn_id` is made **on the server**, never by the LLM;
  - the statement count per turn lives in **one shared place**, not in one process's memory;
  - the gateway `ctx.policy_hash` comes **only** from B1 `LoadedContext.user.policy_hash`; test that different grants give different cache keys;
  - one Gateway per event loop;
  - B7 runs on every resumed card, with `clarify_base` set to the paused IR;
  - `distinct_values` runs after B7, through the 3b live lookup, with deny rules applied;
  - `DistinctValuesSource` gets `limit + 1`;
  - a Postgres runner pool for parallel statements;
  - time zones west of UTC for `Date` columns.
- **Code:**
  - `phase_b/flow/` (b0, b1, b2, b3, b4_plan, b4_tools, b5, b6, b7, routes);
  - `phase_b/engine/` (3b, 3c, `deferred.py`);
  - `phase_b/gateway/`;
  - `phase_b/llm/` (`fake_adapter.py` for tests).

## Rules (deadline today)
- **Branch `step-4c-graph`** from `main` (`fc3c32c`).
- **Tests first.** Do not stop for a go; show the failing output in the final report.
- No commit until the owner approves. Do not push.
- `--tb=line`; one pytest process at a time. No client terms. Never read `.env`.
- **Do not change `phase_b/contracts/` or frozen spec sections;** stop and report if something is missing.
- `uv add langgraph`. If `uv.lock` conflicts later, re-run `uv lock`; never hand-edit it.
- **Model tiers, through subagents:**
  - haiku: reads, runs;
  - sonnet: nodes and tests;
  - **opus: `graph.py` fan-out and fan-in, the B9 semaphore and shared statement cap (concurrency hotspot), and the final review.**

## Build
- `phase_b/flow/graph.py`: the LangGraph graph, with:
  - **keyed fan-in by card id;**
  - **non-blocking clarify:** a card waiting for a clarification does not stop the others; the clarify state is persisted (4b `b5_clarify`);
  - **parallel cards up to the limit;**
  - **the B9 semaphore** on warehouse statements.
- `phase_b/flow/turn.py`:
  - `run_turn(token, question, session_id) -> TurnResponse`;
  - `turn_id` made on the server;
  - the statement counter for the turn is stored in the store, under RLS, so all processes share it.
- **Interfaces with fakes:** `ShapeStep` (4d), `NarrateStep` and `NumberCheckStep` (4e), `AnswerStep` / `SessionStore` / `TraceSink` (4f). Keep each interface tiny and typed. The second developer implements them.
- **The engine and gateway wiring:** one Gateway per loop; a runner pool; `policy_hash` from B1.

## Tests that must fail first
- **End to end on F-α and F-β (recorded fake LLM):**
  - a scalar question;
  - a breakdown;
  - a cross-view compare (Form C);
  - a refused card (`policy_denied`) next to an ok card;
  - a `not_covered` card (`having`, fiscal buckets).
- `turn_id` is never taken from LLM output.
- **The statement cap is shared across 2 processes or workers;** the 13th statement is refused.
- Different grants with the same SQL give different cache keys.
- A clarify card does not block a sibling; resume re-runs B7.
- One failing card never fails the turn.
- Fan-in is keyed: results never mix between cards.
- A Date column with a time zone west of UTC gives the right local day.

## Report
- Plain words first.
- Failing output, then passing; the full pytest line.
- Files changed; the opus review findings and fixes; the tier per subtask.
- The exact interfaces for the second developer (4d, 4e, 4f).
