# Step 16 (server): dashboards and watchlist

24 Dec 2026, Dev 2. Branch `items-16`, base `onboarding-items` at `501b54c` (not merged with a newer version, as asked).
State: **built. Ready for the review of the lead.**

## 1. Tests

| Run | Result |
|---|---|
| `tests/test_ui_boards.py` | 73 passed |
| `tests/test_ui_watch.py` | 89 passed |
| All of `test_ui_*`, `test_step7_api*`, `test_step6_delete_tenant`, and also `test_step0_platform`, in one run | **314 passed**, 0 failed, 274 s |

- The parts ran one after the other, not at the same time: the lock of the test database allows one run.
- The full suite of the repository was not run.

- Before the build, with your changes in the tests: boards 61 failed and 5 passed (row security and "delete a client": the tables were there already); watchlist 87 failed and 2 passed (the same reason). No setup errors.
- One test of the watchlist uses the real engine and gateway and compares with hand-written SQL: a limited user gets the value of the limited rows.
- Changed old files: `phase_b/api/app.py` (list of routers) and `tests/test_step6_delete_tenant.py` (lists of tables). No other old file.

## 2. What is built

| File | Content |
|---|---|
| `db/migrations/016_boards_watch.sql` | `boards`, `user_preferences`, `watch_rules`; forced row security with tenant and user |
| `contracts/ui_pages.py` | Requests and replies |
| `db/boards.py`, `db/watch.py` | Storage. The writes of one user run one after the other (a lock in the transaction) |
| `flow/watch.py` | What a user may watch; value, state, difference, bar. One function writes numbers (`_text`), one converts percent (`_from_typed`) |
| `api/routes_boards.py`, `api/routes_watch.py` | The routes |

All your answers and changes are built and tested.

## 3. Connection points for the lead

| Function | Notes |
|---|---|
| `routes_boards.titles_of(ctx, view_ids) -> dict[str, str]` | On create and save it is called inside the transaction, with the ids of new tiles only, and must open its own connection. Until connected: no view is known |
| `routes_boards.drop_views(conn, ctx, view_ids)` | In the transaction of the delete. Gets no `std:` id. An `x:` id is passed on, because your answer names only `std:` |
| `routes_watch.run_plan(ctx, plan) -> float or None` | `plan` is a `PlannedSubQuestion`. It must go through B6 (`resolve_ir`), as in the test with the real engine. A percentage is a fraction (0.12). Until connected: each rule is `unavailable` |
| `flow/watch.py`, `_text` | The place for `flow/number_text.py` |

If a single view can be deleted later (not only with its board), that delete must take the same lock (`db/boards._one_writer`). Else a view can go between the check and the save.

## 4. Questions and open points
1. **Limits from 10,000 up are shown short.** `number_text` writes 95,250 as "95.25 K". The sample data of Dev 4 shows "€95,000". For a limit that the user typed, the full number is clearer. Shall `limit_text` be the full number?
2. **`unit_label` of money** is the code ("USD"), as in the sample data of Dev 4. The texts show the symbol ("$").
3. **`negative_format: parentheses`** of a client is not used: `number_text` does not use it either.
4. **A failed run** has the message "This rule could not be checked now." Hidden and gone have "This rule is not available. You can delete it."
5. **NUL character** in an id or a title gave 500 in the first build. Now: 404 in an address, 422 in a body. The other routes of the API with an id in the address may have the same fault; not checked.
6. A removed tile (a save, not a delete of the board) leaves its saved view in the table of step 15. Your answer names only the delete of a board.

## 5. Which model did what
- **Sonnet:** the changes in the route tests, `routes_boards.py`, `routes_watch.py`, `flow/watch.py`, `db/watch.py`.
- **Opus:** migration, contracts, `db/boards.py` (save with a revision, delete, limit), the tests of row security and of saves at the same time, the two corrections after the build (view check inside the transaction, NUL), the review, this file.
- **Haiku:** not used. The test runs were single commands.
