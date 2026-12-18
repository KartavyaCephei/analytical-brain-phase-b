# Brief for Claude Builder: Step 3a, gateway (B9) and result cache (S5)

## Plain words first
The gateway is the single door that every warehouse query passes through. It:
- allows only one read-only `SELECT`;
- adds a row limit to the outermost query;
- caps how many statements one question may send, and refuses during data-load windows;
- times out slow queries;
- writes every statement and its parameters to an audit table;
- keeps a small result cache whose key can never mix users, parameters, model versions or data freshness.

Nothing here touches a client warehouse. Tests use the synthetic F-α / F-β Postgres fixtures and fake runners only.

## Read first
- `CLAUDE.md` (compulsory rules) and `docs/HANDOFF.md`.
- Spec: B9 (§ flow table), S5, `gateway_audit` / `security_audit` (§ stores), **SEC-1, SEC-2, SEC-4, SEC-8, SEC-12**, and the Step 3 rows of the 14.3 test table (APPROX_COUNT_DISTINCT, two cache keys, 13th statement refused, SEC-1 CTE).
- Plan: **Step 3a** (files, the tests that must fail first, the denylist addition, the commit message).
- **Reuse (read-only):** the POC gateway `C:\Kartavya_Cephei\cephei_question_flow\cephei\gateway.py`: `check_sql`, `add_row_limit`, `_last_top_level_select`, the load window, the parameters. Copy and extend for `LIMIT` dialects. Never edit the POC.
- **Existing code to build on:**
  - `phase_b/s1/runner.py`: `assert_single_select`, the function denylist, the `SqlRunner` protocol;
  - `phase_b/s1/fabric_runner.py` and `duckdb_runner.py`: the T-SQL guard and scrubbed errors;
  - `phase_b/db/connect.py`: `tenant_scope`;
  - `phase_b/config.py`: limits. No numbers anywhere else.

## Rules
- **Branch `step-3a-gateway`.** No commit until the owner approves; one commit then, with the plan's message. Do not push.
- **Tests first:** show the failing output, then the passing output. Use `--tb=line`. Run one pytest process at a time.
- **No warehouse queries** (no Fabric, no DuckDB copy). No client terms. Never read `.env`.
- **Audit and cache tables live in `phase_b`,** with `FORCE ROW LEVEL SECURITY`: a new migration, created as `phase_b_owner`, with only the grants that are needed for `phase_b_app` (follow `003_search_columns.sql`).
- **Do not change** `phase_b/contracts/` or frozen spec sections. If something is missing, stop and report.
- **Model tiers:** sonnet builds. **Opus must review `guard.py` (SEC-1)** before you report. It is a security hotspot.

## Build (plan Step 3a)
- `phase_b/gateway/guard.py`:
  - the sqlglot AST check (validate only; the executed text is the engine text plus the inserted limit, never `ast.sql()`);
  - the allowlist;
  - the function denylist, plus `nextval`, `setval`, `pg_notify`, `txid_current`, `pg_logical_emit_message`;
  - the row limit on the outermost `SELECT`: `TOP (n)` for T-SQL, `LIMIT n` otherwise;
  - refuse a set operation with `ORDER BY`.
- `phase_b/gateway/gateway.py`:
  - `run(sql, params, ...)`;
  - the statement cap per `turn_id`;
  - load windows;
  - timeouts;
  - a concurrency semaphore.
  - It runs through a runner that implements the `SqlRunner` protocol.
- `phase_b/gateway/cache.py`:
  - S5 with the SEC-4 key: `tenant_id + model_version + sql_hash + params_hash + policy_hash + data_freshness`.
- `phase_b/gateway/audit.py`:
  - `gateway_audit` rows (with the parameter values);
  - `security_audit` rows for refusals (SEC-8).

## Tests that must fail first (plan + spec 14.3)
- `APPROX_COUNT_DISTINCT` text is executed unchanged; only the limit is added.
- SEC-1 CTE: the limit goes on the final top-level `SELECT`, not inside the CTE; the statement runs.
- A set operation with `ORDER BY` is refused.
- The cache key differs when only the parameters differ (`segment_1` vs `segment_2`), and also for a different user policy, model version or freshness.
- The 13th statement in one turn is refused with `statement_cap_exceeded`.
- A query during a load window is refused.
- The parameter values are in `gateway_audit`; refusals are in `security_audit`.
- Each denylisted function is refused, on both dialects.
- RLS: a second tenant cannot read the first tenant's audit or cache rows.

## Report
- Plain words first.
- Failing, then passing output; the full pytest line.
- The files changed.
- The opus review findings and how each was fixed.
- The model tier per subtask.

Stop for the manager's review. Do not commit.
