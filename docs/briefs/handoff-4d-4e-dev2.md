# Handoff: Step 4d and 4e (developer 2), 19 Dec 2026

The work stops here because developer 2 is close to the usage limit. Nothing in this report is committed or pushed.

## Where the work is
- **Folder:** `D:\analytical-brain-phase-b`.
- **Branch:** `step-4d-shape-visuals`. It has no upstream link, so a push cannot land on main by mistake.
- **Base:** main `40c73db` (fast-forwarded; it includes 3c, 4c, step 6 and step 7).
- **State:** all 4d and 4e work is uncommitted in that folder.
- **Environment:** `.venv` is Python 3.12.16 again. Codex had recreated it with 3.15 and no packages; it was repaired with `uv sync --python 3.12 --frozen`.
- **Docker Desktop is down**, so the database tests and the full suite were not run after the last changes.

## Done
**Fix branch** `step-4a-failopen-fixes` (`bc48ebe`, `db3371b`): pushed and merged into main earlier.

**Step 4d (B10 shape and visuals)**
- **Files:** `phase_b/flow/b10_shape.py`, `phase_b/flow/visuals.py`.
- **Config:** new `Limits` keys `max_share_slices = 7` and `suggestion_min_similarity = 0.3`.
- **S2:** `phase_b/index/s2.py` now passes the similarity floor as a bound SQL parameter. The hard-coded 0.3 is gone.
- **Cap code:** `CAP_CODE` lives in `phase_b/gateway/turn_counter.py`, where main raises the cap refusal; B10 imports it.
- **Real calc:** B10 uses the real `phase_b/engine/calc.py` through a recording spy (Codex task C1). It does no calculation itself.
- **Review fixes done:**
  - H1: a share without a real denominator gets `error` / `share_denominator_missing` and is never drawn as a donut.
  - H2: a non-ok run is returned unchanged, with no statements.
  - M3: no statements for failed cross-view sides.
  - M5: partial periods use the tenant-local date.
  - M7: Case 2 merges only on the same unit, dimension and grain.
  - L1, L2, L5, and one definition of the key helpers.
- **Tests:** `tests/test_step4d_b10_shape.py`, `tests/test_step4d_visuals.py`, `tests/test_step4d_config.py`, plus fixtures `tests/fixtures/world4d_*.py` and `fake_calc.py`.

**Step 4e (B12 narrate, B13 number check)**
- **B12:** `phase_b/flow/b12_narrate.py`.
  - One LLM call per data or why card, and none for empty, `distinct_values`, acknowledgment or `catalog_overview` (spec 7.6).
  - Token limits from config; one retry; then `NARRATIVE_NOTICE`.
  - Follow-ups only from allowlisted member ids, without PII fields.
  - The turn summary uses only verified headlines.
- **Shared quoting:** new `phase_b/llm/quote.py`, used by B4, `llm/tools.py` and B12. It escapes every `<` and `>`, including lookalike characters (SEC-13). New config key `narrative_prompt_rows = 3`.
  - `tests/test_step4a_b4_plan.py::test_b4_wrappers_escape_closing_tags_like_tool_output` changed: it pinned the old, weaker escaping.
- **B13:** `phase_b/flow/b13_check.py` (Codex task C2, two rounds).
  - It parses numbers with Babel and applies the 9.3 tolerance.
  - It handles compact scales, the unit symbol, raw ids, years, question numbers, signs, the Unicode minus, and cross-view `card_result`.
- **Tests:** `tests/test_step4e_b12_narrate.py`, `tests/test_step4e_b13_check.py`, `tests/test_step4e_quote.py`, plus fixtures `tests/fixtures/world4e_*.py`.

**Plan doc** `docs/plans/2026-12-17-phase-b-plan.md` (uncommitted change):
- the Step 4d detailed plan with the owner answers;
- the Step 4e detailed plan with its questions;
- the 4f notes: the F2 mixed-view card, and the dropped-filter HowMade rule.

## Test evidence (last runs; no database; `--noconftest`)
- All 4d and 4e tests on merged main: **824 passed**. Log: `logs/step4de_merged_main.txt`.
- B13 round 2: 48 failed first, then **98 passed**. Logs: `logs/step4e_b13_round2_*.txt`.
- Real calc (C1): 156 failed first, then **614 passed**. Logs: `logs/step4d_realcalc_*.txt`.
- B12 plus the quoting fixes: 160 failed first, then **344 passed**. Logs: `logs/step4e_b12fix_*.txt`.
- The last full suite (before the real-calc switch and the main merge) gave 2126 passed, 3 skipped. Log: `logs/step4d_full_suite.txt`.

