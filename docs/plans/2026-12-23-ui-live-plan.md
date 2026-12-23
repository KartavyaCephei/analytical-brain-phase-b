# Plan: every item of the new UI works with live data

Version 2, 23 Dec 2026 (owner decision: chats are stored in full, 10 turns at a time). Draft for the owner. No spec and no code before the owner's yes.
Read: branch `ui`, commit `091a738` (the whole Q&A page: `frontend/src/features/questions/`). The screens were also opened and looked at with their sample data.
Our code was read at commit `72bdfff`.

**Goal.** Each item that the designer shows on the Q&A screens shows real data of the client, through our question flow.

**Limits**
- The look of the design stays. Only the source of the data changes.
- No number on the screen may be invented. Every number comes from a query or from a calculation in code.
- Nothing is fixed to one client. "Markets", "Channels", "Products", "India", the rupee sign and the four KPIs become settings of the client's model.
- Every query goes through the gateway, with the rights of the user who looks at the screen.
- The "why" (root cause) items wait for the owner's plan.
- The onboarding screens in the same branch belong to Phase A. They are not part of this plan.

## 1. The main fact

The page has no connection to a backend for questions. All answers, numbers, SQL, times, costs and model names are made up in the browser (`model.ts`, function `report()`; `Questions.tsx`, function `AnswerEvidence`). Chats, dashboards and alert rules are kept only in the browser.

**Groups used in the tables**

| Group | Meaning |
|---|---|
| **A** | Our backend has it. Connect it |
| **B** | Small addition to our answer |
| **C** | New backend part |
| **D** | Waits for the "why" plan |
| **E** | The design invents this number. It needs a real source first |

## 2. Each item of the design

### 2.1 Top bar and general

| Item | Source today | What is missing | Group |
|---|---|---|---|
| Logo; tabs Home, Ask, Dashboards | - | Nothing | A |
| Link "Onboarding" | Phase A | Address of the Phase A screens; show it only to users who may use it | B |
| Text "Sample data · Preview" | - | Becomes the client name and "Data up to <date>" | C (section 3.3) |
| Button "Explore" (list of all screens) | - | Preview help. Shows only screens that work | A |
| Conversation drawer, Ctrl+K | - | Section 3.4 | C |
| Signed-in user (`/me`) | Our API checks a signed token, but has no sign-in and no `/me` | A small `/me`: user, client name, locale, today's date in the client's time zone. Sign-in stays in Phase A; until then the test token | B |

### 2.2 Ask page

| Item | Source today | What is missing | Group |
|---|---|---|---|
| "Sales workspace · India" | - | Client name and default business area from the model | B |
| Question box, Enter to send, Shift+Enter for a new line | `POST /ask` | Nothing | A |
| Line under the box **while typing** (type, market, metric, product, days) | The browser guesses with word rules | We only know this after the AI has planned. Before: show nothing. In a follow-up: show the real scope of the last answer | B |
| "Question type detected automatically" | The planner chooses the route | Nothing | A |
| "Sample data through <date>" | Field `data_as_of` exists, never filled | Section 3.3 | C |
| Three example cards with questions | - | Examples made from the default KPIs of the model. The small charts are drawings; they get real values from a saved view | C |
| Example "Root cause" | - | - | D |
| Example "Forecast" | We refuse a forecast today | Section 3.8 | E |

### 2.3 "Analysis in progress"

| Item | Source today | What is missing | Group |
|---|---|---|---|
| Four phases with a bar and "2 / 4" | `/ask` answers only at the end | Progress messages during the run (section 3.5) | C |
| Phase 1: chips (metric, market, product, days) | The plan (B4, B6) has them | Send them as display names | C |
| Phase 2: "Matching records", last four dates with values | B10 has them | Send values only after the checks of B10. Never raw rows | C |
| Phase 3: chart | B10 and the chart step | The same | C |
| Phase 4: "Checking totals" | B13 checks the numbers of the text | Real result of the check | C |
| Link "Show answer" (skip) | In the design the answer is ready at once | Remove it, or show it when the numbers are ready and only the text is still missing | B |

### 2.4 Answer page (Analysis)

