# Step 16 (server): dashboards and watchlist

24 Dec 2026, Dev 2. Branch `items-16`, from `onboarding-items` at `501b54c`.
State: **the failing tests are ready for the review of the lead. No product code is written.**

## 1. Tests

| File | Functions | Cases | Result |
|---|---|---|---|
| `tests/test_ui_boards.py` | 25 | 58 | 58 failed |
| `tests/test_ui_watch.py` | 23 | 74 | 74 failed |
| **Total** | **48** | **132** | **132 failed, 0 setup errors, 28 s** |

Before this work, `tests/test_ui_seam.py`: 32 passed. The other old tests were not run. No old file is changed.

Failing output, grouped:

```
uv run pytest tests/test_ui_boards.py tests/test_ui_watch.py -q --tb=line
     71 E   AssertionError: (404, '{"detail":"Not Found"}')
     53 E   AssertionError: {"detail":"Not Found"}
      1 E   AssertionError: assert (404, {'detail': 'Not Found'}) == (401, {'detai...nauthorized'})
      3 E   Failed: table phase_b.boards is absent
      2 E   Failed: table phase_b.user_preferences is absent
      2 E   Failed: table phase_b.watch_rules is absent
132 failed in 28.43s
```

- `Not Found` is the reply of the web framework for a route that does not exist. Ours is `not_found`, so a missing route cannot pass a 404 test.
- The tests are not yet proved against working code. That happens in the build.

What they cover:
- **Boards:** DSH-1, DSH-2, DSH-6, DSH-7, and the server part of DSH-3 and DSH-4.
- **Watchlist:** DSH-8 to DSH-12. One test uses the real engine and gateway, and compares with hand-written SQL.
- **Both:** UI-1, UI-4, UI-8, UI-9, UI-12 to UI-15; row security in the database; creates at the same time at the limit; "delete a client". Boards also: four saves at the same time with one revision.
- **Not on the server, so not tested here:** DSH-5 (filters are in the URL) and DSH-13 (hidden button).

## 2. Questions for the lead

| # | Question | What the tests expect now |
|---|---|---|
| 1 | **Delete a dashboard.** Q-4 says "add delete for dashboards (and their views)". The routes of 6.2 have no delete, and section 9 says "no button". Without it, a user with 50 boards cannot make a new one. Do we build `DELETE /boards/{id}`? | No route, no test |
| 2 | **Rule that is not available now.** `GET /watch-rules` must not show its name and limit. We send `null` for area, measure, value, limit and their texts. The screen of Dev 4 has these fields as "always there". Is `null` right? Then Dev 4 must change the types | `null` |
| 3 | **Several areas.** The screen has one list of values for all measures. Two areas can have different ranking dimensions. Can each measure in `options` get its own `scope_label` and `scopes`? | One list, as the screen has now |
| 4 | **Measure with the unit `pct`.** Our texts treat `pct` as a fraction (0.12 is "12%"). Does the user type 12 or 0.12? | Not tested |
| 5 | **A view of a saved tile is gone later.** May the user still save the board with this tile? What does the preview show? Our proposal: a tile that is already on the board may stay; the preview shows an empty title, as in the sample data of Dev 4 | Not tested |
| 6 | **Values for `scopes`.** `GET /watch-rules` must run no query, so the values come from the stored value index. A dimension with live lookup has no stored values. Is an empty list right there? | Only an indexed dimension is tested |
| 7 | **`scripts/export_ui_schema.py`** makes the types of the frontend, but does not read `contracts/ui_pages.py`. It is not in our list of files. Will you add it? | Not tested |

## 3. Choices that we made

**Boards**
- A missing view in a tile, a repeated `tile_id`, a wrong `chart_kind` and a title of 51 characters: 422 `invalid_request`. 13 tiles or a 51st board: 422 `limit_reached`.
- The first `revision` is 1. The list shows the newest edit first.
- `edited_text` is "Edited Mar 10, 2025": date in the locale and the time zone of the client. The sample data of Dev 4 has "Edited 22 Dec".
- Un-pinning a board that is not pinned changes nothing.
- The stored row has `schema_version` (UI-14).

**Watchlist**
- "Above" is triggered when value > limit; "below" when value < limit.
- The bar has the length 1.1 x the larger of value and limit, as in the design. Positions are 0 to 1, as in the sample data of Dev 4. A negative number, or two zeros: no bar.
- `difference_text` is value minus limit with a sign: "+200 unit_a". `limit_text` and `value_text` follow `text_repair.number_text` (UI-2). `flow/number_text.py` is not in this branch yet.
- A run that fails gives `unavailable`. No result gives `no_data` with the "no value" text of the model.
- A hidden thing and a thing that is gone give the same message.
- `scope_label` without a value is "All".

**Connection points for the lead**
- `routes_boards.title_of(ctx, view_id) -> str | None`
- `routes_watch.run_plan(ctx, plan) -> float | None`; `plan` is a `PlannedSubQuestion` with one query plan (last 30 complete days). `flow/watch.py` gets it as an argument.
- Until they are connected: `title_of` gives None (each view is unknown), and `run_plan` fails (each rule is `unavailable`).

## 4. Notes for the build
- `Api.handle` always answers 200 with a JSON body. 201 and an empty 204 must be made in our route files, because `api/common.py` is not ours.
- The migration needs new entries in the table lists of `tests/test_step6_delete_tenant.py`. We add them together with the migration.
- A role without row grants does not give 403: B1 refuses only a user without a known role (amendment 6). The 403 tests use an unknown role.

## 5. Which model did what
- **Sonnet:** the route tests of both files.
- **Opus:** the brief, the tests of row security, saves at the same time and "delete a client", the review, the test runs, this file.
