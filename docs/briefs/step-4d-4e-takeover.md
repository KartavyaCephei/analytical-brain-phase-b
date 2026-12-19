# Brief for Claude Builder: take over Steps 4d and 4e from developer 2

## Plain words first
Developer 2 stopped at their usage limit. 4d (shape and visuals) and 4e (narrate and number check) are mostly built, but:
- **a blocking gap:** 4c's steps never receive the result rows. The owner-approved fix is half done: the failing tests exist, the code does not;
- **parts were written by Codex and are not reviewed** (C1: the switch to the real `calc.py`; C2: the B13 number check);
- **the database tests and the full suite have not run** since the last changes.

Your job: finish the interface change, review everything, run all tests, and produce clean commits. Builder already owns `turn.py`/`steps.py` (4c), so you are the right owner.

## Read first
- `CLAUDE.md`, `docs/HANDOFF.md`.
- **`docs/briefs/handoff-4d-4e-dev2.md`** (developer 2's handoff: the file list, the tests, the open questions).
- The 4d/4e plan sections in `docs/plans/` (on the branch).
- **Spec:** 7.6 (which cards get a narrative), 9.3 (the B13 tolerance and parsing rules), section 10 (visuals), 12.2–12.4, SEC-13.

## Get the code
- `git fetch origin`, then check out `step-4d-shape-visuals`. Developer 2 pushes it with commits marked "WIP – not reviewed, not for merge".
- If the branch is missing, stop and tell the manager.
- Then **merge the latest `main`** into it. It must include Step 5 work if yours is merged by then; otherwise merge `main` again later.

## Rules
- Use the branch above for 4d. Create `step-4e-narrate-check` from it for the 4e commit (one commit per step).
- **The interface change first:** the failing tests already exist (`tests/test_step4d_interfaces.py`, plus the edited `test_step4c_steps.py` and `test_step4c_turn_e2e.py`). Confirm they fail for the stated reasons, then implement.
- `--tb=line`; one pytest run at a time; Docker must be up; no client terms; never read `.env`.
- **Never run Codex's `uv` commands.** Use `uv sync` with Python 3.12 only.
- **Do not change `phase_b/contracts/`.** No migration is needed.
- **Model tiers:**
  - haiku: runs;
  - sonnet: the adapters and fixes;
  - **opus: the `turn.py` change (graph hotspot), the review of C1 and C2 (Codex code), the review of the edited SEC-13 escaping test, and the final review.**

## Do, in order
1. **The interface change (owner-approved, no contract change):**
   - `ShapeStep.shape` returns `ShapedRun` (run + rows);
   - `turn.py` keeps `shaped_by_run` for the card;
   - `NarrateStep.narrate(..., shaped)` and `NumberCheckStep.check(narrative, runs, shaped)`;
   - a new `CardVisualsStep.build(ctx, card, shaped)` → `(kpi_cards, charts, tables, overflow_tables)`, called before narrate;
   - drop B10's own `shape_card` (4c's `run_crossview` already computes the cross-view values).
   - **Rows live only in memory for that turn.** Never store them in S4 or write them to traces (test this).
2. **The adapters:** the 4d `ShapeStep` + `CardVisualsStep`; the 4e `NarrateStep` + `NumberCheckStep`. Wire them into `TurnDeps` in place of the fakes.
3. **Opus reviews:**
   - C1, the real-calc switch (re-run; it was stopped);
   - C2, B13;
   - the edited `test_b4_wrappers_escape_closing_tags_like_tool_output`. Confirm the new quoting is strictly stronger and that no test was weakened.
4. **The database tests, then the full suite:** the 15 B4 database tests, `tests/test_step4d_config.py`, `tests/test_step3c_crossview.py`, then everything.
5. **The open owner questions in the handoff:** answer the ones with a clear spec answer yourself and say which spec line. List the rest for the manager in one table, with your recommendation.

## Report (stop before committing)
- Plain words first.
- The failing output, then passing; the full pytest line.
- Files changed; the opus findings (C1, C2, the escaping test, `turn.py`) and fixes; the tier per subtask.
- The owner-question table.
