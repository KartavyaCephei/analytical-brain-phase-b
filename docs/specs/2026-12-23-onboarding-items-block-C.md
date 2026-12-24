# Spec: onboarding items, block C, steps 5, 6 and 7

23 Dec 2026. Reviewed by the lead. It extends `docs/specs/2026-12-23-onboarding-items-spec.md`. Plan: `docs/plans/2026-12-23-onboarding-items-plan.md`, version 7. The rules GEN-1 to GEN-6 and REL-1 to REL-5 of the spec apply. Every requirement has an ID and at least one test with that ID in its docstring.

| Step | Items | Owner | IDs |
|---|---|---|---|
| 5 Search and planning | 1, 2, 3, 4, 17 | Dev 1 | SRP- |
| 6 Honest answers | 5, 6, 21 | Dev 4 | HON- |
| 7 Levels | 7 | Dev 2 | LEV- |

No step builds "why" (RCA) work. Item 22 does not change.

Code places below were read on branch `onboarding-items` (block A). Line numbers can move. The function name counts.

## 0. Before the branches are cut

### 0.1 What must be merged

- Block A (step 1).
- Step 4 (new search). Step 5 uses its `joined_search`, `best_areas` and `area_directory` (`flow/b3_retrieve.py`) and its `get_area_members` tool (`flow/b4_tools.py`). Do not build a second area list. Its requirements keep the IDs SRCH-.
- Task T1 (test companies).

### 0.2 Base commit of the lead

Three steps need small changes in shared files. The lead makes them in one commit, before the steps branch. Each change alone changes no behaviour, so all old tests pass.

| ID | Change | File |
|---|---|---|
| SRP-01 | New module with a function that returns the card unchanged: `split(info, user, sq)`. `_data_card` calls it before B6 (`turn.py:603`). It can return a `b7_gates.Refused`; then the card runs the B7 policy check on the given plan first (as the B6 error path at `turn.py:606-614`), and shows the refusal only when that check passes | `flow/dates.py` (new), `flow/turn.py` |
| SRP-02 | `explain_members` accepts an id `term:<term>`. B7 does not check it against members and writes no audit row for it. `routes.explain` answers it (SRP-33). Term ids are never added to `policy.allowed_members` | `flow/b7_validate.py` (`_check_policy`, `restricted`) |
| SRP-03 | `followup.base_of` (`followup.py:30`) saves `time.time_dim = None` when it equals the declared date of the measure of the plan, **only when `capabilities.DECLARATIONS["measure.date"]` is None**. So a follow-up that changes the measure takes the date of the new measure, and until then nothing changes | `flow/followup.py` |
| LEV-01 | `followup.sub_question` gets an optional argument `ctx=None` and `turn.py:1046` passes it. It may return `followup.Message(text)`. The turn then makes one card: route `acknowledge`, status `ok`, narrative = the text, no query | `flow/followup.py`, `flow/turn.py` |
| LEV-02 | `FollowUpEdit.op` gets `level_down`, with no other field (`contracts/plan.py:140`). Until LEV-20 it raises `EditRefused` | `contracts/plan.py`, `flow/followup.py` |
| LEV-40 | `load_company` (`tests/fixtures/companies/__init__.py`) gets an option to load `model_items.yaml` and the records of `beside_items.yaml`. Default: `model.yaml`, as today | `tests/fixtures/companies/__init__.py` |
| LEV-41 | Today `bank_locations` of T1 is in no area and has no date. Add the column `snapshot_date date` (all rows 2025-03-31) with a time dimension, and the area `arrears`: table `bank_locations`, measure `overdue_amount_total`, dimensions region, state, city, default date `snapshot_date`. Old tables and results do not change | `tests/fixtures/companies/bank/` |

## 1. Step 5: areas, use-for lines, glossary, meaning of a row, date of a number

### 1.1 Business area (item 1)

| ID | Requirement |
|---|---|
| SRP-10 | `naming.display_name` (`naming.py:45`) gives `ViewExt.label` for a `view:<name>` id. Without a label: as today. The two places that use `readable(view)` for a shown text (`naming._column`, lines 224 and 239) use the same function |
| SRP-11 | The card of a view (`index/cards.py`, `card_rows`) gets the label of the area, and as extra names the `label` and synonyms of its tables. `description` and `when_to_use` never go into `card_text` or into a name vector |
| SRP-12 | When a question holds the label or an extra name of an area as whole words, that area is one of the chosen areas of step 4 (added to the result of `best_areas`), and its allowed members come in. Only areas of `policy.allowed_views`; only members that the user may see |
| SRP-13 | The planner gets `label` and `description` of an area only through `area_directory`. A description never ranks areas |

### 1.2 "Use for / not for" (item 2) and meaning of one row (item 4)

