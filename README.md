# Cephei Phase B: the question flow

Phase B answers business questions in plain English over a client's data warehouse, in a governed way: read-only, row-level security, no LLM-written SQL.

**Start here:** `docs/HANDOFF.md` (status, decisions, work split), then the spec and the plan.

## Setup
1. **Install the tools:**
   - Python 3.12+ and [uv](https://docs.astral.sh/uv/);
   - Docker Desktop;
   - Git.
   - Node 20+ only if you work on the Cube engine (Step 3b).
2. **Start the local database** (Postgres 16 + pgvector on `127.0.0.1:55452`):
   ```
   docker compose up -d
   ```
3. **Create `.env` in the repo root.** It is git-ignored; never commit it.
   ```
   STORE_DSN=postgresql://phase_b_admin:phase_b_admin_local@127.0.0.1:55452/phase_b_admin
   ```
   - This is the local admin login from `docker-compose.yml`, for local development only.
   - Optional settings are read in `phase_b/config.py`, for example the `LLM_*`, `MODEL_*` and `LANGFUSE_*` keys.
   - Leave `PHASE_B_APP_PASSWORD` unset: the tests create a random one.
   - To run the question flow (not needed for the tests), set these required settings:
     - `PHASE_B_AUDIT_HMAC_KEY` (secret, no default, at least 32 bytes after UTF-8 encoding);
     - `PHASE_B_JWT_AUDIENCE` (not blank);
     - `PHASE_B_JWT_ISSUER` (not blank).
   - If one is missing (or the key is too short), the token check stops with a configuration error.
   - A token `tenant_id` must match `^[A-Za-z0-9_-]{1,64}$`; other tenant ids are refused.
4. **Install the packages:**
   ```
   uv sync
   ```
5. **Run the tests:**
   ```
   uv run pytest -q --tb=line
   ```
   - Expected result: all pass, with 1–3 skipped (live warehouse, live LLM, and client proof files that exist only where client data is allowed).
   - Use `--tb=line` so that no connection string is printed.
   - Only one test run at a time: a database lock enforces this.

## Folders
| Path | What it is |
|---|---|
| `docs/specs/` | The spec: **what** to build (frozen; changes only as §16 amendments). |
| `docs/plans/` | The plan: **how**, step by step. |
| `docs/research/` | Gate evidence. |
| `docs/HANDOFF.md` | Status, decisions, who builds what. |
| `phase_b/config.py` | Every limit and setting. No numbers live elsewhere in the code. |
| `phase_b/contracts/` | Pydantic contracts: model extension, IR, plan, run, response. Shared by everyone; change only with an amendment. |
| `phase_b/db/` | Migrations (RLS schema), roles, connections. |
| `phase_b/s1/` | Semantic-model loader, publish, read-only warehouse runners (Postgres, Fabric/T-SQL, DuckDB). |
| `phase_b/index/` | Member cards, value index (S2), approved questions (S3), policy resolver. |
| `phase_b/flow/` | Question-flow steps (B2 normalize, B3 retrieve; more to come). |
| `scripts/` | Proof, dry-run and publish commands (client-neutral). |
| `tests/` | Tests. Fixtures F-α and F-β build synthetic warehouses in throw-away databases. |
| `tests/gate_engine/` | Cube gate scripts and server (`node_modules` is not in git; see `docs/HANDOFF.md`). |
| `tenants/`, `logs/`, `exports/` | Git-ignored. Client facts live only here, on machines that are allowed to hold them. |

## Working rules (short; full list in `CLAUDE.md`)
- **Order of work:** spec → plan → failing tests (show the output) → code → review → owner approval → one commit per step.
- **Client data:**
  - nothing client-specific in code, tests, prompts or docs;
  - warehouses are read-only, and every query goes through the gateway;
  - live warehouse queries cost money, so use the synthetic fixtures.
- **Secrets:** never print or commit them.
- **Tests:** a test may touch only its own throw-away database.
