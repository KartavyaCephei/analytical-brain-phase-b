# Spec: blocks E and F (steps 11 to 18), new UI with live data

23 Dec 2026. Sources: `docs/plans/2026-12-23-ui-live-plan.md` ("UI plan"), `onboarding-items-plan.md` sections 4c to 7, `team-split.md`, the spec of the onboarding items, the backend code, and the design (`frontend/src/features/questions/`, branch `ui`, with the 21 case screens of task U1). Reviewed by the lead; the owner decided Q-1 to Q-3 on 23 Dec 2026 (see section 12). Who does what now: Dev 4 does SEAM-F and steps 11 and 17; the lead does the steps named Dev 1.

Every requirement has an ID and at least one test with that ID in its docstring (backend) or test name (frontend). GEN-1 to GEN-6 of the items spec still bind. ASK-1 to ASK-7 exist in v1.1, so ASK starts at 101 here.

## Contents
1. Scope and fixed decisions
2. Rules for all steps
3. Code layout, build, serving
4. Seam commits (before each round)
5. Steps 11 to 14
6. Steps 15 to 18
7. Dark style
8. The 21 case screens
9. What is not possible yet
10. Files for each developer
11. Dependencies and early start
12. Open questions

## 1. Scope and fixed decisions

| ID | Rule |
|---|---|
| D-1 | Owner: an old chat shows the full stored answer, 10 turns at a time, with no AI call, no warehouse query and no recalculation. |
| D-2 | UI plan: every number on the screen equals the server's answer. The browser never calculates a total. |
| D-3 | Lead (review of U1): dark style for Ask and Dashboards in the round of step 16, for Home in the round of step 17. One set of colour names. |
| D-4 | The look of the design stays. Only the source of the data changes. No sample number and no fixed name of the design stays in product code. |
| D-5 | Hidden until they work, never with sample numbers: root cause ("why"), forecast, demand slider, funnel, waterfall, driver bars, blocks "Contributors" and "Outlook", buttons "What drove this change?", "Project the next 90 days", "Explain change", "Investigate". |
| D-6 | Not in this spec: the onboarding screens, sign-in, notifications, a background job. |

## 2. Rules for all steps

### 2.1 Numbers and texts

| ID | Requirement |
|---|---|
| UI-1 | The server sends each shown value also as ready text: table cell, KPI, tooltip, axis tick, legend, total, share, difference, change, limit, "difference to the limit", cost, duration, date. |
| UI-2 | One formatter, `flow/number_text.py`. It uses `flow/fmt.py` and the unit and currency rules of `text_repair.number_text`. Chart, table and sentence show the same number in the same locale. |
| UI-3 | The browser may use raw values only for geometry (bar length, point position, slice angle) and for sorting a list that is complete. It never adds, subtracts, divides or formats a business number. It does not use `toLocaleString`. |
| UI-4 | A value that is not known has the text of `null_display_label` or "Unknown". It is never 0. |
| UI-5 | Colour of a change comes from the server field `tone`: `better`, `worse`, `neutral`. It follows `desired_direction`, else `higher_is_better`, else `neutral`. Better or worse is also shown by an icon or words. |
| UI-6 | Fixed words of the screen (buttons, headings) are in the frontend. Each sentence on an answer card or block about data, access or a refusal comes from the server; the browser does not map card codes to sentences. HTTP and stream errors carry only a code; the frontend has one fixed sentence for each code of 2.2. |
| UI-7 | No business data in `localStorage`. Only the style choice (light, dark). The token stays as in the design: memory and `sessionStorage`. |

### 2.2 API, rights, errors

All paths are served under `/api`. Auth: `Authorization: Bearer <token>`, checked by B0 as today. After B0 every new route runs B1 (`b1_load.load`). Tenant and user come only from the token.

| Status | Body `{"detail": code}` | When |
|---|---|---|
| 401 | `unauthorized` | No or bad token |
| 403 | `no_access` | Zero grants |
| 403 | `verdict_refused`, `invalid_clarify_state` | As today |
| 404 | `not_found` | The object does not exist, **or belongs to another user**. Same body |
| 409 | `conflict` | Old `revision` of a dashboard |
| 422 | `invalid_request`, `limit_reached` | Bad body; a limit of 2.3 |
| 503 | `server_misconfigured`, `no_published_model` | |
| 500 | `internal_error` | No detail |

| ID | Requirement |
|---|---|
| UI-8 | Request bodies are `Contract` classes (unknown keys refused), validated after auth. |
| UI-9 | The browser never sends a plan, SQL or a member id that the server did not give to this user. A sent id or value is checked again against the policy of this user. |
| UI-10 | Each new span step name and code is added to `trace/vocabulary.py`. Logs and traces hold no question, value or answer text. |
| UI-11 | `for_viewer(response, user)` in `flow/viewer.py` is used for each answer that leaves the server, live or stored. It hides what this user may not see now. SQL, tables, model, tokens and cost stay: **every user may see them** (owner, 23 Dec 2026). |

### 2.3 Storage

| ID | Requirement |
|---|---|
| UI-12 | New tables: columns `tenant_id`, `user_id`; forced row security with tenant **and** user (`app.tenant_id`, `app.user_id`); explicit GRANTs to `phase_b_app`. New helper `db/user_scope.py`. Each query also names `user_id`. |
| UI-13 | "Delete a client" removes the rows (it finds tables by `tenant_id`). A test proves it for each new table. |
| UI-14 | Stored JSON has `schema_version`. A stored answer is returned as stored. It is not validated against a newer contract. |
| UI-15 | Limits in `config.Limits`: `history_page_size` 20, `turn_page_size` 10, `max_blocks_per_board` 12, `max_boards` 50, `max_watch_rules` 20 (Q-6). |

### 2.4 Client neutrality

New optional model fields (CEPHEI extension). A model without them loads and works; the part of the screen is not shown.

| ID | Field | Use |
|---|---|---|
| PAGE-1 | `TenantExt.display_name` | Client name in the header, Ask page, Home |
| PAGE-2 | `ViewExt.page.main_measure` | Main number of Home |
| PAGE-3 | `ViewExt.page.ranking_dimension` | The "markets" list, board filter 1, watch rule scope. Its label is the dimension's label |
| PAGE-4 | `ViewExt.page.split_dimension` | Split of the main chart ("channels") |
| PAGE-5 | `ViewExt.page.filter_dimension` | Page filter ("product"), board filter 2 |
| PAGE-6 | `ViewExt.default_kpis` (exists) | Other KPI cards, "all KPIs" blocks |
| PAGE-7 | `Role.can_open_onboarding` (default false) | Link "Onboarding". The address is the setting `PHASE_B_ONBOARDING_URL`; unset: no link |

Load checks: a named member does not exist in the area or has the wrong kind: `member_not_found`. A page dimension with `pii` other than `allow`: `personal_data_not_allowed_here`.

## 3. Code layout, build, serving