| ID | Requirement |
|---|---|
| SRP-20 | `when_to_use` reaches the planner through `area_directory`, and in the definition of each measure of that table (`b4_tools._definition`, key `when_to_use`). It never enters search |
| SRP-21 | `row_meaning` is in the definition of each measure of that table (key `row_meaning`) |
| SRP-22 | A new key is added only when the value is set. A model without these fields gives a planner prompt that is byte for byte the same as after step 4 |
| SRP-23 | "What does X mean?" for a measure also shows its business rules in words (item 6): "Business rules: <text>; <text>." The key `rules` is in `_definition` only when set |

"How made" for a count is built in step 6 (HON-40), because Dev 4 owns `b14_answer.py`.

### 1.3 Glossary (item 3)

**One shared place.** `index/policy.py`, class `ModelInfo`, gets:
- `glossary` (the list of the model),
- `glossary_names(member_id) -> list[str]`: the term and other words of every term that links this member,
- `visible_terms(user) -> list[GlossaryTerm]`: a term without links, or with at least one linked member in `member_views(user)`.

| ID | Requirement |
|---|---|
| SRP-30 | The words of `glossary_names` are extra names of the member in: the card and name vectors (`cards.card_rows`; exact search reads them from the card), the "which one do you mean?" rule (`b4_ambiguity.detect` and `choose`) and the name check of the writer (`name_guard.protected_names`, line 144). The words the writer gets as `user_calls_it` are HON-41 |
| SRP-31 | `b4_ambiguity.phrases` (line 37) keeps the member's own names only. `detect` uses a new function that adds the glossary words. The rule gate (`b7_gates._rule`) keeps calling `phrases`. So a glossary word equal to a rule word never switches off the rule refusal |
| SRP-32 | The planner context gets the key `glossary` (term, meaning, other words) from `visible_terms`, only when the list is not empty. Term texts are quoted data (GEN-2). One new prompt line, only when the list is not empty: "A question about the meaning of a glossary term: route explain, explain_members = term:<term>." |
| SRP-33 | `routes.explain` answers `term:<term>` for a visible term. Text: "<Term>: <meaning>". With other words: "<Term> (also: <word>, <word>): <meaning>". The match ignores case and accepts an other word |
| SRP-34 | A term that is hidden or does not exist gives the same card as an unknown member today: "No matching definition was found." (`routes.NO_DEFINITION_TEXT`). No audit row. One bad entry in `explain_members` refuses the whole card, as today |
| SRP-35 | A visible term word in the question counts as a search hit: B3 does not refuse the question as a weak search (`b3_retrieve.retrieve`, `weak`) |
| SRP-36 | Two linked numbers use the present rule: approved default, or "Which measure do you mean?". With one linked number that the user may see, there is no question |
| SRP-37 | Glossary words reach the search when the cards are built. A version whose cards were built before this step answers as before until its cards are built again |

### 1.4 Date of a number (item 17)

**Date of a measure** = `MeasureExt.date`, else the default date of the area (`default_time_dim`).

| ID | Requirement |
|---|---|
| SRP-40 | `b6_resolve` sets `time.time_dim` to the date of the measures of the plan when they declare one: for the period of the question, a default period of the area, "all time" with a time grain, and both periods of a comparison. `dates_of_filters` (line 273) reads that date as the main date. "Used measures" are those of `b7_gates._used_measures` (also rank, having, share, order) |
| SRP-41 | A date matters only as in GAT-1 (`b7_gates._dates_used`): a period, a time grain, a comparison or a date filter. All time without grain and comparison runs as today: no split, no refusal, also with a rank. A `time_dim` that the planner set to the area default, or left empty, counts as "not asked": the declared date wins |
| SRP-42 | A `time_dim` counts as asked by the user only when it is not the area default and not the declared date of **any** used measure of the plan. Then it is used for all of them, and "how made" says: "<Measure> is normally dated by <declared date>. As asked, <asked date> was used." When it is the declared date of one used measure, it is not "asked": each measure keeps its own date and SRP-44 splits |
| SRP-43 | Every card with a declared date and a period says in "how made": "<Measure> is dated by <date>." `b6_resolve` stores the finished sentences, with business names, in a new field `ResolvedIR.date_notes`. `flow/notes.default_notes_of` adds them as labels; the sentence forms are in `flow/disclosures.TEXTS` |
| SRP-44 | **Two dates in one plan.** `dates.split` makes one plan for each date, in the order of the first measure of each date. Filters, dimensions, grain, period and comparison are copied. `purposes` are made again with `plan_build.purposes_for`, `plan_names` is emptied. There is no combine and no total across the plans. Each plan runs and is checked by B7 |
| SRP-45 | The split is refused when the plan has a rank, a share, a having or an order with a limit, when the card has a `combine_request` or a `combine` and one of its plans needs the split, or when the card would exceed `max_planned_queries_per_card`. Text: "<Measure A> and <Measure B> use different dates and cannot be calculated together in this way. Please ask for them separately." Code `declared_date_not_supported` |
| SRP-46 | In `dates.split`, also for one plan with one measure: route `why` with a used measure whose declared date is not the area default is refused with `declared_date_not_supported` and the present sentence. No RCA code changes |
| SRP-47 | GEN-6, in `dates.split`, before B6 and also for one plan: when the user may not see the declared date of a used measure (or a measure named in the refusal), and a date matters, the refusal is the general one (`deferred_feature`), without a name. So B6 never puts a hidden date into a plan, which would give `policy_denied` and an audit row |
| SRP-48 | A filter on another date column is a plain condition only when the plan also has its own period in `time`; the period then uses the declared date. Without a period in `time`, a used measure with a declared date and a filter on another date column is refused with `declared_date_not_supported`, as today. New prompt line, only when a measure of the model declares a date: "Put the period in time, not in filters. Set time_dim only when the question names that date." |
| SRP-49 | `capabilities.DECLARATIONS["measure.date"]` becomes `None` in the same commit as SRP-40 to SRP-48. No other entry changes |
| SRP-50 | INV-4: one item of the made-up Phase A export is followed to an answer |
| SRP-51 | Plan 4b, item 17: a measure found by the search brings its declared date into the context (`b3_retrieve`), only if the user may see it. Kept only when no set of the 790 questions gets worse; report both results |
| SRP-52 | A combine of two plans that each have one date ("orders versus deliveries" as two named plans) runs: `b6_resolve` dates each side. The shared keys do not depend on the date column (`b7_validate._aligned_keys`) |

