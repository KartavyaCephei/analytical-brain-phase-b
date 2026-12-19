# Phase B handoff

Read this file first (AI agents: `AGENTS.md` → `CLAUDE.md`), then `README.md`, the spec, and the plan. This repo is client-neutral: client facts never go into git.

## 1. What Phase B is
- **The product:** a business user asks a question in plain English. Phase B answers with numbers, a chart and a "how made" note.
- **How it answers:** the LLM never writes SQL. It fills a structured form (the IR, spec 8). Code turns the IR into SQL through Cube Core and a read-only gateway.
- **Where the client's meaning comes from:** a semantic model (Ossie YAML + the CEPHEI extension, spec 4). It is published per client into our store.
- **Isolation:** every client is isolated by Postgres row-level security and by row policies in every warehouse query.

## 2. Documents
| File | What it is |
|---|---|
| `docs/specs/2026-12-17-phase-b-spec.md` | **What** to build. Frozen at rev 3. Changes only as owner-approved amendments in §16 (1–9). |
| `docs/plans/2026-12-17-phase-b-plan.md` | **How**, step by step (0–7): files, tests that must fail first, commit message. |
| `docs/research/2026-12-17-gate-o4-results.md` | Gate G evidence (Cube cache, drill-across). |
| `CLAUDE.md` | Compulsory working rules. |

## 3. Status
| Step | Status |
|---|---|
| 0, 1: platform, RLS schema, S1 contracts, loader | done |
| 2: indexes and retrieval (B2, B3) | done |
| Gate G: Cube cache and drill-across | done (synthetic fixtures) |
| 1b: read-only warehouse runners, T-SQL loader checks, publish script; a real client model is published on the owner's machine | done |
| 3a–7 | to do |

Tests: all pass; 1–3 tests skip on machines without live access or client files (live warehouse, live LLM, client proof files).

## 4. Key decisions (details in spec §16)
- **Engine:** English only. Cube Core behind a `SemanticEngine` interface.
- **Cube cache (amendment 7):** off on every request. Cross-view compares use SQL CTEs plus "Form C" (`UNION ALL`, then `GROUP BY` the keys).
- **Roles (amendment 6):** one policy resolver. Grants combine with OR. Deny rules combine with AND. No grant means the user sees nothing.
- **Client data is accepted as it comes (amendment 8):** rows are never removed. Known repeated rows are declared, and answers disclose them.
- **Loader time limit (amendment 9):** 300 s per statement. Questions keep 10 s.
- **Live warehouse queries cost money.** Build and test on the synthetic fixtures (F-α, F-β).

## 5. Work split: both developers work at the same time
**The issue, simply:** the engine chain (3a → 3b → 3c) is one long chain, so one person builds it. Everything else is built against the contracts in `phase_b/contracts/`, with fakes for the engine. That lets the second developer start at once and never wait.

| Core team | Second developer |
|---|---|
| 3a: gateway, caps, cache, audit | 4a: LLM interface, test adapter, B4 plan, B0 auth, B1 load |
| 3b: Cube engine, RLS, the 5 Gate G conditions | 4b: clarify, resolve (calendar), validate |
| 3c: cross-view compare (Form C), calculations | 4d: shape and visuals |
| 4c: LangGraph graph (joins everything) | 4e: narrate and number check |
| 7: end-to-end run on the real client model | 4f: answer, session, traces → **developer 3** (see `docs/briefs/dev3-step-4f.md`) |
| | 5: why loop (against an engine fake) |
| | 6: offline loop, tenant deletion → **developer 3** (see `docs/briefs/dev3-step6-and-api-ui.md`) |
| | 7: API + minimal UI → **developer 3** |

**Rules for both:**
- **Do not change the contracts** (`phase_b/contracts/`) or the spec without an owner-approved amendment. If something is missing, raise it.
- **One step means one branch and one commit,** after review and owner approval.
- **Integration happens in 4c and 7.** That is when the fakes are replaced by the real engine.

## 6. The second developer has no client access
- No warehouse login, no `tenants/` folder, no data copy. Build and test only on F-α / F-β; the tests create them.
- No client terms anywhere in the code (spec §0.1).

## 7. Not in this repo
- **The POC** (`cephei_question_flow`): plan lines that say "Reuse:" point to it. Ask the owner for files if needed.
- **Cube `node_modules`** (needed by everyone: the step 3b tests start a real Cube server; Node 20+). Run this in **both** `phase_b/engine/cube/server/` and `tests/gate_engine/cube/`:
  ```
  npm install @cubejs-backend/server@1.7.42 @cubejs-backend/postgres-driver@1.7.42
  ```
  `node_modules` is git-ignored; never commit it.
  If `node_modules` is a junction, remove it only with `cmd /c rmdir`.

## 8. Open items
- **N5:** S3 time filters are not checked against user policy (`phase_b/index/s3.py:93`). Step 3.
- **Step 4a:** measure partial-name recall. The values 120 and 0.70 stay provisional until Step 7.
- **Form C on T-SQL:** check it with a small, owner-approved live run.
- **Step 4f:** the amendment-8 disclosure in `HowMade`.
- **Step 7:** re-measure the repeated-row counts live before go-live.
- **3a (4c):** check a load window that crosses midnight UTC (for example 22:00-02:00) end to end; the per-turn statement cap is counted in one process only, which needs a shared counter when several workers run.
- **1b:** cap the retries after a Fabric sign-in failure (FA004) and never retry the checks themselves; the 300 s statement timeout applies to the loader only (spec §16 amendment 9) and question-time queries keep 10 s.
- **4c:** unify `policy_hash` between B1 (4a) and the 3b/3a cache key, so the S5 key always carries the policy the engine applied.
