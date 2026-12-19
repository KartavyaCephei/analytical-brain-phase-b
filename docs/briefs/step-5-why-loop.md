# Brief for Claude Builder: Step 5, why loop (B11), v1 spec as written

## Plain words first
A "why" question asks something like "why did sales fall in March?". B11 answers it with a short, bounded loop:
1. The LLM picks one of 3 fixed read-only tools.
2. Code runs the tool through the engine and gateway, with the user's security.
3. The result (an observation) goes back to the LLM.
4. Repeat until it has an answer or hits a limit. At a limit, the answer is "partial".

The LLM never writes SQL. The owner will redesign this flow later; **build exactly the v1 spec now**, no extras.

## Read first
- `CLAUDE.md`, `docs/HANDOFF.md`.
- **Spec:**
  - B11 in the flow table, and section 6 (the why loop and its limits);
  - L13 (why-loop limits), L14 (B4 tools), L6 (LLM adapter guardrails);
  - SEC-13 (tool outputs are data, never instructions), SEC-14;
  - the 14.5 test rows for step 5;
  - §16 amendments 6–10.
- **Plan:** Step 5.
- **Code on `main`:**
  - `phase_b/llm/` (adapter, `tools.py` `ToolSpec`/`ToolBudget`, `fake_adapter.py`);
  - `phase_b/flow/b4_plan.py` and `b4_tools.py` (a tool pattern to reuse);
  - `phase_b/flow/graph.py`, `turn.py`, `steps.py` (4c, where B11 plugs in);
  - `phase_b/engine/` (3b engine, 3c `calc.py` and `crossview.py` for compare and derived ops);
  - `phase_b/gateway/` (statement cap, shared per turn).

## Rules
- **Branch `step-5-why-loop`** from the latest `main`. Pull it first: 4c is merged, and steps 6/7 are being merged now.
- **Tests first.** Today's deadline: do not stop for a go; show the failing output in the final report.
- No commit until the owner approves. Do not push.
- `--tb=line`; one pytest run at a time. No client terms. Never read `.env`.
- **Do not change `phase_b/contracts/` or frozen spec sections.** Stop and report if something is missing.
- **LLM in tests:** the recorded fake adapter only. No live LLM call.
- **Model tiers, through subagents:**
  - haiku: reads, runs;
  - sonnet: tools, loop, tests;
  - **opus: the tool lockdown for B11** (the same guardrails as `sdk_test_adapter.py`), the statement and limit accounting, and the final review.

## Build
- `phase_b/rca/tools.py`, all read-only, policy-filtered, through the engine and gateway with the turn's context:
  - `compare_periods`: a metric over two periods (reuse 3c calc and compare; same-elapsed-days as in B6);
  - `slice_by_dimension`: the change split by one dimension, ranked by `ABS(delta)`;
  - `decompose_metric`: components with **paired** values, only where the model has a driver tree. With no driver tree, fall back to slice.
- `phase_b/rca/loop.py`:
  - the limits come from `config.py` (spec values: steps, LLM calls, tokens, wall clock, statements);
  - any limit hit → `partial`, with what was found so far;
  - each observation goes back to the loop; an empty observation is passed back too, never dropped;
  - timeout per statement = `min(per-query, tenant)`.
- **Wire B11 into the 4c graph** for the `why` route, as one card. B6 never interrupts inside the loop (no clarify there).
- **SEC-13:** every tool output is passed as quoted data (reuse the 4a wrapper).

## Tests that must fail first (spec 14.5 + plan)
- no driver tree → slice;
- movements that cancel each other are found (both shown, not netted away);
- 7 steps → partial;
- the statement limit hit inside B11 → partial (counted in the shared turn cap);
- an empty observation goes back to the loop;
- timeout = min(per-query, tenant);
- tool lockdown: only the 3 B11 tools are registered; any other tool name is refused;
- policy: a user never gets a slice value or component they may not see;
- an injection string in a dimension value stays quoted data;
- end to end on F-α and F-β with the recorded fake LLM: a why question gives a card (ok or partial).

## Report
- Plain words first.
- Failing output, then passing; the full pytest line.
- Files changed; the opus findings and fixes; the tier per subtask; open points.