**Limit.** A split card has no follow-up base (`turn.py`, `len(irs) == 1`). A follow-up on it gets the present text "I cannot tell which earlier answer to change, or how. Please ask the full question."

### 1.5 Rights and old models

- Members, areas, terms and dates come only from `policy.member_views` and `allowed_views`. The filter is before the limit (step 4).
- A term with links to hidden members only is not in search, not in the planner context and not explained.
- A term without links is seen by every user of the client (plan).
- A table label or `when_to_use` is shown only inside an allowed area. `when_to_use` of a table of which the user sees no member is left out.
- A model without `label`, `description`, `when_to_use`, `row_meaning`, `glossary` and `date` gives the same cards, prompts and answers as after step 4.

### 1.6 Tests

New file `tests/test_items_search.py`. Fake planner and fake embedding. Companies: `model_items.yaml` of T1, with the named additions made in a copy inside the test.

| ID | Company and input | Expected result, written by hand |
|---|---|---|
| SRP-10, 12 | shop copy, area `shopping` label "Online orders". "How is Online orders doing?" | The members of `shopping` are in the context. Lists show "Online orders" |
| SRP-11, 20 | multi_country. Search "tax reporting" | The trade table does not come in through its `when_to_use`. The planner context holds "Use for trading analysis, not for tax reporting" |
| SRP-21 | multi_country. Definition of "Trade entries" | `row_meaning` = "One row = one trade" |
| SRP-22 | all five old `model.yaml` | The prompt is the same as before this step |
| SRP-23 | shop copy, `order_value_total.rules = ["Test orders are left out."]`. "What does Order value mean?" | The text ends with "Business rules: Test orders are left out." |
| SRP-30, 36 | multi_country. "What is Turnover in April 2025?" | Clarify card "Which measure do you mean?" with "Traded value" and "Lots traded" |
| SRP-31 | shop copy: glossary term "active customers" linked to `order_count`. "How many active customers in March 2025?" | Refused `calculated_rule_not_supported` |
| SRP-33 | multi_country. "What does FX mean?" | "FX: Foreign Exchange" |
| SRP-34 | multi_country copy: a role that blocks `trade_entries.lot_count`, term "Volume" linked to `lots_traded` only. Ask "Volume" and ask a term that does not exist | Both: "No matching definition was found." "Volume" is not in the planner context |
| SRP-35 | multi_country, unlinked "FX" only in the question | B3 does not refuse |
| SRP-36 | same role. "Turnover in April 2025", checked on the planned card only (no run: the amounts have several currencies) | No question; "Traded value" only |
| SRP-40, 44 | shop. One plan: `order_count` and `delivery_count`, March 2025 | Two runs: 8 and 7 (`orders_vs_deliveries_march`) |
| SRP-40 | same, April 2025 | Orders 3, deliveries 4 |
| SRP-41 | `delivery_count`, April 2025, planner sets `time_dim = order_date` | 4, "Deliveries is dated by Delivery date." (REL-5) |
| SRP-42 | `order_count`, April 2025, `time_dim = delivery_date` | 4, with the "As asked" sentence |
| SRP-44 | both measures by region, April 2025 | Orders: North 3. Deliveries: North 4 |
| SRP-45 | both measures, April 2025, rank top 1 by region | The text of SRP-45 |
| SRP-03 | "How many orders in April 2025?" then edit `set_measure delivery_count` | 3, then 4 |
| SRP-01, 02 | the base commit: all old tests; `explain_members = [term:x]` | old tests pass; no audit row for the term id |
| SRP-13 | area description copied from another area's words | the ranking of areas does not change |
| SRP-32 | a model with and without a glossary | key and prompt line only with visible terms |
| SRP-42 | shop. `order_count` + `delivery_count`, April 2025, planner sets `time_dim = delivery_date` | split: orders 3, deliveries 4 |
| SRP-41 | both measures, all time, no grain, rank top 1 by region | one plan, runs as today |
| SRP-43 | `delivery_count`, April 2025 | "Deliveries is dated by Delivery date." in "how made" |
| SRP-48 | `delivery_count`, no `time`, filter on `order_date` in April | refused `declared_date_not_supported`, no statement |
| SRP-48 | `delivery_count`, `time` = April 2025, filter on `order_date` in March | runs; 1: the period uses the delivery date |
| SRP-46 | `why` on `delivery_count` | refused `declared_date_not_supported` |
| SRP-47 | a role that blocks `delivery_date`; `delivery_count`, April 2025 | general refusal, no name, no audit row. If the block also hides the measure, the policy refusal of today comes first |
| SRP-51 | search for "deliveries" | `delivery_date` is in the context; not for a role that blocks it |
| SRP-52 | two named plans, one for each measure, March 2025, total and by month | 8 and 7; by month March 8 and 7 |
| SRP-49 | `tests/test_items_gates.py`: the tests that expect `declared_date_not_supported` | They are changed to the behaviour above. The test of each entry that still has a code stays |
| SRP-50 | INV-4: from `tests/fixtures/phase_a/export.yaml` take "When to use: orders and their value." and "one row per order" of `orders_x`, and put them by hand into a made-up model document as `when_to_use` and `row_meaning` | Both are in the planner definition of a measure of that table, and `row_meaning` is in the answer of a count after HON-40 |
| SRP-37 | a version with cards built without glossary words | Answers; no error |

