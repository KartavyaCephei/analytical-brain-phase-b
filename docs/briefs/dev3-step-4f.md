# Brief for developer 3: Step 4f, answer envelope (B14), session memory (S4) and masked tracing (B15)

## Plain words first
4f builds the last part of a turn, in three pieces:
- **B14:** turns the finished cards into the answer the user sees (`TurnResponse`), including the **"how made"** note that explains, in plain words, how each number was made and what was left out.
- **S4:** remembers each user's turns, so follow-ups like "now by month" or "table only" work.
- **B15:** writes a masked trace of every step for debugging, safe to keep.

Developer 2 builds 4d (shape and visuals) and 4e (narrate and number check) **at the same time**. Use fakes for their parts until they merge.

## Read first
- `AGENTS.md`, `CLAUDE.md`, `docs/HANDOFF.md`.
- **Spec:**
  - the 3-level response model (Turn → AnswerBlock → QueryRun);
  - section 8 contracts (`phase_b/contracts/response.py`, `run.py`);
  - section 10 (visual caps and the priority order);
  - B14, S4, B15 in the flow table;
  - SEC-4, SEC-7 (the trace allowlist), SEC-11;
  - the 14.4 flow test rows;
  - §16 amendments 8 and 10.
- **Plan:** **Step 4f**, with its coverage additions, the amendment 8 rule and the trace write rule.
- **Code on `main`:**
  - `phase_b/flow/steps.py`: **the interfaces you implement** (`AnswerStep`, `SessionStore`, `TraceSink`);
  - `phase_b/flow/turn.py` and `graph.py` (4c, which calls them);
  - `phase_b/flow/b5_clarify.py` (the "which card" function from 4b);
  - `phase_b/gateway/cache.py` (S5);
  - `phase_b/tenant_tag.py` (the hashed tenant tag you built);
  - `phase_b/api/` (yours).

## Rules
- **Branch `step-4f-answer-session-trace`** from the latest `main` (`57aaa97` or newer). Push the branch only.
- **Tests first;** show the failing output in your report. No commit to `main`.
- `--tb=line`; one test run at a time; no client terms; never read `.env`.
- **Do not change `phase_b/contracts/`.** If the response contract cannot hold something below, stop and ask.
- **The next free migration number is 009.** Ask the manager before using it: developer 2 may need it too.
- **AI tiers:** haiku for reads and runs, sonnet for code and tests, opus for the trace allowlist (SEC-7) and the final review. Report the tier per subtask.

## Build (plan Step 4f)
### B14 `phase_b/flow/b14_answer.py` (implements `AnswerStep`)
- **The `TurnResponse`, with the cards in order and the verdict ids.** The format is `<turn_id>:<sub_question_id>` unless 4c's card id says otherwise; check `turn.py`.
- **`max_charts_per_turn = 6` across all cards.** Extra charts move to `overflow_tables`, following the spec 10 priority order.
- **SQL is shown in HowMade only when the user has `can_view_sql`.**
- **HowMade must disclose, in plain words** (these are owner decisions):
  1. a dataset with `accepted_repeated_grain_rows`: "includes N rows that share a grain key with another row, kept as stored" (amendment 8; test with N, and without the field);
  2. a filter value or filter that B6 dropped because it was not found: for example "Zone 9 was not found and was left out". **Unknown and hidden values get the same text.**
  3. the remainder row = the sum of the dropped rows (3c rule);
  4. `latest_snapshot`: the snapshot date used (3c semi-additive note);
  5. a duplicate chart that was dropped (4d Q7);
  6. a refusal on a view that mixes tables with and without a row policy: "this view includes data you do not have access to" (amendment 10, F2);
  7. defaults applied: the default time range, and fixed default filters.
- **Unknown versus hidden refusals look the same to the user;** `policy_denied` stays only in the audit and logs.
- **Number and date display:** Babel, with the tenant locale; lakh/crore scales where the model says so; ISO dates become local dates here.

### S4 `phase_b/flow/s4_session.py` (implements `SessionStore`)
- Store turns per `(tenant_id, user_id, session_id)`; **another user's session is never readable** (4c already refuses with an audit row; keep that).
- Empty turns are kept. Active-card lookback for follow-ups uses the 4b `which card` function.
- **Display-only follow-ups** ("table only", "show in crores") re-render from S5 with **no new statement** while the cache entry is valid. When it has expired, the query runs again, visible in the trace (spec R2).
- **Clarify clean-up:** sweep expired and used `clarify_state` rows (owner decision, 4b).
- **Wire S5 data freshness,** so the cache can turn on: today `run_turn` keeps the cache off because no freshness value exists (4c note).

### B15 `phase_b/trace/spans.py` and `export.py` (implements `TraceSink`)
- **Spans are nested** turn → card → run; written **once** when a step completes (insert-only; `phase_b_app` has SELECT and INSERT only; an UPDATE must raise `InsufficientPrivilege`).
- **The export to Langfuse uses the SEC-7 allowlist only.** No question text beyond what the spec allows, no warehouse values, no secrets.
- **Tag** `tenant:<HMAC>` via `phase_b.tenant_tag.tenant_tag` (spec amendment 11 is being added for this field).
- `span(...)` must never raise.

## Tests that must fail first (plan + coverage additions)
- "now by month" after 2 cards → clarify;
- remove a filter after an empty turn;
- "table only" is re-rendered from S5 with no new statement;
- the broad question → `default_kpis`;
- spans are nested turn → card → run; an UPDATE on a trace row as `phase_b_app` → `InsufficientPrivilege`;
- the Langfuse export holds allowlisted fields only;
- a 2-question parallel turn: a verified `turn_summary` and 2 verdict ids;
- the broad single question: 3 runs → 1 KPI card + 2 charts, narrative ≤ 180 tokens (fake 4e), subtitles and `how_made` filled;
- 3 cards × 3 charts → 6 kept, 3 in `overflow_tables`;
- each HowMade disclosure 1–7 above (present when it applies, absent when not);
- `can_view_sql` false → no SQL in HowMade;
- another user's session → nothing read.

## Report
- Plain words first.
- Failing output, then passing; the full pytest line.
- Files changed; the opus findings and fixes; the tier per subtask; open questions.
