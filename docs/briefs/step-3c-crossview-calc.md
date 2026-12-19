# Brief for Claude Builder: Step 3c, cross-view compare and calculation rules

## Plain words first
- **Cross-view compare.** Users ask things like "sales vs targets by month", where the two numbers live in different views. Each side is added up on its own, with its own security, filters and time range. The sides are then joined on the shared keys with **Form C**:
  - `UNION ALL` of the sides into a CTE `u`;
  - then `GROUP BY` the keys into a CTE `stitched`.
  A key missing on one side stays empty (NULL), never 0.
- **Calculation rules.** Percent change with correct signs, share of total, top N with a remainder row, filling gaps in time series, and partial periods.
- **T-SQL fix.** The SEC-3 checker cannot yet read how Cube writes T-SQL parameters (`@_1`, `@_2`, ...), so today every Fabric query is refused. It must match each placeholder to the bound value by exact position.
- Tests use only the synthetic F-α / F-β fixtures. No client warehouse.

## Read first
- `CLAUDE.md` (note the new workflow line) and `docs/HANDOFF.md`.
- **Spec:**
  - 7A (7A.1–7A.5): the 4-case dispatch, the closed operator set, the execution order;
  - 12.2–12.4: the calculation rules and sign rules;
  - SEC-1, SEC-3, SEC-9, SEC-14;
  - the 14.3 rows #1–#11, R1, #16, #17;
  - §16 amendment 7 (Form C exactly as written) and amendment 8.
- **Plan:** Step 3c and its notes:
  - Form C tests;
  - side-truncation detection;
  - T-SQL `@_n` by exact index;
  - reversed `between` fails closed;
  - semi-additive measures.
- **Code from 3b:**
  - `phase_b/engine/` (`translate.py`, `rls.py`, `sql_checks.py`, `engine.py`);
  - `phase_b/gateway/`;
  - `phase_b/index/policy.py`.
- Gate G evidence: `docs/research/2026-12-17-gate-o4-results.md`.

## Rules
- **Branch `step-3c-crossview-calc`** from `main` (which has 3a and 3b).
- **STOP after writing the failing tests:** show the failing pytest output in a report and wait for "go" before writing implementation code.
- No commit until the owner approves; one commit then. Do not push.
- `--tb=line`, one pytest process at a time. No client terms. Never read `.env`.
- **Do not change `phase_b/contracts/` or frozen spec sections.** If something is missing, stop and report.
- **Model tiers, through subagents:**
  - haiku: reads, test runs, git and grep;
  - sonnet: `calc.py` and tests;
  - **opus: `crossview.py` (SQL correctness hotspot), the `sql_checks.py` T-SQL change, and the final review.**
  - Report the tier per subtask.

## Build
- **`phase_b/engine/crossview.py`:**
  - the 4-case dispatch (scalar; aligned grouping; unaligned with per-view totals; refused row-level unaligned math → `no_shared_dimension`);
  - the closed operator set: `diff`, `abs_diff`, `pct_diff`, `ratio`, `sum`, with the unit rules → `unit_mismatch`, `non_additive_op`;
  - authorization for each side (SEC-14): a denied side is refused loudly, and there is no partial math;
  - Form C stitching:
    - `CAST(NULL AS <type>)` for the other side's measures;
    - integer `in_a` / `in_b`;
    - `MAX()` per key;
    - NULL keys match;
    - `keep_null` (default) or `zero_fill`;
    - no top-level set operation in the outer `SELECT` (SEC-1);
  - grain roll-up (finer side rolled up and disclosed; `cannot_prorate_grain`; `incompatible_grain`);
  - the truncation guard: each side keeps its own row limit, so detect a cut side → `cross_fact_truncated_v1_1` when only a Python merge is possible.
- **`phase_b/engine/calc.py`:**
  - `pct_diff` sign rules and `negative_baseline_mode` ("sign change", "new (baseline was 0)"; never −300%, never Infinity%);
  - share computed before top N, plus the remainder row;
  - gap fill;
  - partial periods.
- **`phase_b/engine/sql_checks.py`:**
  - T-SQL `@_n` placeholders matched to the bound list by exact index;
  - a reversed `between` (low > high) fails closed;
  - the stitch CTEs `u` / `stitched` are allowed, and every fact-reading side CTE is checked.
- **Semi-additive measures:** support as far as the spec allows in v1 (`last`); others stay refused as in Step 1.
- **The `between` value order:** keep the ordered values in `policy.py`, so `rls.py` no longer rebuilds them (3b note).

## Tests that must fail first
- spec 14.3 #1–#11, R1, #16, #17;
- **Form C:**
  - equals the reference for a single key, a composite key with partial NULLs, and a missing side;
  - a present key with a NULL measure is told apart by `in_a` / `in_b`;
- **truncation:** a cut side is detected;
- **SEC-14:** user allowed on view A and denied on view B → B refused, no diff or ratio;
- **SEC-3 on stitched SQL:** the policy is in every side CTE; `u` / `stitched` are allowed; a missing predicate in one side is refused;
- **T-SQL:**
  - `@_n` mapped by exact index (a swapped order is refused);
  - a reversed `between` is refused;
  - a valid Fabric-style statement passes (SQL text only; no warehouse);
- **both dialects** for every SQL-shape test.

## Report (two stops)
1. **After the failing tests:** the failing output and the test list. Wait for "go".
2. **After the implementation:**
   - plain words first;
   - the passing output and the full pytest line;
   - files changed;
   - opus review findings and fixes;
   - tier per subtask;
   - notes for 4c.