| ID | Requirement |
|---|---|
| BLD-1 | New folder `frontend/` at the root of our repository, with the stack of the design (React, Vite, Tailwind, TanStack Query and Table, ECharts, MSW, Vitest, Playwright). Copied from branch `ui`: the Q&A page, the case screens, the shared components that they import, the styles. The branch is not merged. Onboarding screens and dependencies that only they use are not copied. |
| BLD-2 | All screen code is in `frontend/src/features/questions/<area>/`: `shell`, `ask`, `answer`, `charts`, `states`, `progress`, `evidence`, `history`, `saved`, `boards`, `watch`, `home`. The one large file is divided by these areas. So the folder can move into the onboarding repository later. |
| BLD-3 | `model.ts` (made-up numbers), `states/data.ts` as product data, and the preview texts are removed. Sample data lives only in `src/mocks/` and tests, with made-up names. |
| BLD-4 | Dev: `npm run dev`; `/api` is proxied to the backend and the prefix removed (exists in `vite.config.ts`). `npm run dev:mocks` needs no backend. |
| BLD-5 | Served: `npm run build` makes `frontend/dist`. `api/web.py` makes an outer FastAPI app: the API app mounted at `/api`, the static files at `/`. The API app and its paths do not change, so old API tests stay. Routing is by hash, so no fallback route. `dist` and `node_modules` are git-ignored. |
| BLD-6 | Types: `scripts/export_ui_schema.py` writes `docs/contracts/ui-openapi.json` from the pydantic contracts. `npm run api:types` makes `src/api/schema.d.ts`. A test fails when the committed file differs from a new export. |
| BLD-7 | `src/api/client.ts` keeps the design's client, adapted to the error body `{"detail": code}`. 401 opens a screen "Paste your access token" until Phase A gives sign-in (Q-7). |
| BLD-8 | The Streamlit page `ui_b/` stays until the new UI does the same. |
| BLD-9 | CSP and static headers: scripts and styles only from the same origin. No HTML from data: values and texts are rendered as text, never with `dangerouslySetInnerHTML`; chart tooltips escape labels. |

Tests: a search finds no name, currency sign, KPI list or `toLocaleString` of the design in `frontend/src` outside mocks and tests (D-4, UI-3).

## 4. Seam commits

A seam commit goes in before the tasks of a round. It adds empty places, so that no two developers change one file in the round.

### 4.1 Seam of round 4

**SEAM-B (Dev 3)**
- `contracts/response.py`: all optional fields of 5.1.2; `TurnResponse.conversation_id`, `created_at`; `TurnMetrics.cost_usd`, `tokens_in`, `tokens_out` may be null.
- `contracts/run.py`: the fields of 4.2; kinds `treemap`, `heatmap`, `scatter`.
- `contracts/ui.py` (new): request and reply classes of sections 5 and 6 that are shared, `Cell`, `TurnRecord`.
- `contracts/s1_ext.py`, `s1/loader.py`: PAGE-1 to PAGE-7.
- `config.py`: limits of UI-15; `heatmap_max_columns` 31, `heatmap_max_rows` 12, `scatter_min_points` 3; `search_max_chars` 200, `board_title_max_chars` 50, `verdict_note_max_chars` 500.
- `trace/vocabulary.py`: all new codes.
- `llm/usage.py`, `llm/recording.py`: `LlmCall.card` (null for turn calls).
- `flow/steps.py`: the interfaces below, with no-op defaults in `TurnDeps`. `flow/turn.py`: the **call sites** of every hook, and the keeping of `rerun` (5.4) for each data card. `api/serve.py`: wires the real classes, which exist as stubs in their files.

| Interface (stub file) | Methods |
|---|---|
| `Progress` (`flow/progress.py`) | `emit(turn_id, event: dict)` |
| `EvidenceRecorder` (`flow/evidence.py`) | `step(turn_id, card, kind, ms, facts: dict)`, `build(turn_id, response, calls) -> dict` |
| `ConversationStore` (`db/conversations.py`) | `save(ctx, record: TurnRecord)`, `read_turn(ctx, turn_id) -> TurnRecord or None`, `base_turns(ctx, conversation_id) -> list[dict]` |
| `Access` (`flow/access.py`) | `record(ctx, response, runs_by_card) -> dict`, `allowed(ctx, record: dict) -> bool` |

`TurnRecord`: `turn_id, conversation_id, question, created_at, response: dict, evidence: dict or None, plans: dict, access: dict`.

- `api/common.py` (auth and error helpers moved out of `app.py`), `api/app.py`: registers one empty router file per feature. `VerdictBody` gets `wrong` and `clear` (`correct` exists).
- `flow/viewer.py`, `db/user_scope.py`, `api/web.py`, `tests/ui_common.py` (served app with a fake LLM and an invented model), `scripts/export_ui_schema.py`.

**SEAM-F (Dev 4)**: `frontend/` copied and divided (BLD-1 to BLD-3); API client; `styles/theme.css` with the colour names of section 7 and `theme.ts`; `mocks/` with one registered file per area; empty components that later steps fill: `progress/Progress`, `evidence/EvidenceSheet`, `history/HistoryRail`, `history/SaveButton`, `boards/PinButton`, `saved/ExtraBlocks`, `saved/SortedTable` (used by the answer table when it is cut), `watch/HomeWatch`, `charts/registry` with one file per chart kind.

### 4.2 Shared visual fields

All are optional and null in old stored answers.

| Field | Type and shape | Null or empty when |
|---|---|---|
| `VisualData.text` | `list[list[str]]`, same rows and columns as `rows` | Never for a new answer with data; a null value has the null label |
| `VisualData.tone` | `list[list["better", "worse", "neutral" or null]]`, same shape | No change column |
| `VisualData.share_text` | `list[str or null]`, one per row | Not donut or treemap |
| `VisualData.series_total_text` | `dict[column, str]` | Measure cannot be added, or result cut |
| `VisualSpec.axis_ticks` | `dict["value", or "x" and "y" for scatter, list[{value: float, text: str}]]` | No number axis |
| `VisualSpec.note` | `str` | No note |
| `VisualSpec.alternatives` | `list[VisualSpec]`, default empty; an alternative has none | No other correct kind |
| `TableSpec.grand_total_text` | `dict[column, str]` | No `grand_total` |
| `Cell` | `{text: str, value: float or null, tone: "better", "worse", "neutral" or null}` | |

## 5. Block E

### 5.1 Step 11: Ask and Answer (Dev 4)

#### 5.1.1 Requirements

