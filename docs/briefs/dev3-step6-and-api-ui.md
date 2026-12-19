# Brief for developer 3: Step 6 (offline loop, tenant deletion) and Step 7 (API + test UI)

Welcome. This brief is complete on its own, but read the listed documents first. The repo is client-neutral: you get no client data and no warehouse access, by design.

## 0. Plain words: what Phase B is
- A business user asks a question in plain English. Phase B answers with numbers, a chart and a "how made" note.
- The LLM never writes SQL. It fills a structured form (the IR). Code builds the SQL through Cube Core and a read-only gateway.
- Every client is isolated by Postgres row-level security (RLS) in our store.
- Two other developers build in parallel:
  - **Core team:** the engine, the gateway and the graph (4c). `run_turn(...)` comes from 4c.
  - **Developer 2:** 4d shape, 4e narrate and number check, 4f answer, session and traces.
- **You build Step 6 and the API + test UI part of Step 7.** The live end-to-end run of Step 7 stays with the core team.

## 1. Read first (in this order)
1. `AGENTS.md` and `CLAUDE.md`: compulsory rules for you and any AI agent you use.
2. `docs/HANDOFF.md`: status, decisions, the work split.
3. `README.md`: setup.
4. Spec `docs/specs/2026-12-17-phase-b-spec.md`:
   - section 0 and §16 amendments 1–10;
   - the offline loop F1–F5;
   - S1–S5 and the stores table;
   - SEC-2, SEC-6, SEC-8, SEC-10, SEC-11;
   - section 8 contracts (`response.py`: `TurnResponse`, `AnswerCard`);
   - section 13 measures.
5. Plan `docs/plans/2026-12-17-phase-b-plan.md`: **Step 6** and **Step 7**, including all their "coverage additions".

## 2. Setup
- Python 3.12, uv, Docker Desktop, Node 20+ (the step 3b tests start a Cube server).
- `docker compose up -d`, create `.env` (see README), then `uv sync`.
- Cube packages, in **both** `phase_b/engine/cube/server/` and `tests/gate_engine/cube/`:
  ```
  npm install @cubejs-backend/server@1.7.42 @cubejs-backend/postgres-driver@1.7.42
  ```
  `node_modules` is git-ignored; never commit it.
- `uv run pytest -q --tb=line` → all pass. 1–3 skips are normal: the live warehouse test, the live LLM test, and the client proof files.

## 3. Rules (compulsory)
- **Workflow:** plan section → failing tests (keep the output) → code → opus review → owner approval → one commit per step. Today's deadline: do not stop for a go after the failing tests, but show the failing output in your report.
- **Branches:** `step-6-offline-deletion` and `step-7-api-ui`, from `main`. Push your branches only, never `main`. The manager merges after review.
- **Commits:** author = your own name and e-mail.
- **Contracts and spec:**
  - do not change `phase_b/contracts/` or frozen spec sections;
  - spec changes are owner-approved amendments in §16 only;
  - if something is missing, stop and ask.
- **Client data and secrets:**
  - nothing client-specific in code, tests, prompts or docs (spec 0.1);
  - test only on the synthetic fixtures F-α / F-β;
  - never read or commit `.env` or secrets; never print a DSN (use `--tb=line`).
- **Tests:**
  - a test may touch only its own throw-away database (the conftest creates them);
  - only one test run at a time (a DB lock enforces it).
- **AI tiers (CLAUDE.md):** haiku for reads and test runs, sonnet for code and tests, opus for security hotspots and the final review. Report the tier per subtask.

## 4. Step 6: offline loop and tenant deletion
**Plain words:**
- The owner gives a verdict on each answer card (correct / wrong / not covered).
- A good answer can become an "approved question" (S3) after review.
- Before a new model version is published, old approved questions are replayed on version N and N+1 at the same `as_of_date`; a regression blocks the publish unless an override is logged.
- `delete_tenant` removes every trace of a client.

**Files (plan Step 6):**
- `phase_b/offline/verdict.py` (a verdict per card), `candidate.py` (F2/F3: candidate → approve / retire), `replay.py` (F4/F5: `as_of_date`, N vs N+1, publish block + logged override);
- `phase_b/admin/delete_tenant.py` (SEC-11; writes `deletion_log`);
- `phase_b/cli.py`: a thin admin CLI (approve, retire, replay, publish, logged override, delete_tenant).

