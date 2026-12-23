# Team split: onboarding items, new search, new UI

23 Dec 2026. Plan: `docs/plans/2026-12-23-onboarding-items-plan.md`, version 7. Spec: `docs/specs/2026-12-23-onboarding-items-spec.md`.

**Where each developer works**

| Developer | Place |
|---|---|
| Dev 1, Codex | This laptop, folder `C:\Kartavya_Cephei\phase_b_codex` |
| Dev 2, OpenCode | This laptop, folder `C:\Kartavya_Cephei\phase_b_opencode` |
| Dev 3, Claude | This laptop, folder `C:\Kartavya_Cephei\cephei_phase_b` |
| Dev 4 | Own laptop, through GitHub, branch `onboarding-items` |

The brief of each developer is in `docs/briefs/items/`.

| Developer | Tasks |
|---|---|
| Dev 1, Codex | 4, 5, 8, 12, 13, 16 |
| Dev 2, OpenCode | T1, 7, T2, 18, T3 |
| Dev 3, Claude (lead) | 1, 3, 10, 14, 15, and the review and merge of all tasks |
| Dev 4, developer of the UI design | 2, U1, 6, 9, 11, 17 |

## Rounds
Tasks of one round run at the same time. The next round starts when the tasks that it needs are merged.

| Round | Dev 1 | Dev 2 | Dev 3 | Dev 4 |
|---|---|---|---|---|
| **1. Base** | 4 New search method | T1 Test companies | 1 Place for every item | 2 Confirmed numbers, U1 Missing screens |
| **2. Safe and honest answers** | 5 Glossary, areas, dates | 7 Levels | 3 Personal data | 6 Data problems, late data |
| **3. New calculations** | 8 Value meanings | T2 Release conversation | 10 Rules that calculate | 9 Benchmarks, typical change, notices |
| **4. UI, questions** | 12 Evidence, 13 Progress | 18 New chart kinds | 14 Conversations | 11 Ask and Answer |
| **5. UI, pages** | 16 Dashboards, watchlist | T3 Second company on every page | 15 Saved views | 17 Home |

New tasks:
- **U1:** the developer who made the UI design draws the screens that it does not have yet: section 4 of `docs/plans/2026-12-23-ui-live-plan.md`, and the new results (data problems, better or worse than target, rules in words, masked values, "fewer than N", one level down). Design only, in the branch `ui`. It must be ready before round 4.
- **T1:** the made-up companies get the items, each in another way. The expected results come from hand-written SQL, never from our engine.
- **T2:** active customers with cancelled orders → by region → below target? → a fresh question about deliveries.
- **T3:** a company with other names, currency and number format shows correct pages.

## Order inside a round
- **Round 1:** Dev 3 delivers the contract files first (`contracts/s1_ext.py`, `contracts/beside.py`). Dev 4 builds the plan runner first, because it does not need them.
- **Round 3:** T2 starts with its hand-written SQL. Its last run needs 7, 8, 9 and 10.
- **Round 4:** 11 delivers the page frame first. 12, 13 and 18 start with their server part.
- **Round 5:** 15 delivers first. 16, 17 and T3 need it.

## Who changes which files
Only the named developer changes a file during a round. Another change is asked from the owner of the file.

| Round | Dev 1 | Dev 2 | Dev 3 | Dev 4 |
|---|---|---|---|---|
| 1 | `index/cards.py`, `index/embed.py`, `flow/b3_*.py`, `flow/b4_plan.py`, `flow/b4_tools.py`, `config.py` | `tests/fixtures/companies/` | `contracts/`, `s1/`, `engine/capabilities.py`, `flow/b7_validate.py` | `offline/`, `cli.py`, `flow/b1_load.py` |
| 2 | `index/cards.py`, `flow/b4_*.py`, `flow/b6_resolve.py`, `flow/name_guard.py`, `flow/naming.py`, `flow/routes.py` (explain) | `flow/followup.py`, `FollowUpEdit` in `contracts/plan.py` | `engine/cube/translate.py`, `index/s2.py`, `index/distinct.py`, `flow/b7_validate.py`, `flow/routes.py` (value lists) | `contracts/response.py`, `flow/b14_answer.py`, `flow/turn.py`, `ui_b/` |
| 3 | `engine/cube/translate.py`, `index/s2.py`, `index/distinct.py` | tests only | new files in `engine/`, `engine/capabilities.py`, `flow/b7_validate.py` | `flow/facts.py`, `flow/plan_build.py`, `contracts/plan.py`, `flow/turn.py`, `flow/b12_narrate.py` |

- `engine/capabilities.py`: a developer changes only the entry of their own feature.
- Database changes: the lead gives each developer the number of the migration.
- The files of rounds 4 and 5 are divided when the UI spec is written.

## Rules for everybody
1. Read `CLAUDE.md`, the plan and the spec first. If something is unclear, ask. Do not guess.
2. One branch for each task, from `onboarding-items`: `items-<task>`.
3. Failing tests first. Show their output and stop. Code only after the lead has reviewed the tests.
4. The lead reviews and merges. Nobody merges their own work.
5. A declared rule or date is used, or the question is refused with the reason.
6. No names, numbers or terms of a real client in code, tests, prompts or examples.
7. No live AI run and no client warehouse.
8. No secrets in output or in git.
9. Dev 1, 2 and 3 share one database. Only one database test run can be active; a second one stops with "another Phase B test run is active". Then wait and start again. Never stop the run of another developer.
10. Not in this work: "why" (items 12, 13, 16, 20). Item 22 stays refused.