| ID | Requirement |
|---|---|
| ASK-101 | `GET /me` fills the header and the Ask page. A part without its value is not shown. |
| ASK-102 | Question box: Enter sends, Shift+Enter makes a new line. `POST /ask` (or `/ask/stream`, step 13) with `session_id` = conversation id. New chat = new id made by the browser (UUID). |
| ASK-103 | Under the box, while typing: nothing. In a follow-up: "In context" and the `scope_chips` of the last answer. |
| ASK-104 | Example cards: at most three questions made by code from `default_kpis` and page settings ("<measure> by <ranking label>", "<measure> over time"). No root cause and no forecast example. No small chart until step 15. |
| ASK-105 | Each card shows `scope_line`, `headline`, `narrative`. No headline (none written, or the number check failed): the title of the first visual. |
| ASK-106 | The headline of B12 reaches the card only when it passes the number check, the same check as the narrative. |
| ASK-107 | `follow_ups` is filled: the suggestions of the writer (B12 `follow_up_member_ids`, built by code in `_follow_ups`, dropped today in `step_narrate`; every dimension whose `pii` is not `allow` is now left out) and chips made by code from the current plan: "Same for the previous period"; "Only <value>" from the first row of a split that is not yet filtered. A chip sends its text as a follow-up question. No chip can name a hidden or protected member. |
| ASK-108 | Charts, KPI cards and tables are drawn from `kpi_cards`, `charts`, `tables`, `overflow_tables`. A line of two periods shows the earlier one dashed. |
| ASK-109 | Table: sort in the browser only when `truncated` is false. A cut table shows "Only the first N rows" and its headers do not sort until step 15. |
| ASK-110 | "How this was calculated": `definitions`, `filters_applied`, `date_ranges`, `rules`, `notes`. Keys of `how_made.definitions` that start with `disclosure:` are never shown raw. |
| ASK-111 | Copy: headline and narrative. Print: browser. CSV: from `data.text` of the rows sent, with column labels. A **text** cell that starts with `=`, `+`, `-`, `@`, tab or line end gets a leading `'`. A number cell keeps its minus sign. A cut table says so in the file name and on screen. |
| ASK-112 | Clarify: question and options as buttons, plus free text. `POST /clarify`. A used or expired state (403) shows "This question can no longer be answered. Ask again." Buttons are disabled after one choice and after `clarify_expires_at`. |
| ASK-113 | Every case of section 8 that this step owns has its screen. Several cards are shown in order, with `turn_summary` above and `overflow_clauses` as "Parts that were not answered". |
| ASK-114 | "Correct" and "Wrong" on each card call `POST /verdict`. A second click on the chosen one sends `clear`. A note is optional. The reason kinds of today stay valid for the test page. |
| ASK-115 | The header shows "Data up to <date>" from `/me`. Without a freshness date the text is absent. "Sample data · Preview" is removed. |
| ASK-116 | "Explore" lists only screens that work. The case screens are only in dev mode. |

#### 5.1.2 API

**`GET /me`** (any user with a view)

| Field | Type |
|---|---|
| `user_id` | str |
| `client_name`, `area_label`, `onboarding_url`, `data_as_of_text` | str or null |
| `locale`, `timezone` | str |
| `today_text` | str |
| `can_view_sql` | bool |
| `default_area` | str |
| `areas` | list of `{name, label}` |
| `examples` | list of `{question}` |

Errors: 401, 403 `no_access`, 503.

**`POST /ask`, `POST /clarify`**: requests as today. `session_id`, when the UI sends it, matches `^[A-Za-z0-9_-]{1,64}$`. The reply is `TurnResponse` with:

| New field | Type | Component that shows it |
|---|---|---|
| `conversation_id` | str or null | URL of the chat |
| `created_at` | datetime, with card dates as text | Date of the answer |
| `answers[].headline` | str or null | Big headline (`answer/`) |
| `answers[].scope_line` | str or null | Line above the headline |
| `answers[].scope_chips` | list[str] | Composer line, phase 1 |
| `answers[].message` | str or null | Refusal, no data, no access, error screens |
| `answers[].notes` | list[str] | "Notes on this answer" |
| `answers[].definitions` | list of `{name, text}` | How it was calculated |
| `answers[].stale_text` | str or null | Old data warning |
| `answers[].clarify_expires_at` | datetime or null | Clarify buttons |
| `answers[].fixed_period` | bool | "Fixed dates" mark |
| `answers[].warnings` | list of `{severity, title, text}` | Data problem (step 6) |
| `answers[].benchmark` | `{status: compared, no_match; name; tone; words; target_text; difference_text; change_text; rows}` or null | Target (step 9) |
| `answers[].notices` | list of `{title, period_text, text}` | Dated notice (step 9) |
| `answers[].rules` | list[str] | Business rules (step 10) |
| `answers[].level` | `{label, down: {label, question} or null, values: list of {label, question}}` or null | One level down (step 7) |

Existing fields: `narrative`, `narrative_notice`, `kpi_cards`, `charts`, `tables`, `how_made`, `follow_ups`, `clarify_*`, `not_covered_reason`, `offered_alternative`, `verdict_target_id`, `partial`, `turn_summary`, `overflow_clauses`, `trace_id` (support reference).

