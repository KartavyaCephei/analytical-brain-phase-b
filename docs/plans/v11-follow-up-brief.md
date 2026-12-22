# Follow-up questions: brief for Dev 1

Branch: `v11-followup` (from v1.0). This file has all you need. Do not read the full spec or the other plans.

**Goal:** a user asks a short second question ("same by zone", "and the month before?"). The right parts of the earlier answer carry forward. It must work for any client: no client words in code, prompts or tests.

## Skip these

- Full test suite and old tests: the lead runs them.
- Live warehouse, UI, refactoring, documents, long reports.
- Out of scope: "the second row in the table", "go back to question 3", the "why" flow, comparison inside one view.

## Read only these

| Where (`phase_b/flow/`) | What is wrong now |
|---|---|
| `s4_session.py:55-130` | `follow_up_target` and `last_ir` exist, but the flow never calls them. The saved plan has relative dates and default filters mixed with user filters. |
| `turn.py:764-862` | Only checks that an earlier plan exists. |
| `b4_plan.py:144-216`, `b4_extras.py:23` | Earlier turns are in the prompt, with no rule for how to use them. |
| `b1_load.py:88-115` | Loads expired turns too. Saved turns have no model version or policy hash. |
| `b6_resolve.py:253-295` | Default filters are merged into the user filters. |

## Build this

1. **Target:** code picks the earlier card. One active data card: use it. Two or more: ask which one (`which_card` exists). None or expired: ask for the full question.
2. **Edits:** the planner returns "new question" or a list of edits: grouping, measure, period, time grain, order, add / replace / remove filter. Code applies them to a copy of the saved plan, all or none. What the user did not mention stays the same. A new subject carries nothing forward.
3. **Dates:** save the exact start and exclusive end that ran. An edit without a period keeps them. "The month before" = before the discussed period. "Last month" = from today.
4. **Filters:** save which filters came from the user. Removing a user filter never removes a default.
5. **Safety:** save the model version and policy hash with the turn. If one changed, or the turn is expired, nothing from it reaches the prompt. The edited plan goes through B6, B7 and the gateway like a new plan. Save no result rows.
6. **Old data:** turns saved by v1.0 still load, but are not used as a base.
7. **Card with several queries:** say that it cannot be changed yet, and ask for the full question.

## Tests (one new file, `tests/test_v11_followup.py`)

Use the existing synthetic fixtures and fake LLM.

1. Change grouping: only the grouping changes, and the numbers match hand-written SQL.
2. No period named, and the month changes between the questions: same dates.
3. "The month before" and "last month" give their own periods.
4. Remove a user filter: defaults and row security stay.
5. Two cards: one question back, and only the chosen card runs.
6. New subject: nothing is carried forward.
7. Expired turn, changed policy, changed model: no old label or value in the prompt.
8. One invalid edit in a list: nothing changes.
9. A turn saved by v1.0 loads and is not used.
10. API sequence: question, follow-up, question back, answer, follow-up.

Run: `uv run pytest tests/test_v11_followup.py -q --tb=line`

## Edit format (approved)

The planner returns ordinary `sub_questions`, or `follow_up` with an empty `sub_questions`. Never both. Extend `PlanOutput` for this.

```json
{"sub_questions": [], "overflow_clauses": [], "follow_up": {"edits": [ ... ]}}
```

| Edit | Fields |
|---|---|
| `set_grouping` | `dimensions: list[str]` (empty list = no grouping) |
| `set_measure` | `measure: str` |
| `set_period` | `time: TimeRange`. A relative period counts from today. |
| `period_before` | `unit`, `n`: the `n` units directly before the START of the discussed period |
| `set_time_grain` | `grain` or null |
| `add_filter`, `replace_filter` | `filter: Filter` |
| `remove_filter` | `member: str`: removes the user filters on it, never a default |
| `set_order` | `order_by` (empty list = no order), `limit` or null |

Any other name or an extra field is refused. `policy_hash` and `model_version` are top-level fields of the saved turn payload. The tests use these names.

## Steps

1. Tests: done and approved. They are in `tests/test_v11_followup.py`: 27 fail because the feature is missing, 2 pass and must stay green. Do not change this file. If a test looks wrong, stop and report it.
2. Now: build until all 29 pass. Keep the change small. Push to this branch. **Stop for review.** The lead runs the old tests.

Push only to `v11-followup`, never to `main`. Report only: what passed, what failed, what is not certain.
