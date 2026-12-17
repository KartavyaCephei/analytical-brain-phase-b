# Cephei Phase B: the question flow

This folder holds **only** Phase B. It is local work: there is no remote, and nothing is pushed.

## Every file and folder
| Path | What it is |
|---|---|
| `README.md` | This map. |
| `CLAUDE.md` | Rules for the assistant (owner rules, workflow, model tiering). |
| `pyproject.toml`, `uv.lock` | Python project and pinned packages (`uv sync`). |
| `docker-compose.yml` | Our own local Postgres 16 + pgvector (port 55452). |
| `.env` | Local settings (git-ignored). Only the local database login. |
| `.gitignore` | Keeps `.env`, `tenants/`, `logs/` and `exports/` out of git. |
| `docs/specs/2026-12-17-phase-b-spec.md` | **What** to build. Frozen, revision 3. |
| `docs/plans/2026-12-17-phase-b-plan.md` | **How**, step by step (steps 0–7). |
| `phase_b/` | The product code. |
| `phase_b/config.py` | Every limit and setting (no numbers elsewhere in the code). |
| `phase_b/db/migrations/001_schema.sql` | Our tables and the row-level security rules. |
| `phase_b/db/migrate.py` | Creates the roles and the database, and applies the migrations. |
| `phase_b/db/connect.py` | Connects as the limited app user, and runs work inside one tenant. |
| `phase_b/index/meta.py`, `phase_b/startup.py` | Startup check: the embedding model must match the index. |
| `tests/` | The tests (`uv run pytest`). |
| `tenants/` | (created later, git-ignored) the hand-filled client context. |
| `logs/` | (created later, git-ignored) run logs. |

## Commands
- Start the database: `docker compose up -d`
- Install the packages: `uv sync`
- Run the tests: `uv run pytest -q`

## Related folders (read-only references, never changed from here)
- `C:\Kartavya_Cephei\cephei_question_flow`: the POC. The spec and plan call it `cephei/` (code), `tests/gate_engine/` (engine gate) and `docs/...` (design page, research, gate results). Code is copied from it only when a plan step says "reuse".
- The onboarding repo (Phase A, another developer): not touched in any way (no clone, pull, push or commit).