Also run the 790 questions of step 4 again on the product code. No set may be worse than after step 4. Report tokens per question before and after.

## 2. Step 6: data problems, rules in words, late data

### 2.1 Storage of data problems

The record is `contracts/beside.DataProblem` (PLC-16). It is not part of a model version.

| ID | Requirement |
|---|---|
| HON-01 | New table `phase_b.data_problems` (tenant, the fields of the record), with forced row level security by tenant, as in `001_schema.sql`. The lead gives the migration number |
| HON-02 | New command in `phase_b/cli.py`: load the data problems of a client from a YAML file with the key `DataProblem` (the form of `subscription/beside_items.yaml`; other keys are ignored). The whole list of the client is replaced in one transaction |
| HON-03 | Before writing, the command checks all records against the served model version with `s1/beside.check`. One wrong record: nothing is written, the old list stays. The message names fields, never a value |
| HON-04 | `b1_load.load` reads the list into `LoadedContext.data_problems` (default empty). The text is never part of the manifest, the planner prompt, the writer prompt, a log or a trace |
| HON-05 | A record whose target is not in the served version is ignored, and counted in the trace (a number only) |

### 2.2 When a problem is shown

New module `flow/problems.py`. It is called for each data card from `turn._run_plans`, where the final plans and their resolved dates exist.

| ID | Requirement |
|---|---|
| HON-10 | **Shown states:** `repaired: false` and state `open`, `accepted` or `handled`. A record with `repaired: true` or state `ignored` is not shown |
| HON-11 | **Members used:** measures, dimensions, filter members (also of a comparison), rank, share, having, the date column of the period, and every column that these read (`s1/lineage.Lineage`, `inputs`, followed to the end) |
| HON-12 | **Tables used:** the tables of the members used, and each table on the chain of links between the table of the measure and these tables. Not every table of the area |
| HON-13 | A target that is a member matches when it is in the members used. A target that is a table matches when it is in the tables used |
| HON-14 | **Period:** the affected range [`affected_start`, `affected_end`) has a common day with a period of the card: the resolved period of a plan, or the baseline of its comparison. A missing bound is open. A card over all time, or limited by a date filter only, matches every range |
| HON-15 | A problem appears once on a card. Order: critical, warning, info; then by start |
| HON-16 | Routes: data cards with status `ok`, `partial` or `empty`. Not for `why`, lists of values, explain or catalog |

### 2.3 What the user sees