`POST /verdict`: `verdict` also accepts `wrong` (stored) and `clear` (the user's own row is deleted). `note` at most 500 characters.

#### 5.1.3 Tables
No new table. One migration: `verdicts` accepts `wrong`; grant DELETE to the app role. A user deletes only their own verdict.

#### 5.1.4 Tests
- `tests/test_ui_answer.py`: `/me` fields and absent parts; headline passes and fails the check; follow-up chips name no hidden or `pii` member; `text` matches `fmt` in two locales (decimal comma and decimal point, prefix and suffix currency); `tone` for a "decrease is good" measure; `message` for each status; verdict set, change, clear, other user refused; `for_viewer`.
- Vitest: each status renders its screen; numbers on screen equal `text` of the reply; CSV guard keeps a negative number; cut table does not sort; no calculation (a reply with rows whose sum differs from the sent total shows the sent total).

### 5.2 Step 12: Evidence (Dev 1)

| ID | Requirement |
|---|---|
| EVI-1 | Evidence is made during the turn and stored with it (step 14). Opening it uses no AI and no query. |
| EVI-2 | Steps: "Interpret the question", "Find the names", per card "Set the data scope", "Calculate the result", "Choose the chart", "Write the text", "Check the numbers", and "Summary" when made. A step that did not happen is absent. |
| EVI-3 | Each step: time, cost, model, `ai` yes or no. A step without AI says "No AI" and has cost 0. A step with AI shows the real model. |
| EVI-4 | Total time is the wall clock of the turn (`latency_ms`). Cards run in parallel, so steps can add to more; the screen says "Some steps ran at the same time". |
| EVI-5 | Total cost is the sum of the known call costs. If one call has no cost, the total is "Unknown". Never 0 for unknown. |
| EVI-6 | The reason text of each step is made by code from what happened (route, defaults used, filters carried from the earlier turn, chart rule, result of the check). The AI is not asked for a reason. |
| EVI-7 | All users: steps, times, metric names and definitions, split names, filters, dates, reason, chart rule. |
| EVI-8 | Every user gets: tables and columns, joins, metric expression, SQL, parameters, cost, model (owner, 23 Dec 2026). `Role.can_view_sql` stays in the model format but no longer hides anything; `b14_answer` fills `how_made.sql` for every user. |
| EVI-9 | Tables, columns and joins come from the model and the join paths that the engine uses. |
| EVI-10 | SQL is shown with placeholders. A user can see in the SQL the column names of default filters and row rights, never their values. "Parameters" lists only the dates and the filters of the user's plan. It is built from the plan, not from the SQL parameters, so a value of a row right can never appear. |
| EVI-11 | Outside the SQL text of EVI-10, a member that the user cannot see is not named (titles, definitions, filters, parameters, reasons); the fixed words for a hidden default filter are used. |
| EVI-12 | A result from the result cache says "From a stored result". |

**`GET /turns/{turn_id}/evidence`** (owner of the turn only). Errors: 401, 403, 404.

| Field | Type |
|---|---|
| `turn_id`, `question` | str |
| `state` | `shown`, `hidden` (CNV-9; then no other field below) |
| `total_time_text` | str |
| `total_cost_text` | str, absent by EVI-8 |
| `parallel` | bool |
| `groups` | list of `{sub_question_id or null, title, steps}` |
| `steps[]` | `{kind: interpret, search, scope, calculate, chart, write, check, summary; title; selection; time_text; cost_text?; model?; ai; why; facts: list of {label, text, code: bool}}` |

Design: `evidence/EvidenceSheet`. Select "Choose the answer" = the turns of the chat (question text). Table columns Time, Cost, Model; the last two columns are absent by EVI-8. "Sample SQL" becomes "SQL".

Tables: the `evidence` column of `conversation_turns` (step 14). Files: `flow/evidence.py`, `api/routes_evidence.py`, `evidence/`.

Tests `tests/test_ui_evidence.py`: a marker value of a row right and of a hidden default filter is nowhere in the reply; a user whose role has `can_view_sql: false` gets the same keys; one call without cost gives "Unknown"; two cards in parallel; opening calls no LLM and no runner; another user gets 404. Vitest: columns by right.

### 5.3 Step 13: Progress (Dev 1)

| ID | Requirement |
|---|---|
| PRG-1 | `POST /ask/stream` and `POST /clarify/stream`: same bodies and auth as `/ask` and `/clarify`. Reply `application/x-ndjson`, one JSON object per line. The browser reads it with `fetch` (the token stays in the header). |
| PRG-2 | Auth and body errors come before the stream, with the status of 2.2. An error after the start is a last line `{"type":"error","code":...}`. |
| PRG-3 | Events come from the code of the turn, not from the trace log. Nothing of an event is written to logs. |
| PRG-4 | Values are sent only after the checks of B10, after masking and small-group replacement, from the card's visuals. Never raw rows. |
| PRG-5 | Narrative and headline are sent only in `done`, after the number check. |
| PRG-6 | The last line `done` has the same `TurnResponse` as `/ask`. |
| PRG-7 | If the browser leaves, the turn runs to the end and is stored. The user finds it in Conversations. |
| PRG-8 | A phase is shown when its event arrives. No timer moves a phase. A phase with no content for this route is skipped. |
| PRG-9 | "Show answer" appears after `chart`. It shows the values with "Writing the text". |

| Line `type` | Fields | Phase of the design |
|---|---|---|
| `accepted` | `turn_id`, `conversation_id` | 1 "Reading your question" |
| `interpreted` | `card`, `chips: list[str]` (display names: metric, split, filters, dates) | 1, chips |
| `records` | `card`, `rows: list of {label, value_text}` (last four dates; only a time series) | 2 "Matching records" |
| `chart` | `card`, `visual: VisualSpec` | 3 "Comparing periods" |
| `checking` | `card` | 4 "Checking totals" |
| `checked` | `card`, `passed: bool`, `text` | 4 |
| `done` | `response` | Answer |
| `error` | `code` | Error screen |

Tables: none. Files: `flow/progress.py`, `api/routes_progress.py`, `progress/`.

Tests `tests/test_ui_progress.py`: order of lines; `done` equals the `/ask` reply for the same fake turn; no line has a value before the shape step; a failed check sends no narrative; 401 before any line; disconnect still stores the turn. Vitest: phases follow events only.

### 5.4 Step 14: Conversations (Dev 3)

| ID | Requirement |
|---|---|
| CNV-1 | Each turn that gets a reply is stored: question, full answer with values, headline, text, how it was calculated, Evidence, the plans for follow-ups and pins, the access record. Also refused, error and clarify turns. Not auth refusals and not 500. |
| CNV-2 | For a clarify reply, the stored question is the chosen option label or the free text. |
| CNV-3 | A conversation belongs to (tenant, user, `conversation_id`). On `/ask`, an id that another user also has makes a separate conversation of this user; nothing of the other one is read. `/clarify` keeps the refusal of today (403) for a session of another user. |
| CNV-4 | `session_turns` and the trace keep their rule: no values and no answer text. Conversation tables are separate. |
| CNV-5 | Opening a chat: no AI, no warehouse query, no recalculation, no reformatting. The stored JSON is returned, filtered by CNV-9 and `for_viewer` (today's role). |
| CNV-6 | Turns come in pages of 10, the newest page first, inside a page oldest first. Scrolling up loads the next older page and keeps the reading position. 25 turns give 10, 10, 5. |
| CNV-7 | Each answer shows date and time of its making. |
| CNV-8 | List: search in the user's question text; All / Saved; number of questions; date of the last turn; type; scope line, number and small chart from the last answer. Ctrl+K opens the drawer. Pages of 20. |
| CNV-9 | **Access to old answers** (Q-1). The access record holds: areas and members used **that the user could see when the answer was made**, their `pii` value, and a fingerprint of the row rules of the datasets used (without the model version). A member of a hidden default filter is not in the list; its dataset is in the fingerprint. Explain card: the explained members. Value list: area, split and filter members. Catalog card: the areas it lists. Refused, error and acknowledge cards: nothing. The turn is `hidden` when today a recorded area or member is not allowed, a member is now more protected, or the fingerprint differs. A hidden turn shows the question and "You no longer have access to this answer." No value, evidence, pin, number or small chart. |
| CNV-10 | A publish of a new model alone hides nothing. |
| CNV-11 | If storing fails, the card gets the notice of today (`NOTICE_NOT_SAVED`). |
| CNV-12 | **Follow-up in an old chat.** When no usable session turn exists, the base is the newest stored turn with data cards that passes CNV-9. Age, model version and policy hash do not block it. The plan runs through B6, B7 and the gateway with today's model, rights and data. |
| CNV-13 | The follow-up keeps the exact dates of the earlier answer (REL-4). |
| CNV-14 | When the plan cannot be used (a name is gone, a comparison has no base, the turn is hidden), the answer asks for the full question (`followup.Q_FULL`). The planner never gets the text of a hidden turn. |
| CNV-15 | Old clarify cards show their options disabled when expired. |
| CNV-16 | Verdicts of the user are shown on old answers. |

**API** (only the user's own)

| Method, path | Request | Reply | Errors |
|---|---|---|---|
| `GET /conversations` | query `saved: bool`, `q: str` (max 200), `cursor: str` | `{items: list of {conversation_id, title, date_text, question_count, kind_label, saved, scope_line?, value_text?, spark?: list[float]}, next_cursor?}` | 401, 403, 422 |
| `GET /conversations/{id}/turns` | query `before_seq: int` | `{conversation_id, saved, turns: list of {seq, turn_id, question, asked_at_text, state: shown/hidden, response?: TurnResponse, verdicts: {target: verdict}}, older_before_seq?}` | 401, 403, 404 |
| `PUT /conversations/{id}/saved` | `{saved: bool}` | `{saved}` | 401, 403, 404 |

`title` = first question. `spark` is for drawing only.

**Tables** (UI-12)

| Table | Key | Columns |
|---|---|---|
| `conversations` | tenant, user, conversation_id | title, saved, turn_count, last_at, last_summary jsonb |
| `conversation_turns` | tenant, user, turn_id | conversation_id, seq, question, created_at, response jsonb, evidence jsonb, plans jsonb, access jsonb, schema_version |

`plans` per card: `base` (as `followup.base_of`, fixed dates) and `rerun`. Both are needed now: a chat stored without `rerun` can never be pinned.

`rerun` = the **planned** card of B4 (all query plans and `combine`), with one change: filter values are replaced by the stored values that B6 and the detectors resolved. It does not take the filters or the time range that B6 added: `time` and `compare` stay as planned (B6 `resolve_ir` returns a copy with the defaults added; it fixes exact dates only for a comparison of two named periods). So defaults are applied again on each run.

| Field | Component |
|---|---|
| `title` | `history/HistoryRail`, row title of `history/HistoryPage` and drawer |
| `saved` | Bookmark (`history/SaveButton`, rail icon), All / Saved |
| `date_text`, `question_count`, `kind_label` | Line above the title |
| `scope_line`, `value_text` | Line under the title |
| `spark` | Small chart of the row |
| `asked_at_text` | Date of the answer |
| `state` | Answer, or the "no access" text |
| `verdicts` | Correct / Wrong buttons |
| `older_before_seq` | Load on scroll up |

Files: `db/conversations.py`, `api/routes_conversations.py`, `flow/access.py`, `flow/s4_session.py`, `flow/followup.py`, `history/`.

Tests `tests/test_ui_conversations.py`: stored reply equals the live reply; open with a LLM and a runner that fail when called; an answer with a hidden default filter stays visible to its owner; 10, 10, 5; user 2 and tenant 2 get 404 and empty lists on each route; lost role hides values in turns, list, search result and evidence; a new model version hides nothing; follow-up after the session limit uses the stored plan; follow-up with a removed member asks for the full question; SQL gone after the role loses the right; delete-tenant. Vitest: scroll loads older turns once; disabled old clarify.

## 6. Block F

### 6.1 Step 15: Saved views and extra blocks (Dev 3, first in its round)

| ID | Requirement |
|---|---|
| SAV-1 | A view is a stored plan plus which visual to show. It is made and stored by the server. The browser sends only its id. |
| SAV-2 | A run uses B6, B7 (with the stored question part, so that the gates of GAT apply), rights, engine, gateway, shape, visuals. No AI call: the LLM of a run raises when called. |
| SAV-3 | The plan runner is shared with `offline/engine_runner.py` (items step 2), moved to `flow/run_plan.py`. That runner keeps its check user; a view runs with the viewer's rights. |
| SAV-4 | Rights and model version are checked on each run. A name that is gone: status `unavailable`. No right: `no_access`, no member named. |
| SAV-5 | A view stores `rerun` (5.4). Relative dates stay relative and defaults are applied again. `followup.base_of` is not used here. A view from a follow-up or a question with exact dates has `fixed_period: true` and says "Fixed dates". |
| SAV-14 | A pinned visual is found again after a run by list, measure, dimension and series, not by position. No match (for example a chart that needs two points got one): the table of the run if there is one, else status `unavailable` with a message. |
| SAV-6 | Each run has its own turn id, its own statement cap of the gateway, and an audit row. |
| SAV-7 | The run passes the freshness of the data to the gateway, so the result cache works (needs item 21, step 6). The same view twice, same data, same rights, inside the cache life: one warehouse query. Without a freshness date: no cache, and the block works. |
| SAV-8 | One block has its own loading and failed state with "Try again". Other blocks are not affected. |
| SAV-9 | A board filter or period is put into the plan by the server. A filter value is checked against the values that this user may see. What cannot be applied is left out and named in `filters_not_used`. |
| SAV-15 | `period_days: n` sets the time of each query plan to `relative, unit day, n, anchor completed` (the last n complete days), keeping `time_dim` and calendar. It also replaces fixed dates. Previous period and same period last year then compare with the new dates; a comparison of two groups uses them for both. Not applied to: a comparison of two named periods, or a card whose plans have different periods. |
| SAV-16 | A filter `{dimension, value}` replaces every filter of the plan on that dimension with "equals value"; other filters stay. It is applied only if every query plan of the card has the dimension in its area, and is not applied to a comparison whose two groups are made by that dimension. |
| SAV-10 | A sort on a cut list is a new run with `sort`. On an answer, `saved/SortedTable` makes the view first. |
| SAV-11 | Standard views are made by code from page settings, no storage: `metric`, `kpis` (all KPIs: previous, current, difference, change), `trend`, `split`, `ranking`, `split_over_time`, `focus`, `ranking_detail`. A kind whose setting is missing does not exist. |
| SAV-12 | Extra blocks of an answer load after the answer, only for a data card with one plan: `kpis` and `ranking` at once, `split_over_time` when the user opens it (Q-3). They use the card's filters and dates. The answer does not wait for them. A kind that repeats the asked visual is left out. |
| SAV-13 | "All N" uses `row_count` of the server. A cut list says so. A click on a ranking value opens Home for that value. |

**API**

| Method, path | Request | Reply | Errors |
|---|---|---|---|
| `POST /views` | `{turn_id, card_id, list: kpi_cards/charts/tables, index, chart_kind?}` or `{standard: kind, area}` | 201 `{view_id, title, fixed_period}` | 401, 403, 404 (not own turn, hidden turn), 422 `not_pinnable` (a card without `rerun`: not a data card, or it did not run; a card with `combine` can be pinned) |
| `POST /views/{view_id}/run` | `{period_days?: 7, 30, 90; filters?: list of {dimension, value}; sort?: {column, direction: asc/desc}}` | `BlockResult` | 401, 403, 404, 422 |
| `GET /turns/{turn_id}/cards/{card_id}/extras` | | `{blocks: list of {view_id, title, load: now/on_open}}` | 401, 403, 404 |
| `GET /values` | query `area`, `dimension` (only PAGE-3, PAGE-5) | `{label, values: list of {value, label}, truncated}` | 401, 403, 404, 422 |

`view_id`: a stored id, `std:<area>:<kind>`, or `x:<turn_id>:<card_id>:<kind>`.

`BlockResult`: `view_id, title, subtitle, status (ok, empty, unavailable, no_access, error), message?, kpi?: VisualSpec, previous?: Cell, change?: Cell, trend?: VisualSpec, share?: Cell, others: list of {label, value: Cell, change?: Cell}, chart?: VisualSpec, table?: TableSpec, items: list, period_text, data_as_of_text?, stale_text?, row_count, truncated, fixed_period, filters_not_used: list[str], warnings, notes`.

| Standard kind | Fields filled |
|---|---|
| `metric` | `kpi`, `previous`, `change`, `trend` |
| `kpis` | `table` |
| `trend`, `split`, `split_over_time` | `chart` |
| `ranking` | `table`, `chart` |
| `ranking_detail` | `kpi`, `change`, `trend`, `share`, `others` |
| `focus` | `items` |

**Table** `saved_views`: tenant, user, view_id, title, area, kind, visual jsonb, plan jsonb, question_part, model_version (of creation), created_at. The plan is a copy, so a view does not depend on the chat.

| Field | Component |
|---|---|
| `title`, `subtitle`, `period_text` | Head of `saved/Block` |
| `status`, `message` | Loading, failed and empty state of the block |
| `kpi`, `previous`, `change`, `trend` | Metric block |
| `chart` | Chart of the block |
| `table` | "Period comparison" and ranking tables in `saved/ExtraBlocks`, CSV |
| `row_count`, `truncated` | "All N", "Only the first N rows", `saved/SortedTable` |
| `fixed_period` | "Fixed dates" mark |
| `filters_not_used` | "Filter not used here" |
| `data_as_of_text`, `stale_text`, `warnings`, `notes` | Lines under the block |

Files: `flow/run_plan.py`, `flow/standard_views.py`, `flow/saved_views.py`, `db/views.py`, `api/routes_views.py`, `saved/`.

Tests `tests/test_ui_views.py`: rerun needs no LLM; a later "today" moves a relative period and not a fixed one; rights of a limited viewer give fewer rows; removed member `unavailable`; forbidden filter value refused with the same body as an unknown one; unused filter reported; two runs one query (with freshness and inside the cache life); two users with different rights never share a cached row; other user 404; plan in a request body refused.

### 6.2 Step 16: Dashboards and watchlist (Dev 1)

#### Dashboards

| ID | Requirement |
|---|---|
| DSH-1 | List, create, open, preview (first two blocks), pin one board, set or reset one start page. All on the server. |
| DSH-2 | Studio: add, move, drag, resize (normal, wide), remove. Each change saves. A save with an old `revision` gets 409, and the screen reloads the board and says so. |
| DSH-3 | A block is `{tile_id, view_id, chart_kind?, wide}`. "Add" of a kind makes a standard view: Metric, Trend, Channels (`split`), Performance (`kpis`), Markets (`ranking`). The labels of Channels and Markets are the dimension labels. A kind without its setting is not offered. |
| DSH-4 | Pin on an answer block or drag onto a board: `POST /views`, then save the board. |
| DSH-5 | Board filters: ranking value, period (original, 7, 30, 90), page filter value; Reset. A block that cannot use one shows "Filter not used here". Filters are kept in the URL, not on the server. |
| DSH-6 | A start page that was set opens when the address has no screen. |
| DSH-7 | A user cannot read, change or pin the board of another user. A `view_id` in a tile must be a view of this user or a standard view. |

| Method, path | Request | Reply |
|---|---|---|
| `GET /boards` | | `{boards: list of {board_id, title, block_count, edited_text, pinned, start_page, preview: list of {view_id, title}}}` |
| `POST /boards` | `{title (1..50), tiles?}` | 201 Board |
| `GET /boards/{id}` | | `{board_id, title, revision, pinned, start_page, tiles}` |
| `PUT /boards/{id}` | `{title, tiles, revision}` | Board |
| `PUT /boards/{id}/pin` | `{pinned: bool}` | `{pinned}` |
| `PUT /preferences/start-page` | `{board_id or null}` | `{board_id}` |

Errors: 401, 403, 404, 409, 422 (`limit_reached`, unknown view). `tile_id` is made by the server when empty.

Tables: `boards` (board_id, title, tiles jsonb, revision, created_at, updated_at), `user_preferences` (pinned_board_id, start_board_id).

| Field | Component |
|---|---|
| `title`, `block_count`, `edited_text`, `pinned`, `preview` | `boards/Library` cards |
| `tiles`, `wide`, `chart_kind`, `revision` | `boards/Studio` |
| `title`, `pinned`, `start_page` | `boards/View` head buttons |
| `boards[].title` | `boards/SaveDialog` and drop targets of `boards/PinButton` |

#### Watchlist

| ID | Requirement |
|---|---|
| DSH-8 | A rule: measure, optional value of the ranking dimension, above or below, limit, enabled. New, edit, pause, delete. |
| DSH-9 | Measures offered: main and default KPIs of areas the user may see. The limit is typed in the unit of the measure, which the form shows. The server returns it as text. |
| DSH-10 | State when the page opens: the last 30 complete days. No background job, "No notifications are sent". |
| DSH-11 | The server calculates value, state (`within`, `triggered`, `paused`, `no_data`, `unavailable`), difference to the limit, the two bar positions and the number of rules outside their limits. |
| DSH-12 | A rule that cannot run shows its state and does not count. A paused rule runs no query. |
| DSH-13 | Button "Investigate" is hidden. |

| Method, path | Request | Reply |
|---|---|---|
| `GET /watch-rules` | | `{rules: list of {rule_id, area, measure, measure_label, scope_value?, scope_label, above, limit, limit_text, unit_label, enabled}, options}` (no query). `options`: measures and scope dimension |
| `POST /watch-rules` | `{area, measure, scope_value?, above, limit, enabled}` | 201 rule |
| `PUT /watch-rules/{id}` | same | rule |
| `DELETE /watch-rules/{id}` | | 204 |
| `POST /watch-rules/check` | | `{period_text, outside_count, rules: list of {rule_id, state, value_text?, difference_text?, value_position?, limit_position?, message?}}` |

Errors: 401, 403, 404, 422. Table: `watch_rules`.

| Field | Component (`watch/`) |
|---|---|
| `outside_count`, `period_text` | Summary box of `HomeWatch` |
| `measure_label`, `scope_label`, `above`, `limit_text` | Rule row |
| `state` | "Paused", "Triggered", "Within limit" |
| `value_text`, `difference_text` | Value and "vs limit" |
| `value_position`, `limit_position` | Bar and limit mark |
| `options`, `unit_label`, `limit`, `enabled` | Rule dialog |

Files: `db/boards.py`, `db/watch.py`, `flow/watch.py`, `api/routes_boards.py`, `api/routes_watch.py`, `boards/`, `watch/`.

Tests `tests/test_ui_boards.py`, `tests/test_ui_watch.py`: all DSH rules; user 2 gets 404 on each route; 409; limits; above, below, exactly at the limit (not triggered); a limited user's value uses the limited rows; paused runs nothing; delete-tenant. Vitest: drag, save, conflict, unused filter, counts from the server.

### 6.3 Step 17: Home (Dev 4)

| ID | Requirement |
|---|---|
| HOM-1 | Date (client's time zone), client name, area. Area choice only when the user has more than one. |
| HOM-2 | Period 7, 30, 90 days: each block is run with `period_days`. |
| HOM-3 | Main KPI with change and chart by the split dimension; Flow / Columns and highlight are browser only; the value of each split part is server text. A KPI that cannot be added is shown as one line, never split (`additivity` decides). |
| HOM-4 | Up to three other KPIs of `default_kpis` with small charts. |
| HOM-5 | "In focus": biggest fall and biggest rise of the main KPI over the ranking dimension, against the period before, found by the warehouse ranking and code, with a sentence made by code. No AI, no "explains x%", no projection. A click asks the question that the server gives. |
| HOM-6 | Ranking section: ranking list, choice of value and page filter; for the chosen value: current value, change, trend, share of total (only for a KPI that can be added), and the other default KPIs. All numbers from the server. |
| HOM-7 | "On your desk": the user's boards, pinned first. Watchlist section: `watch/HomeWatch`. |
| HOM-8 | A section without its page setting is absent. No page settings at all: "This page is not set up yet" and a link to Ask. |
| HOM-9 | Opening Home twice with the same data sends no second warehouse query (conditions of SAV-7). |
| HOM-10 | A second made-up company with other names, currency and number format shows a correct page. |

**`GET /home`** query `area`. No warehouse query.

Reply: `{date_text, client_name?, area_label, periods: [7,30,90], sections: {main?: {view_id, split_label}, kpis: list of {view_id}, focus?: {view_id}, ranking?: {view_id, detail_view_id, label, filter_dimension?, filter_label?}}}`. Errors: 401, 403, 404.

Blocks run with `POST /views/{view_id}/run`. `ranking.detail_view_id` is the `ranking_detail` view; it takes the chosen value in `filters`. `focus` returns `items: list of {kind: fall/rise, title, text, tone, question}`.

| Field | Component (`home/`) |
|---|---|
| `date_text`, `client_name`, `area_label`, `periods` | Head of the page |
| `main`: `chart`, `kpi`, `change`, `split_label` | Main number, chart, split legend (`series_total_text`) |
| `kpis`: `kpi`, `change`, `trend` | Three KPI cards |
| `focus.items` | "In focus" |
| `ranking`: `table`, `chart` | Ranking list |
| `ranking_detail`: `kpi`, `change`, `trend`, `share`, `others` | Panel of the chosen value |
| `GET /values` | Value and page filter selects |
| `GET /boards` | "On your desk" |

Tables: none. Files: `api/routes_home.py`, `flow/home.py`, `home/`.

Tests `tests/test_ui_home.py`: sections follow the settings; focus equals hand-written SQL, also for a "decrease is good" KPI; hidden dimension gives no section and no name; share only for additive. Vitest: one failed block, period change.

### 6.4 Step 18: New chart kinds (Dev 2, in round 4)

| ID | Requirement |
|---|---|
| CHT-1 | Treemap: one split, measure can be added, no negative value, result not cut. |
| CHT-2 | Heatmap: two splits (for example date and a category), at most 31 by 12 cells; a missing cell is empty, not 0. |
| CHT-3 | Scatter: two measures over one split with 3 or more points; each axis has its unit. |
| CHT-4 | Stacked columns over time: date and a second split, measure can be added. |
| CHT-5 | Donut: only a measure that can be added, no negative value, at most `max_share_slices`. |
| CHT-6 | `additivity` decides, not the word "average". |
| CHT-7 | The chart list holds the chosen kind and the kinds in `alternatives` that are correct for this result. Alternatives use only data already fetched; no extra query. |
| CHT-8 | Each chart has a note made by code (`note`) and a title from the server. Axis ticks and tooltips use server text. |
| CHT-9 | Funnel, waterfall, driver bars, demand range: not offered. A question that names one gets the chosen correct kind. |

API: fields of `VisualSpec` (4.1). Files: `flow/visuals.py`, `flow/step_visuals.py`, `charts/Treemap`, `Heatmap`, `Scatter`, `StackedTime`, `ChartList`. Tests `tests/test_ui_charts.py`: each rule with a passing and a failing result; share texts equal hand-written SQL; a masked or "fewer than N" point is not drawn. Vitest: list equals server kinds.

## 7. Dark style

| ID | Requirement |
|---|---|
| THM-1 | One file, `styles/theme.css`, holds the colour names: page, surface, subtle, hover, border, border-strong, text, muted, faint, brand, brand-hover, brand-soft, ok, warn, info, err (with their soft forms), series-1 to series-6. No other file of `features/questions` has a literal colour or `bg-white`, `text-neutral-*`. Charts read the same names. This holds from round 4. |
| THM-2 | Dark = attribute `data-theme="dark"` on the root, with the values of the U1 case screens. The class `.dark` of the design is the primary button and is renamed `.primary`. |
| THM-3 | Round of step 16: switch on Ask (with answers, progress, evidence, history) and Dashboards (with watch dialogs). Round of step 17: Home. A screen without dark support stays light. |
| THM-4 | The choice is remembered in the browser. Print is always light. Text contrast at least 4.5 to 1. |

The team split does not name this work. Proposal: Dev 4 owns `theme.css` and `theme.ts` in round 5 (Q-5). Because of THM-1 no other developer's files change for it.

Tests: a search for literal colours; Playwright pictures of each screen, both styles; charts change with the style.

## 8. The 21 case screens

| Case | Server source | Step that fills it |
|---|---|---|
| 1 Question back | `status: clarify`, `clarify_question`, `clarify_options` | 11 |
| 2 Cannot answer | `status: not_covered`, `message`, `offered_alternative` | 11 |
| 3 No data | `status: empty`, `message`, `follow_ups` | 11 |
| 4 Only a part | `status: partial`, `message`, `overflow_clauses` | 11 |
| 5 Error | `status: error` or HTTP error; `trace_id` as reference; "Try again" sends the question again | 11 |
| 6 No access | `status: policy_denied`, `message`; button asks "What can I ask about?" | 11 |
| 7 Several answers | `answers[]`, `turn_summary`, `overflow_clauses` | 11 |
| 8 Text left out | `narrative: null`, `narrative_notice` | 11 |
| 9 Notes | `notes`, `partial_buckets` | 11 |
| 10 Old data | `stale_text` | 11; filled when items step 6 is merged |
| 11 Correct or wrong | `/verdict` | 11 |
| 12 One block loading or failed | `saved/Block` | 15 to 17 |
| 13 Without a number | routes explain, catalog_overview, distinct_values, acknowledge | 11 |
| 14 Data problem | `warnings` | items step 6 |
| 15 Target | `benchmark.status: compared` | items step 9 |
| 16 No matching target | `benchmark.status: no_match` | items step 9 |
| 17 Rules in words | `rules` | items step 10 |
| 18 Masked values | masked text in `data`, a note | items step 3 |
| 19 Small groups | cell text "fewer than N", raw value null, a note | items step 3 |
| 20 One level down | `level` | items step 7 |
| 21 Dated notice | `notices` | items step 9 |

For cases 14 to 21 the onboarding step owns the calculation and fills the field of 5.1.2. A field that is null shows nothing.

## 9. What is not possible yet

| Item | What the screen does or says |
|---|---|
| Root cause, "why" | No button, example or block. A "why" question gets the server's answer of today, shown as text |
| Forecast, demand slider | Hidden. A forecast question shows case 2 with the server's text |
| Funnel | Not offered: the model has no stages |
| Sign-in | "Paste your access token" |
| Scope while typing | Nothing is shown |
| Data date | Absent until items step 6 fills freshness |
| Warnings, targets, rules, masked, levels, notices | Absent until their items step |
| Cache for Home and boards | No cache until items step 6; blocks work |
| Why an old answer is hidden | "You no longer have access to this answer." No reason |
| Delete a chat or a dashboard | No button (Q-4) |
| Explain change, Investigate, Contributors, Outlook, projection | Hidden |

## 10. Files for each developer

Each new file belongs to the developer of its step. A change in a file of another developer is asked from that developer. Migration numbers come from the lead. Mocks and tests are one file per area (`mocks/<area>.ts`, `tests/test_ui_<area>.py`).

**Seam of round 4:** the files of section 4.1 (Dev 3 backend, Dev 4 frontend). After it, each file has at most one owner below; `api/serve.py`, `contracts/`, `s1/`, `config.py`, `llm/`, `trace/vocabulary.py`, `api/app.py`, `api/common.py`, `api/web.py`, `flow/viewer.py`, `db/user_scope.py`, `charts/registry` are not changed again in round 4.

**Round 4** (after the seam of round 4)

| Developer | Backend | Frontend (`features/questions/`) |
|---|---|---|
| Dev 1 (12, 13) | `flow/evidence.py`, `flow/progress.py`, `api/routes_evidence.py`, `api/routes_progress.py` | `evidence/`, `progress/` |
| Dev 2 (18) | `flow/visuals.py`, `flow/step_visuals.py` | `charts/` Treemap, Heatmap, Scatter, StackedTime, ChartList |
| Dev 3 (14) | `db/conversations.py`, `flow/access.py`, `flow/s4_session.py`, `flow/followup.py`, `api/routes_conversations.py`, migration | `history/` |
| Dev 4 (11) | `flow/turn.py`, `flow/b14_answer.py`, `flow/step_narrate.py`, `flow/b12_narrate.py`, `flow/steps.py`, `flow/number_text.py`, `flow/card_view.py`, `api/routes_me.py`, `offline/verdict.py`, migration | `shell/`, `ask/`, `answer/`, `states/`, `charts/` Line, Bars, Donut, `api/`, `styles/` |

Dev 4 fills `text`, `tone` and `axis_ticks` for all visuals in `flow/card_view.py`, also for the new kinds of Dev 2.

**Seam of round 5** (Dev 3, first delivery of step 15): `contracts/ui.py` (`BlockResult`, view requests), `api/app.py` (empty routers), `api/serve.py` if wiring is needed, `trace/vocabulary.py` if needed, `flow/run_plan.py` (moved out of `offline/engine_runner.py`), and `saved/Block` with its mock. These files are not changed again in round 5.

**Round 5**

| Developer | Backend | Frontend |
|---|---|---|
| Dev 3 (15) | `flow/standard_views.py`, `flow/saved_views.py`, `db/views.py`, `api/routes_views.py`, `flow/turn.py`, `gateway/`, `config.py`, migration | `saved/` (`ExtraBlocks`, `SortedTable`; not `Block` after the seam) |
| Dev 1 (16) | `db/boards.py`, `db/watch.py`, `flow/watch.py`, `api/routes_boards.py`, `api/routes_watch.py`, migration | `boards/`, `watch/` |
| Dev 4 (17, dark) | `api/routes_home.py`, `flow/home.py` | `home/`, `styles/theme.css`, `theme.ts`, `shell/` |
| Dev 2 (T3) | `tests/fixtures/companies/` | `frontend/tests/e2e/`, `tests/test_ui_second_company.py` |

**T3:** the second company has other names, a currency with a suffix or another prefix, decimal comma, another time zone, other page settings, and one area without `ranking_dimension`. Ask, chats, a board, watchlist and Home are checked against hand-written SQL.

## 11. Dependencies and early start

Build order inside a round: seam, then failing tests (show output), lead review, code.

| Step | Needs | Can start before items steps 5 to 10 are merged |
|---|---|---|
| 11 | Seam 4 | All of cases 1 to 9, 11, 13. Cases 14 to 21: screens against mocks with the fields of 5.1.2. Data date waits for step 6 |
| 12 | Seam 4; the store of step 14 for reading | Evidence builder and screen; the route against the interface of `db/conversations.py` |
| 13 | Seam 4 | All |
| 14 | Seam 4 | All. Access record covers `pii` values that exist today; step 3 adds new values without a change here |
| 18 | Seam 4 | All; level and masked cases are tested after steps 3 and 7 |
| 15 | 14 (stored plans); items step 2 runner | All except SAV-7 and HOM-9, which need the freshness of step 6. Gates of steps 6 to 10 apply automatically |
| 16 | `saved/Block` and `POST /views` | Tables, routes and screens against mocks |
| 17 | 15; page settings (seam 4) | Route and screen against mocks |
| T3 | 11 to 17 | Company fixtures and SQL |

Release check of each step: each number on the screen equals the value of the server's reply; no sample number or fixed design name in the code; the full test suite passes with no old test changed, except lists of codes, tables or settings.

## 12. Decisions (Q-1 to Q-3 by the owner, 23 Dec 2026; the others by the lead as recommended)

| # | Question | Decision |
|---|---|---|
| Q-1 | A user lost access to data of an old answer: hide it or show it? (open in the UI plan.) Also when a newer model removed a used name | Hide, by CNV-9. A removed name hides too, because the right cannot be checked |
| Q-2 | Who sees SQL, tables, cost and model? (only recommended in the UI plan.) Does it also hold for the metrics of `/ask`, which carry cost today? | Everybody. No role check in the screens or the API, also for `/ask` |
| Q-3 | Extra blocks on each answer cost queries on the client's warehouse | Load after the answer; "by split over time" only when opened |
| Q-4 | The design has no delete for chats and dashboards, and no limit on how long chats are kept | Add delete for dashboards (and their views); keep chats until the client is deleted; ask the designer for a chat delete if the owner wants one |
| Q-5 | Who does the dark style? The team split does not say | Dev 4 in round 5 (section 7) |
| Q-6 | Page limits: 12 blocks per board, 50 boards, 20 watch rules; each block has its own statement cap | Accept these values |
| Q-7 | How does a user get a token on the served UI before the sign-in of Phase A exists? | Paste a token made by a command; test use only. No sign-in in Phase B |