| Item | Source today | What is missing | Group |
|---|---|---|---|
| Question bubble, answer below, several turns | We answer each turn | Nothing | A |
| Line "Analysis / All India / All products / dates" | `filters_applied`, `date_ranges` of the card | One ready line with display names | B |
| **Big headline** | The AI already writes it and code checks its numbers. It is used only for the summary of several cards and is **not sent to the UI** | Field `headline` on the card | B |
| Text below the headline | `narrative` | Nothing | A |
| "Copy answer", "Print answer" | - | Browser only | A |
| Main chart | `charts` | Section 2.5 | A / B |
| Chart type list | We send one kind for each chart | The list of kinds that are correct for this result, decided by code | B |
| Chart title and note below | `title`, `subtitle` | Note text for each kind | B |
| Table "Period comparison": all KPIs, previous, current, difference, change | Works when the user asks a comparison. Not added to each answer | An extra block (section 3.6) with the KPIs of the model | C |
| Small bar and colour beside the change | - | Colour from `higher_is_better`. The design makes every rise green; a rise of returns is bad. Without the setting: neutral colour | B |
| Sort by column | - | In the browser, when all rows are there. For a cut list: a new query | A |
| Table "Revenue by market", "Top five / All 36 markets" | Works when asked | An extra block (section 3.6). "All N" uses the real number of rows and tells when the list is cut | C |
| Click on a market in the table | - | Opens that market on Home | C |
| "Revenue by channel" (opens), daily composition | Works when asked | An extra block, loaded when the user opens it | C |
| "How this was calculated" | `how_made`: definitions, filters, dates, blanks, notes | Nothing | A |
| CSV | - | From the rows that we already send. Text that starts with `=`, `+`, `-`, `@` gets a guard, so Excel does not run it | B |
| Pin on each block | - | Section 3.4 | C |
| Follow-up buttons ("And Maharashtra?", "Same for last week") | Field `follow_ups` exists but **is never filled on the card**; the text step makes some | Send them. Add changes of period and of value, made by code from the current plan | B |
| Button "Project the next 90 days" | - | Section 3.8 | E |
| Button "What drove this change?" | - | - | D |

### 2.5 Chart kinds

| Kind in the design | We have | What is missing | Group |
|---|---|---|---|
| Line, now and before (dashed) | Line; two periods possible | Mark the "before" line | A |
| Stacked columns | `stacked_bar` | Over time by a second split | B |
| Donut | `donut` | Nothing. Only for numbers that can be added | A |
| Treemap | No | New kind. Only for numbers that can be added and are not negative | B |
| Heatmap (day and channel) | No | New kind, needs two splits | B |
| Scatter (two numbers) | No | New kind, needs two measures by one split | B |
| Funnel | No | The design takes orders × 8, × 3, × 1.5. Shown only when the client's model has the real stages | E |
| Waterfall, Driver bars | - | - | D |
| Demand range (forecast) | No | Section 3.8 | E |

The rule in the design "an average is never split" is too simple. Our code already knows for each number whether it can be added (`additivity`). That rule decides.

### 2.6 Evidence

| Item | Source today | What is missing | Group |
|---|---|---|---|
| Choose the answer (original, follow-ups) | - | Section 3.4 | C |
| Total time | `latency_ms` | Nothing | A |
| Total cost | `cost_usd` | "Unknown" when the provider gives no cost. Never 0 | A |
| Step 1 "Interpret the question": time, cost, model | Call records of the planner | Send them for each step. The design shows GPT names; we show the real model | B |
| Step 1: metric and its definition, dimensions | `definitions`, the plan | Display names | B |
| Step 2 "Set the data scope": tables and columns, joins, filters | The model and the plan have them | A list made by code. This step uses no AI: "no AI, $0" | B |
| Step 3 "Calculate the result": metric expression, SQL, parameters | SQL is sent only to a role with `can_view_sql` | Expression and parameters, with the same right. A value from a row right is never shown | B |
| Step 4 "Choose the initial chart" | Code chooses | The rule that was used, in words. "No AI" | B |
| Steps that the design does not show | We also have the search, the writing of the text and the number check | Add them, so that the sum of the steps is the total | B |
| Reason text of each step | The design has fixed text | Text from code about what really happened. The AI is not asked for a reason | B |

### 2.7 Conversations

| Item | Source today | What is missing | Group |
|---|---|---|---|
| History at the left, full page, drawer, search | We keep the plan of each turn for follow-ups, not the full question. No API to read it | Section 3.4 | C |
| Save (bookmark), All / Saved, number of questions, date, type | - | Section 3.4 | C |
| Number and small chart in the list | - | From the stored answer of the last turn | C |
| Open an old chat | - | Shows the stored answers as they were. No AI and no warehouse query. The newest 10 turns first; 10 older turns each time the user scrolls up | C |
| Follow-up in an old chat | Works only for 30 minutes after the last answer (`session_ttl_minutes`) | Uses the stored plan of the last turn, also after 30 minutes. The new answer uses today's data and today's rights | C |
| New chat | A new session id | Nothing | A |

