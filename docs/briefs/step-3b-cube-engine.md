# Brief for Claude Builder: Step 3b, Cube engine (B8) with RLS, NULL rule and tenant calendar

## Plain words first
- The semantic model (Ossie + CEPHEI) is our master record. Cube Core never reads it.
- This step builds the **translator**: published model → Cube model in memory, and IR → Cube query.
- It also builds the security layer that adds each user's row policy to every query, and a strict checker that proves the policy is inside every part of the SQL.
- Cube's own cache stays off on every request (Gate G).
- Tests run only on the synthetic F-α / F-β fixtures (local Postgres). No client warehouse.

## Read first
- `CLAUDE.md` and `docs/HANDOFF.md`.
- **Spec:** B8, sections 7 and 7A, **SEC-3, SEC-5, SEC-9, SEC-12**, the 14.3 Step 3 rows, and §16 amendments 6 (role scope), 7 (Gate G: the 5 conditions) and 8–9.
- **Plan:** Step 3b (files, tests that must fail first, the live-lookup coverage addition) and the Gate G requirements under it.
- **Reuse:**
  - `tests/gate_engine/cube_model.py` and `cube/server.js`, from Gate G;
  - `docs/research/2026-12-17-gate-o4-results.md`;
  - `phase_b/gateway/` (3a: every engine statement goes through it);
  - `phase_b/index/policy.py` (the one policy resolver; do not duplicate it).

## Rules
- **Branch `step-3b-cube-engine`** from `main`. No commit until the owner approves; one commit then, with the plan's message. No push.
- **Tests first:** show the failing output, then passing. Use `--tb=line`. Run one pytest process at a time.
- **No client warehouse, no client terms.** Never read `.env`.
- **Do not change `phase_b/contracts/` or frozen spec sections.** If something is missing, stop and report.
- **Model tiers, through subagents:**
  - haiku: reads, test runs, git and grep;
  - sonnet: tests and translator code;
  - **opus writes or reviews `rls.py` and `sql_checks.py`** (SEC-3 hotspots) and does the final review.
  - Report the tier per subtask.
- **Cube `node_modules`:** `tests/gate_engine/cube/node_modules` is a Windows junction. Never delete it recursively (`cmd /c rmdir` only).

## Build (plan Step 3b)
- `phase_b/engine/base.py`: the `SemanticEngine` interface.
- `phase_b/engine/cube/translate.py`:
  - the S1 manifest → Cube model (in memory, through `repositoryFactory`);
  - IR v1 → Cube query;
  - additivity becomes measure types;
  - the tenant `week_start` goes to the dialect.
- `phase_b/engine/cube/server/`: the Node service, taken from the Gate G server, with:
  - `contextToAppId` and `contextToOrchestratorId` = `(tenant_id, model_version)`, never `STANDALONE`;
  - a pool size equal to the parallel limit;
  - an allowlisted child environment (no admin DSN);
  - the process stopped by its own PID on start-up failure.
- `phase_b/engine/rls.py`:
  - grants combine with OR inside parentheses, deny rules combine with AND, through `policy.py`;
  - zero roles are refused;
  - a missing tenant is refused (never a default);
  - every view in a query gets its own policy.
- `phase_b/engine/sql_checks.py`: the full SEC-3 AST check. It must match:
  - the table alias;
  - the bound parameter value;
  - the exact predicate structure, not a substring;
  - on every fact-reading CTE and subquery.

  The stitch CTEs `u` and `stitched` (Form C, Step 3c) are allowed.
- `phase_b/engine/cube/live_lookup.py`: the Step 2 `LiveLookup` protocol through Cube.
  - It applies the user's row policy **and deny rules**. Step 4a's deny test proved only the routing; real enforcement is here.
  - `LIMIT live_lookup_limit`, timeout `live_lookup_timeout_seconds`.
- **The engine adapter is the single choke point** that sets `cache: "no-cache"` in the REST request body on every Cube request.

## Tests that must fail first (plan + spec 14.3 + amendment 7)
- The policy predicate is present in both CTEs of a compare.
- Grants and deny SQL: `AND (g1 OR g2) AND NOT (...)`; zero roles refused; missing tenant refused; a second view in one query gets its own policy.
- `not_in` with NULL rows gives the same count on both dialects (blanks kept); NULL is stripped from the SQL list.
- Sunday weeks on F-β.
- **Gate G condition 1:** a caller that omits the cache flag still gets fresh data after a data load.
- **Gate G condition 2:** two identical concurrent requests give no stale data and no cross-policy rows.
- **Gate G condition 3:** cross-tenant isolation; `contextToAppId` and `contextToOrchestratorId` per `(tenant, model_version)`.
- **The O4(a) cross-user test:** user 1 then user 2 never share rows.
- **SEC-9:** an unfiltered share keeps the RLS, time and view filters.
- `schema_drift` status.
- **The SEC-3 checker refuses:**
  - the predicate moved into `ON`;
  - a wrong alias;
  - a wrong value;
  - a substring look-alike;
  - a missing predicate in any CTE.
- **Live lookup:** the limit, the timeout, a non-equality grant (`neq`, `gte`) and a deny rule applied in the lookup SQL.

## Report
- Plain words first.
- Failing, then passing output; the full pytest line.
- Files changed.
- Opus review findings and fixes.
- Tier per subtask.
- Open points for 3c and 4c.

Stop for the manager's review. Do not commit.