## Remaining
0. **The interface change (the owner approved proposal 1–4) is half done.**
   - The brief is `logs/codex/C3_4d_interfaces.md`.
   - The failing tests are written:
     - new: `tests/test_step4d_interfaces.py`;
     - edited: `tests/test_step4c_steps.py`, `tests/test_step4c_turn_e2e.py`.
   - Failing run: 8 failed, 1 passed, 15 errors, all for the expected reasons. Log: `logs/step4d_interfaces_failing.txt`.
   - Still to do:
     - implement `steps.py`, `turn.py`, and the `ShapedRun` import in `b10_shape.py`;
     - the opus review of `turn.py`;
     - commit and push.
   - Codex reached its limit before writing the code.
   - Note: `.venv` needed `uv sync --python 3.12 --frozen` to get `langgraph`.
1. **Background: the 4c interfaces do not carry the result rows** (the owner approved the fix, see item 0).
   - No contract holds rows: `QueryRun`, `RowsMeta` and `TableSpec` are metadata only.
   - `turn.py:214` passes the rows into `ShapeStep.shape`, but gets back only a `QueryRun`. So `NarrateStep.narrate(ctx, card, runs)` and `NumberCheckStep.check(narrative, runs)` never see rows.
   - B13 (spec 9.3) and B12 need the rows. Card visuals also need the shaped rows, and no 4c step builds them.
   - A cache inside the step objects is unsafe: the steps are shared across turns, run ids repeat, and `narrate` and `check` get no turn id.
   - **Proposal (no contract change):**
     - `ShapeStep.shape` returns the 4d `ShapedRun`.
     - `narrate` and `check` get `shaped: dict[run_id, ShapedRun]`.
     - A new `CardVisualsStep` builds the card visuals.
     - B10's own `shape_card` is dropped, because 4c's `run_crossview` already computes the cross-view values.
   - Someone must edit `phase_b/flow/steps.py` and `turn.py`, then write the 4d `ShapeStep` adapter and the 4e `NarrateStep` and `NumberCheckStep` adapters.
2. **The opus review of C1** (the real-calc switch, written by Codex) was stopped before it finished. Re-run it.
3. **With Docker up:** run the 15 B4 database tests, `tests/test_step4d_config.py`, `tests/test_step3c_crossview.py`, then the full suite.
4. **Commits** (owner approval needed): one commit per step. The 4d files go to `step-4d-shape-visuals`; the 4e files go to a new 4e branch made from it.
5. **No migration** is needed for 4d or 4e.

## Open owner questions
- **4d:**
  - The real `calc.partial_periods` marks only the bucket that holds today. Gap-filled buckets after `data_as_of` are not flagged.
  - Name of the error code: `share_denominator_missing`.
  - Purpose of the counted live-lookup statement: it is not recorded as a run.
  - A run dropped by dedupe has no trace.
  - A new key `max_value_suggestions`: B10 now borrows `catalog_max_results`.
  - Per-row derived values for diverging bars.
- **4e:**
  - Q2 token estimate (`ceil(words * 1.3)`).
  - Q3 notice text.
  - Q4 Top-N numbers.
  - Explain cards: definition numbers always fail B13.
  - Follow-ups use member ids, not manifest labels.
  - The headline has no length limit.
  - Is "down 5%" allowed for -0.05?
  - Date formats other than ISO.
  - Is 1,250,000 inside "1.2 M"?
  - The summary is checked against the union of runs.
  - The headline is the first row.
  - `narrative_prompt_rows` to confirm.
- **4f (developer 3):** the dropped-filter text needs a `HowMade` field (`filters_dropped`, a contract amendment) or a line in `filters_applied`. B6 marks `no_match` but nothing drops the value yet.

## Codex notes (if Codex continues)
- The briefs and reports are in `logs/codex/`.
- Codex's sandbox cannot run the project's Python, so Codex writes code only and a developer runs its tests.
- Codex must never run `uv`: its `uv run` recreated `.venv` with the wrong Python.