### 2.8 Home (Daily brief)

| Item | Source today | What is missing | Group |
|---|---|---|---|
| Date and place | - | Today in the client's time zone; client name | B |
| Period 7 / 30 / 90 days | - | Saved views with this period | C |
| Main number, change, chart by channel, Flow / Columns, click to highlight | Each part can be calculated | Saved views (section 3.1) and page settings (section 3.2) | C |
| Three more KPIs with small charts | `default_kpis` in the model | The same | C |
| "In focus": biggest fall, biggest rise | - | Code finds them in the ranking and writes the sentence. No AI | C |
| "In focus": "explains 64% of the drop" | - | - | D |
| "In focus": projection | - | Section 3.8 | E |
| Markets: ranking, choice of market and product, trend, share, orders, margin | Each part can be calculated | Saved views and page settings | C |
| Button "Explain change" | - | - | D |
| "On your desk" | - | Section 3.4 | C |

### 2.9 Watchlist

| Item | Source today | What is missing | Group |
|---|---|---|---|
| Rule: metric, market, above / below, limit; new, edit, pause, delete | - | Section 3.4 | C |
| State, current value, distance to the limit, bar | - | Calculated when the page opens (last 30 days). The design says "no notifications sent", so no background job is needed | C |
| Number of metrics outside the limit | - | The same | C |
| Button "Investigate" | - | - | D |

### 2.10 Dashboards

| Item | Source today | What is missing | Group |
|---|---|---|---|
| List, create, open, preview, pin, start page | - | Section 3.4 | C |
| Studio: add, move, drag, resize, remove a block, saves automatically | The screen part exists | Save on the server | C |
| Blocks Trend, Channels, Performance, Markets, Metric | - | Saved views | C |
| Block Contributors | - | - | D |
| Block Outlook | - | Section 3.8 | E |
| Filters market, period, product for the whole board; Reset | - | The server puts them into each saved view. A block that has no such split shows "filter not used here" | C |
| Drag a chart from an answer onto a dashboard | - | Saves the plan of that chart | C |

## 3. The new backend parts

### 3.1 Saved view: run a plan again without AI
Home, dashboards, watchlist and extra blocks all need the same thing: a stored plan that runs again.
- It uses the existing steps: dates, checks, rights, query, facts, chart. No AI call.
- The plan is made and stored on the server. The browser sends only its id. The server never accepts a plan from the browser.
- Rights and model version are checked on each run. If a name no longer exists, the block says so.
- Dates must stay relative ("last 30 days"). Our follow-up base changes them to fixed dates (`followup.base_of`), so it cannot be used here. If it were, a daily chart would stop at one day.

### 3.2 Page settings in the model
New optional settings for a business area: main KPI, other KPIs (`default_kpis` exists), split for the ranking ("Markets"), split for the main chart ("Channels"), filter for the page ("Product"). The names on the screen come from the model. Without a setting, that part of the page is not shown.

### 3.3 Freshness of the data
- The fields for "data as of" and the check for old data exist. I found no code that fills them.
- **Because of this, our result cache is never used** (`cache_key` gives no key without freshness, and `turn.py:232` passes none). Each opening of Home would send all queries to the client's warehouse again.
- So this part comes before Home and dashboards. It is also a part of item 21 of the onboarding items plan.
- Pages get their own limit for warehouse queries. Today the limit is 12 for one question.

### 3.4 Storage for each user
**Chats are stored in full** (owner decision, 23 Dec 2026): the question, the complete answer (headline, text, chart and table values, how it was calculated, Evidence) and the plan for follow-ups. This replaces the old rule that session memory never holds values or answer text. The trace log still holds none.
- Turns are read in pages of 10, newest first.
- Each answer shows the date and time when it was made.

New tables: conversations and turns, saved mark, dashboards with blocks, pin, start page, watch rules.
- Same protection as our other tables: forced row security for each client, and only the user's own rows.
- "Delete a client" deletes them too.
- New API calls to read and write them. Today the API has only `/ask`, `/clarify` and `/verdict`.

### 3.5 Progress during a question
`/ask` gets a second form that sends short messages while it works: phase, chips, first values, chart, text. Not from the trace log, because the log must not hold text or values.