**Hard requirements:**
- **`delete_tenant` runs as the admin role, never as `phase_b_owner`.**
  - **Why:** with FORCE RLS, the owner sees 0 rows, so it would delete nothing and still report success.
  - The admin DSN is used only by the CLI and the migration tools, never by the runtime API or `phase_b_app`.
- **It clears every tenant table,** including `s2_routes`, `clarify_state`, `session_turns`, `gateway_audit`, `security_audit`, `result_cache`, the indexes, S1–S5 and the LangGraph checkpoints.
  - Checkpoints are matched with `starts_with(thread_id, %s || ':')`, the tenant id as a parameter; never an unescaped `LIKE`.
  - The Langfuse tag-deletion call is made (mocked in tests).
- **An empty `tenant_id` is refused.** After the delete, assert that row counts are 0 in every table except `deletion_log`.
- **`deletion_log`** has exactly one row with **no client value** (no tenant name in clear text; use a keyed hash or an opaque id, and say which).
- **Verdicts:** one verdict per card. A verdict on card 2 does not touch card 1.
- **S3 (SEC-10):** approved questions store the plan before RLS plus `as_of_date`. An example whose literal values the user may not see is never given to B4. `retired` entries are skipped in the replay.
- **Replay:** the same `as_of_date` gives no false regression; a real regression blocks publish; an override is logged (who, when, why).
- The clean-up of expired or used `clarify_state` rows belongs to developer 2 (4f). `delete_tenant` still removes them.

**Tests that must fail first:**
- replay at `as_of_date`: no false regression;
- a regression blocks F5; an override is logged;
- a retired entry is skipped;
- an S3 example with a restricted value is not given to B4;
- `delete_tenant`: 0 rows left everywhere except `deletion_log`; `deletion_log` holds no client value; checkpoints with prefix `{tenant}:` removed; `{tenant}x:` NOT removed (prefix safety); the Langfuse call made (mock); an empty tenant refused; refused when run without the admin role;
- CLI: approve, retire, replay, publish blocked, publish with logged override.

**Skip the doc task about `phase_b-proposal.html`.** That file is not in this repo; the manager handles it.

Commit message: `Phase B step 6: verdicts, replay-gated publish and tenant deletion`

## 5. Step 7 (your part): API and test UI
**Plain words:** a small web API in front of the question flow, and a simple test page to ask questions, see "how made" and give verdicts.

**Files:**
- `phase_b/api/app.py` (FastAPI):
  - `POST /ask` → `TurnResponse`;
  - `POST /clarify`;
  - `POST /verdict`.
  - **Signed-token auth only:** it reuses B0 (`phase_b/flow/b0_auth.py`), with no other login path.
- `ui_b/app.py`: a Streamlit test client (Ask, "how made", verdict buttons, Logs) that calls the API with signed test tokens from a test role table (`b0_auth.mint_test_token`, for tests and this UI only).

**Integration:**
- `POST /ask` calls `phase_b.flow.turn.run_turn(token, question, session_id)` from Step 4c (core team).
- Until 4c is merged, use a small fake with the same signature, returning a valid `TurnResponse` built from `phase_b/contracts/response.py`. Swap it for the real one when the manager says "4c merged".

**Tests that must fail first:**
- no token, a bad token or an expired token → refused, plus one `security_audit` row;
- a verdict on card 2 only changes card 2;
- the exported trace span has only allowed fields (no question text beyond what the spec allows, no secrets, no warehouse values);
- `/ask` returns a valid `TurnResponse` (Pydantic);
- `/clarify` with another user's `clarify_state_id` is refused and audited.

Commit message for your part: `Phase B step 7: API and test UI` (the core team adds the end-to-end run later).

## 6. What you hand back (per step)
- Plain words first.
- The failing output, then the passing output; the full pytest line.
- Files changed.
- The opus review findings and fixes.
- The tier per subtask.
- Any open question.

Push your branch and tell the manager.