| ID | Requirement |
|---|---|
| HON-20 | `AnswerCard` gets `data_problems: list[CardProblem] = []` with `severity`, `text` (`contracts/response.py`). The list is separate from `narrative_notice` |
| HON-21 | Text: "Known problem (<severity>): <text> Affected: <first day> to <last day>." With one bound: "Affected: from <first day>." or "Affected: until <last day>." Without bounds there is no "Affected" sentence. The last day is `affected_end` minus one day. Dates use the client format. A full stop is added after the problem text when it has none |
| HON-22 | **Hidden target or limited rows:** the card shows "Part of the data behind this answer has a known problem." with the severity, without text and dates. This applies when (a) the user may not see the target, or (b) the user's access to the table of the target is limited to some rows (grants or deny rules). One such line at most, with the highest severity |
| HON-23 | "May see" for a member of an area: `policy.member_views`. For a plain column (in no area): the rule of `b7_validate._ok_in_view` for a plain field (table in the area, access not denied, column not blocked). For a table: access on it is not denied in the area of the plan |
| HON-24 | A problem that does not match table and period never appears, also not as the neutral line |
| HON-25 | `ui_b/app.py` shows the list directly under the answer text. A saved turn shows the stored list |
| HON-26 | Step 9 must not say "worse" or "below target" on a card with a critical problem unless the warning is shown with it. This step only provides `severity` on the card |

### 2.4 Business rules in words (item 6) and meaning of a row in "how made"

| ID | Requirement |
|---|---|
| HON-30 | "How made" of a card shows, for each used measure with `rules`: "Business rule for <measure>: <text>" (one line per rule), as notes like `flow/disclosures.py`, built in `b14_answer._how_made` |
| HON-31 | The writer gets the rules of the shown measures in the key `rules` of the name entry (`b12_narrate._name_entries`, line 196), only when set. They are data. The number check does not change: a number of a rule text is not a fact |
| HON-32 | The explain answer with rules is SRP-23 (Dev 1) |
| HON-40 | For a used measure whose formula is a count of rows or of filled cells (`COUNT(*)`, `COUNT(1)`, `COUNT(column)`, `COUNT(DISTINCT column)`) on a table with `row_meaning`: "how made" shows "Meaning of one row for <measure>: <row_meaning>" |
| HON-41 | `b12_narrate._name_entries`: `user_calls_it` also holds the glossary words of the member that the user typed (`ModelInfo.glossary_names`; after step 5 is merged) |

Rules and row meanings are shown only for measures on the card, so only for members that the user may see.

### 2.5 Late data: "data as of" (item 21)

| ID | Requirement |
|---|---|
| HON-50 | New module `flow/freshness.py`: for each table used (HON-12) with `freshness_source: column_max`, the newest value of `freshness_column` that is not after today. One statement per table and turn, through the gateway, read-only, counted in the turn. It reads the whole table and returns one date. No statement and no date for a table that the user is denied, or when the user's role blocks the column. It runs after the data queries of the card and only while the statement cap has room, so it never takes the place of a data query |
| HON-51 | `TurnDeps` gets `freshness_for`, built per turn like `live_for`; default none. `flow/real_steps.py` wires it. `GatewayContext.data_freshness` stays unset, so this step does not switch on the result cache |
| HON-52 | The runs of the card get `data_as_of` before shape. A plain date means midnight of that day in the time zone of the area, so the shown day never moves |
| HON-53 | A card over several tables takes the oldest date. A table with source `none` or `metadata` gives no date |
| HON-54 | The existing places then work: subtitle "data as of <date>" (`b10_shape._subtitle`), buckets after that date are "no data yet", `HowMade.data_as_of` and `stale` (`b14_answer.py:143-146`) |
| HON-55 | `stale` uses `DatasetExt.stale_after_hours` when set, else the client setting |
| HON-56 | A stale card also gets an entry in `data_problems`: severity `warning`, "Data may be late. The newest data is from <date>." |
| HON-57 | A failed or refused freshness statement (also the statement cap) gives no date. The card still answers |
| HON-60 | A model without the items of this step and a client without records: same answer and same number of statements as before |

### 2.6 Old models and the capability table

- No record and no `rules`, `row_meaning` or `freshness_source`: the answer is the same as before, and no extra statement runs.
- **One intended change:** a published model that already declares `freshness_source: column_max` now shows "data as of", "no data yet" and the late warning. See open question 3.
- `capabilities.DECLARATIONS` has no entry for items 5, 6 and 21, and gets none. These items never change a calculation and never refuse a question.

### 2.7 Tests

New file `tests/test_items_honest.py`. Company: subscription with `model_items.yaml` and `beside_items.yaml`. "Fees" = measure `fee_total`, which reads the plain column `monthly_fee`.

