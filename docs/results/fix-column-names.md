# Fix: column names in `phase_b/engine/cube/translate.py`

24 Dec 2026, Dev 2. Branch `fix-column-names`, from `onboarding-items` at `f5b8200`.
State: **built. Ready for the review of the lead.**

**ROOT CAUSE 1:** the mark that `_cubeify` leaves for a column held the NAME of the column, and `_MARK` read only letters, digits and "_", so a name with a space was never replaced by `{CUBE}."..."`.
**ROOT CAUSE 2:** `_pk_sql`, the text of a join, and also the key part of `_guard_measures` (not in the task, same fault) used the NAME of a field as the column, while the loader checks the EXPRESSION of the field.

Evidence before the fix, with the real engine: field `seg_id` has the expression `"seg ref"`, and a column `seg_id` with other values exists. The query gave a wrong number and no error.

| tier | before | right (hand-written SQL) |
|---|---|---|
| tier_1 | 121123.07 | 121617.22 |
| no value | 150597.83 | 149824.80 |

## Change
- A mark now holds the position of the name, not the name.
- One new function, `_field_sql`, gives the SQL of a field from its expression. The key, both sides of a join and the currency / unit check use it. A calculation (`a + b`) gets parentheses.

## Tests
`tests/test_fix_column_names.py`, Postgres and SQL Server. Before the fix: 22 failed, 4 controls passed. After: all 27 pass (one test was added with the fix).

SQL of the models that work today: the Cube model of all 13 test models, for Postgres and SQL Server (26 texts), is the same before and after, byte for byte.

| Run, on `f5b8200` | Result |
|---|---|
| `test_fix_column_names` | 27 passed |
| `test_v11_companies`, `test_items_levels*` | 56 passed |
| `test_step3b*` | 180 passed |

- The failing run was made on `501b54c`. `translate.py` is the same file in `f5b8200`. The passing runs and the comparison of the SQL were made on `f5b8200`.
- The full suite of the repository was not run.

## Open points
- `_qcol` does not escape `]` in a SQL Server column name. Not in the task; not changed.
- SQL Server is tested on the text of the SQL only. No SQL Server runs here.

## Which model did what
- **Sonnet:** the failing tests. **Opus:** the correction, one test, the comparison of the SQL, the test runs, this file. Haiku was not used: the runs were single commands.