### 3.6 Extra blocks of an answer
The design shows more than the user asked (all KPIs, by market, by channel). These are saved views that load **after** the answer. They do not slow the answer and use no AI.

### 3.7 Numbers as text
Our number format (lakh, crore, currency, German style) is in Python. The new UI is in another language and cannot use it. The server sends each value also as ready text. Then the chart, the table and the sentence always show the same number.

### 3.8 Forecast
The design adds 3%, 8.2% and 14% to the last month, and shows ±10%. That is not a forecast. We need a real calculation: enough history, season, a range from the past errors, and a clear refusal when the history is too short. The slider "Demand shift" is then a simple change in percent on top of the result. This needs its own spec.

## 4. What the design does not show, but a live answer needs

A real first question can already give any of these. The designer must give them a place.
1. A question back to the user, with options and free text.
2. "I cannot answer this", with the reason and another offer.
3. No data found; only a part found; error; no access.
4. Several answers to one message, a short summary, and parts of the question that were not answered.
5. "The text was left out because a number did not match".
6. Notes on the answer (blanks, unfinished month, no value for a group).
7. Warning that the data is old.
8. The buttons for "correct" or "wrong". We need them to learn.
9. Loading and failure of one block on Home or on a dashboard.
10. Answers without a number: explanation of a term, list of values, "what can I ask".

Until the designer has drawn them, we use the simple parts that exist in the same branch (Alert, EmptyState, Skeleton).

## 5. How it comes into our repository
- The branch `ui` has no common history with our branches. It is not merged. We copy the Q&A page and the shared parts that it needs into a new branch.
- `model.ts` (made-up numbers) is replaced by a part that calls our API. `plots.tsx` gets real data in place of its report.
- The Streamlit test page stays until the new UI can do the same.
- The one file with 3,043 lines is divided by screen.

## 6. Order

| Step | Result on the screen | Needs |
|---|---|---|
| 1 | Ask and Answer with real data: headline, text, charts, table, follow-ups, how calculated, copy, print, CSV; all cases of section 4 | 3.7 |
| 2 | Evidence with real steps, times, costs, models | 1 |
| 3 | Progress during the question | 1 |
| 4 | Conversations: history, search, saved, open again | 1 |
| 5 | Saved views and freshness, extra blocks of an answer | 1 |
| 6 | Dashboards and studio | 5 |
| 7 | Watchlist | 5 |
| 8 | Home, markets, in focus | 5 |
| 9 | Treemap, heatmap, scatter (funnel only with real stages) | 1 |
| 10 | Forecast | own spec |
| 11 | "Why" items | the owner's plan |

Items of a later step are hidden until they work. They never show sample numbers.

## 7. Decisions for the owner

| # | Question | My recommendation |
|---|---|---|
| 1 | Forecast | Build a real one with its own spec. Hide the forecast items until then |
| 2 | Old chats | **Decided by the owner (23 Dec 2026):** stored in full, shown as they were, 10 turns at a time. Open point: if the user lost access to that data later, hide that answer (recommended) or still show it |
| 3 | Extra blocks on each answer | Load them after the answer. "By channel" only when the user opens it. They cost queries on the client's warehouse, but no AI |
| 4 | Who sees what in Evidence | All: steps, time, definitions, filters. Only roles with the SQL right: tables, joins, SQL, parameters. Cost and model: only the same roles |
| 5 | Funnel | Only when the model has the real stages |

## 8. Relation to the onboarding items plan
- This UI is the last part of `onboarding-items-plan.md` (version 6): steps 11 to 18 there are steps 1 to 9 here.
- The date of the data (3.3) is built earlier, in step 6 of that plan.
- Item 21 (changes after go-live, freshness) is needed for step 5 here.
- Item 10 (good / bad) gives the colours. The field exists already.
- Items 12 to 16 and 20 belong to "why" and wait.

## 9. Tests for each step (measures)
- Each number on the screen is equal to the value in the server's answer.
- No sample number and no fixed name of the design is left in the code (a search in the code proves it).
- A second made-up company with other names, currency and number format shows a correct page.
- An old chat shows exactly the stored answer, with no AI call and no warehouse query. A chat of 25 turns comes in pages of 10, 10 and 5.
- User 1 cannot open a chat, dashboard or rule of user 2.
- A user without the SQL right gets no SQL, table or parameter in the reply, not only a hidden button.
- Opening Home twice sends no second query while the data is the same.