| ID | Input | Expected result, written by hand |
|---|---|---|
| HON-01 | read the table without a client set, and as another client | no rows |
| HON-02, 03 | load the three T1 records; then a file with one wrong target | 3 rows; then refused and still the same 3 rows |
| HON-10 | fees, January 2024 | 59.25, no problem (repaired) |
| HON-11, 14 | fees, March 2024 | 18.00, "Known problem (critical): March fees may be misstated. Affected: 1 Mar 2024 to 31 Mar 2024." (dates in the client format) |
| HON-14 | fees, June 2024; fees, 10 to 20 June 2024 | the info problem, both times; 41.25 for the second |
| HON-24 | fees, July 2024 | 9.50, empty list |
| HON-24 | number of members, March 2024 | empty list (the column is not used) |
| HON-14 | fees, July 2024 compared with June 2024 | the June problem |
| HON-14 | fees, all time | March and June, not January; critical first |
| HON-10 | one record set to `ignored`, one `handled` with `repaired: false` | first not shown, second shown |
| HON-05 | a record whose target is not in the served model | ignored; the trace holds the number 1 |
| HON-13 | a member target and a table target on the same card | each matched by its own rule |
| HON-15, 16 | the same record matched by two plans of one card; a `why` card | shown once; none on `why` |
| HON-20, 21, 25 | the card of HON-14 and a saved turn | the list is separate from the notice; `ui_b` shows it; the saved turn keeps it |
| HON-26 | a critical problem | `severity` is `critical` on the card |
| HON-32 | covered by SRP-23 | |
| HON-41 | the user types a glossary word of a shown measure | the word is in `user_calls_it` |
| HON-51, 52 | area time zone west of UTC; no `freshness_for` | the shown day is the stored day; without it no date and no error |
| HON-55 | table limit larger than the client limit | not stale |
| HON-50 | a future row in the column; a role that blocks the column | today at most; no statement |
| HON-12 | record with a table target on `members`; fees by plan, then fees by home state | first not shown, second shown |
| HON-22, 23 | a role that sees only some rows of `agreements`; a role that blocks the target | the neutral line, no text, no date |
| HON-04 | marker text in a record | the marker is not in any AI prompt, trace or log |
| HON-30, 31 | rule "Test orders are left out." on a shop copy | the line in "how made", the key in the writer prompt |
| HON-40 | multi_country, number of trades | "Meaning of one row for Trade entries: One row = one trade" |
| HON-50, 54 | bank, deposit balance | "data as of 2025-03-20" |
| HON-53, 56 | bank, clock 2025-03-21, then 2025-03-25 | first not stale; then "Data may be late. The newest data is from <20 March 2025>." |
| HON-50 | subscription, fees | data as of 2024-11-02 |
| HON-57 | freshness source that raises | the card is `ok`, no date |
| HON-60 | a model without these items and no records | same answer and same number of statements as before |

## 3. Step 7: levels, "one level down"

### 3.1 Words

- **List:** one entry of `levels` in the model: `name` and `members` (dimension ids), top first. Example of the bank company: region, state, city.
- **Visible list:** the members of the list that the user may see in the area of the earlier plan (`policy.member_views`). Remove the others **before** any other rule. A list with fewer than 2 visible members is ignored.
- **Current level of a list:** its lowest visible member that is in the `dimensions` of the earlier plan, or in a filter with `eq` or `in`.
- **Next level:** the member after the current level in the visible list.
- **Fixed level:** a member with a filter `eq`, or `in` with one value.

### 3.2 The planner

| ID | Requirement | Who |
|---|---|---|
| LEV-10 | The planner context gets the key `levels` (`name`, `members`, visible members only), only when the list is not empty. No values | Dev 1 (`b4_plan.py`) |
| LEV-11 | New prompt lines, only when `levels` is not empty: "Follow-up: 'one level down' or 'go deeper' is the edit level_down. 'Go deeper in <value>' is two edits: replace_filter on the level of that value, then level_down." A model without levels has the same system prompt as before | Dev 1 (`b4_plan.py`) |

A planner tool that finds which level holds a value already exists: `get_dimension_values`.

### 3.3 What code does with `level_down`

All of this is in `flow/followup.py`. `apply_edits` gets an optional argument with the model and the user (from LEV-01). The edits run in their order, so the filter of "in <value>" is there before `level_down`.

| ID | Requirement |
|---|---|
| LEV-20 | Step 1: make all visible lists. Step 2: keep the lists that have a current level |
| LEV-21 | No list has a current level: the edit cannot be applied. The user gets the present text `Q_FULL`: "I cannot tell which earlier answer to change, or how. Please ask the full question." |
| LEV-22 | Lists with a current level, but none has a next level: `apply_edits` raises `followup.NoLowerLevel`. `sub_question` catches it and returns `Message("There is no lower level.")`. The text is the same when the list ends and when the next level is hidden. With several earlier cards: a card without a lower level is left out, as a refused edit is today; the message appears only when no card is left |
| LEV-23 | New grouping = the dimensions of the earlier plan that are not in the list, then: each visible member of the list from the top to the current level that is in the earlier `dimensions` or is the current level, and is not fixed; then the next level |
| LEV-24 | Filters stay. Period, time grain and measures stay. An order on a dimension that leaves the grouping is removed |
| LEV-25 | A plan with a rank, a share, a having, or an order with a limit is refused (`EditRefused("rank_or_share")`), as `set_grouping` does (`followup._apply_one`) |
| LEV-26 | Lists with different next levels: `apply_edits` raises `followup.WhichLevel(plans)`, one (label, plan) per next level, label = its business name (`naming.display_name`). `sub_question` catches it and returns a `clarify` card "Which level do you want to see?" with one option per plan (patch = the whole plan). Lists with the same next level count once. With several earlier cards, the label is "<card label>: <level name>" |
| LEV-27 | Several cards in the earlier turn, or a comparison: as today (`followup.sub_question`: question which card; a comparison has no base) |
| LEV-28 | The new card is a normal data card: B6, B7, gateway, rights as for any question. Its base allows the next "one level down" |
| LEV-29 | Totals come from the total query of the engine. Code never adds the rows of a level to make a total, also not for distinct counts |
| LEV-30 | A value in two upper values ("Springfield" in two states) stays two rows, because the upper level stays in the grouping. When the upper level is fixed to one value, it leaves the grouping and the card shows the filter |

**Order of work for Dev 2** (one function each, each with its tests): `visible_lists(info, user, view)` -> `current_index(list, plan)` -> `next_dimensions(list, index, plan)` -> the branch in `_apply_one` -> the question of LEV-26.

| LEV-31 | A follow-up "go deeper in <value>" works from the question to the answer |
| LEV-32 | Plan 4b, item 7: a level found by the search brings the other visible levels of its list into the context (`b3_retrieve`, Dev 1). Kept only when no set of the 790 questions gets worse; report both results |

### 3.4 Rights, old models, capability table

- A hidden level is never named, never grouped and never offered. The answer "There is no lower level." does not show that it exists.
- Row rights apply to the values as for any grouping.
- Levels on personal data are refused at load (CHK-5).
- A model without `levels`: "one level down" is not in the prompt. An edit `level_down` without a list gives `Q_FULL`. All other follow-ups are unchanged.
- When the next level has value meanings, the present gate refuses the card until step 8.
- `capabilities.DECLARATIONS` has no entry for levels, and gets none.

### 3.5 Test data

The company loader and the bank area are made in the base commit (LEV-40, LEV-41), because all three steps need them.

### 3.6 Tests

New file `tests/test_items_levels.py`. The expected rows come from hand-written SQL in `expected_items.sql`, never from the engine. Rows of the bank: LOC-1 Seeland, S1, Springfield 1000; LOC-2 Seeland, S2, Springfield 2000; LOC-3 Seeland, S1, Rivertown 500; LOC-4 Bergland, S3, Hilltop 300. Total 3800.

| ID | Earlier plan and edits | Expected result, written by hand |
|---|---|---|
| LEV-23, 29 | by region; `level_down` | grouped by region, state: (Bergland, S3, 300), (Seeland, S1, 1500), (Seeland, S2, 2000). Total 3800 |
| LEV-23 | by region; `replace_filter region eq Seeland`, `level_down` | grouped by state: (S1, 1500), (S2, 2000) |
| LEV-23 | by state; `level_down` | (S1, Rivertown, 500), (S1, Springfield, 1000), (S2, Springfield, 2000), (S3, Hilltop, 300) |
| LEV-28, 30 | by region; `level_down`; `level_down` | grouped by region, state, city, 4 rows; Springfield twice |
| LEV-23 | no grouping, filter region `in` (Seeland, Bergland); `level_down` | grouped by region, state |
| LEV-22 | by city; `level_down` | "There is no lower level.", no statement |
| LEV-22 | by state, role that blocks `bank_locations.city`; `level_down` | the same text as above; "City" is nowhere in the response |
| LEV-20 | by region, role that blocks `bank_locations.state`; `level_down` | grouped by region, city: (Bergland, Hilltop, 300), (Seeland, Rivertown, 500), (Seeland, Springfield, 3000). "State" is nowhere |
| LEV-21 | total only, no filter; `level_down` | `Q_FULL` |
| LEV-24 | by region, period and order by region; `level_down` | period stays; no order on a removed dimension |
| LEV-25 | top 1 region; `level_down` | `Q_FULL` |
| LEV-26 | test copy with a second list (region, city); by region; `level_down` | "Which level do you want to see?" with "State" and "City" |
| LEV-29 | shop copy: list (region, customer_ref) and a measure `customer_count` = COUNT(DISTINCT customer_ref); by region, March 2025; `level_down` | before: North 4, South 2, total 5. After: (North, A1), (North, B2), (North, D4), (North, E5), (South, A1), (South, C3), each 1. Total 5 |
| LEV-01, 02 | `FollowUpEdit(op="level_down", member="x")`; a `Message` returned by a test stub | invalid; one `acknowledge` card with the text, no statement |
| LEV-27 | two earlier cards by region, `level_down` | the question which card, as today |
| LEV-32 | search for "city" | region and state are in the context; a blocked level is not |
| LEV-40, 41 | `load_company` with and without the option | both models load and publish |
| LEV-10, 11 | the old bank `model.yaml`; then the items model | no `levels` key and the same system prompt; then both are there, without blocked members |
| LEV-31 | end to end with a fake planner: "overdue amount by region", then "go deeper in Seeland" | the rows of the second line above |

## 4. Files per developer

| Developer | Files | Tests |
|---|---|---|
| Lead (base commit, section 0) | `flow/dates.py` (stub), `flow/turn.py`, `flow/b7_validate.py`, `flow/followup.py`, `contracts/plan.py`, `tests/fixtures/companies/` | existing files |
| Dev 1 (step 5, LEV-10, LEV-11, LEV-32) | `index/cards.py`, `index/policy.py`, `flow/b3_retrieve.py`, `flow/b4_plan.py`, `flow/b4_tools.py`, `flow/b4_ambiguity.py`, `flow/b6_resolve.py`, `flow/name_guard.py`, `flow/naming.py`, `flow/routes.py` (explain only), `flow/dates.py`, `flow/disclosures.py`, `flow/notes.py`, `engine/capabilities.py` (entry `measure.date`) | `tests/test_items_search.py`, `tests/test_items_gates.py` |
| Dev 4 (step 6) | `contracts/response.py`, `flow/b1_load.py`, `flow/b12_narrate.py`, `flow/b14_answer.py`, `flow/turn.py`, `flow/real_steps.py`, `flow/problems.py`, `flow/freshness.py`, `cli.py`, `db/migrations/<number>_data_problems.sql`, `ui_b/` | `tests/test_items_honest.py` |
| Dev 2 (step 7) | `flow/followup.py`, `FollowUpEdit` in `contracts/plan.py`, `tests/fixtures/companies/` | `tests/test_items_levels.py` |

- `flow/routes.py`: the team split also gives the value lists to Dev 3. Dev 1 changes only `explain` and `explain_definitions`.
- `flow/disclosures.py`: Dev 4 builds its lines of HON-30, 40 inside `b14_answer.py` and does not edit this file.
- `index/policy.py`: only Dev 1 edits it. Dev 2 and Dev 4 use its existing functions.

## 5. Dependencies

| Needs | For |
|---|---|
| Block A, step 4, task T1, section 0 | all three steps |
| LEV-40 (company loader, base commit) | the tests of all steps with the items models |
| Step 5 (SRP-30) | HON-41 only |
| Step 6 (HON-40) | the last part of SRP-50 |
| LEV-02 | LEV-11 |
| Step 3 (personal data), same round | Dev 1 and Dev 4 rebase on it: protected values never enter names, terms or problem texts from the warehouse |

## 6. Finished when

- Every SRP, HON and LEV ID has a passing test, and each test of new behaviour failed first.
- The full suite passes. Old tests change only where they pin the date refusal (SRP-49) or a list of codes or settings.
- The 46 hidden-company questions give the same results as before (run by the lead; builders do not open that folder).
- No live AI run and no client warehouse.

## Open questions, decided by the lead as recommended

| # | Question | Recommended answer |
|---|---|---|
| 1 | **Owner decision.** A user asks for "deliveries by order date". The order date is the area default, so SRP-41 cannot tell it from "not asked": the delivery date is used, and the card only says which date was used. Is this accepted? | Accept for now, because the other choice can give a wrong date without the user asking. A later change can add a field in which the planner says that the user named the date. Any other asked date is used and disclosed (SRP-42) |
| 2 | Is a problem with state `ignored` shown? The plan names only "repaired" | No: a person decided that it does not matter |
| 3 | Models that already declare `column_max` start to show "data as of" and "no data yet". Is this wanted? GEN-1 says "exactly as before" | Yes. The model declared it, and GEN-3 says a declaration is used |
| 4 | "Data as of": the whole table, or only the rows that the user may see? | The whole table. Late data is a property of the load, and only one date is shown |
| 5 | `freshness_source: metadata` is not built. What happens? | No date, as today. Add it when a client needs it |
| 6 | A user with limited rows gets only the neutral line for a problem (HON-22), because the text can name rows of others. Is this too strict? | Keep it. Change it only when the record gets a field that says the text is safe for all |
| 7 | How are data problems filled after go-live: the file command only? | Yes for now (HON-02). The join with onboarding replaces the source later |
| 8 | "One level down" on a new full question (not a follow-up), for example "sales one level below region" | No new rule: the planner sees `levels` and picks the dimension |
