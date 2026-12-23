# Plan: onboarding items in our question flow, the new search, and the new UI

Version 7, 23 Dec 2026. The reviewed version 6 of the developers, joined with the new search and the UI that the owner asked for. The build of the items is started.

**Implementation scope**

| # | Change | Where |
|---|---|---|
| 1 | All new RCA work, including its schemas and validators, is deferred. Items 14 and 15 have ordinary card uses only | Section 4 |
| 2 | Links between tables: the reason in version 4 was wrong. Both choices stay in the model, as in onboarding. The calculation is "keep"; a model with "drop" cannot be published yet | Item 22 |
| 3 | A target is compared only when its period and split match the question | Item 11 |
| 4 | Confirmed numbers are built directly after the places, with a publication gate for new versions and regression checks for engine changes | Item 9, section 5 |
| 5 | Personal data: same masked names stay separate rows, no filter on a real value, minimum group size | Item 18 |
| 6 | Value meanings: the loader reports numbers that count the stored codes | Item 8 |
| 7 | Rules that calculate: a small first set, the rest is refused | Item 19 |
| 8 | New step order, in blocks | Section 5 |
| 9 | The new search method is part of the plan, with a test of which items help it | Section 4b, step 4 |
| 10 | The new UI is the last part of the plan | Section 4c, steps 11 to 18 |
| 11 | A declared rule or date is used, or the question is refused with the reason. A warning at load is not enough | Section 5 |

**Goal.** Our semantic layer holds the **same items as onboarding (Phase A)**, with the same meaning and the same choices. Each useful item does its job in the question flow (Phase B).

**Compatibility goal.** Track each onboarding decision through publication, Phase B representation and answer behavior. The Phase A inventory reflects the plan authors’ audit at 1df820e. Validate coverage against an independent source before claiming parity.

**Why this plan is needed: a mistake in Phase B.**
- **The instruction from the start:** use the same items as onboarding, and fill in the values by hand until onboarding is ready. Our own spec says it too (`docs/specs/2026-12-17-phase-b-spec.md`, section on Phase A: "the same format that Phase A will publish").
- **What went wrong:** Claude, the lead and builder of Phase B, built the semantic layer with only a part of the items and did not report what was left out. The owner did not choose to leave anything out.
- **Result:** 21 items are missing or not used, and one setting for links between tables (item 22) is missing. The question flow was built and tested without them.
- **The first lists of missing items were also incomplete,** because they were not compared with every onboarding table. The owner had to ask several times.
- **What prevents it now:** section 2c lists every onboarding item, and and a test compares our list with every table and column of onboarding, read from its own database files.

**Where the values come from.** Until onboarding is ready, people fill in the values by hand. When A and B are joined, the same places are filled from the published version of onboarding. Then only the source changes, not the question flow.

**Limits**
- No onboarding code or table is copied into Phase B, and the onboarding repository is never changed. The difference in the Ossie version is left aside.
- Every item is optional. A model without it works as today. Published versions must still load.
- Texts of the model are data for the AI, never instructions.
- A user never sees an item about data that this user may not see.
- Nothing is specific to one client.
- Measured results come from queries. Label configured thresholds and targets with their approved source.

## 0. For the reviewers

### Onboarding code (Phase A), read-only
| | |
|---|---|
| Repository | `https://github.com/DrashtiPadhiyar/Analytical-Brain` (ask its owner for read access if you cannot open it) |
| Branch | **`main`** |
| Commit used for this plan | **`1df820e`** (22 Dec 2026). `dev-b` is at the same commit; everything in `dev-a` is already in `main` |

```
git clone --branch main https://github.com/DrashtiPadhiyar/Analytical-Brain.git
cd Analytical-Brain
git checkout 1df820e
git remote set-url --push origin DISABLED
```
The last line blocks a push by mistake. Only read: no change, no commit, no push. The code does not have to run.

**Where to look** (paths start at `backend/src/onboarding/`, if not given in full)

| Question | File |
|---|---|
| All tables and fields | `backend/migrations/versions/0001_baseline.sql`, `0010_industry_packages.sql`, `0011_rca_rulebook.sql` |
| Allowed choices of each field | `schemas/semantic.py`, `schemas/knowledge.py`, `schemas/rca.py`, `schemas/company.py` |
| What reaches the published version | `services/export/__init__.py`, function `generate_ossie_yaml` |
| Date of each number in the published build | `services/export/wren/__init__.py` |
| Glossary in the search index | `services/search_index/__init__.py` |
| Masking of personal data | `services/privacy/__init__.py` |
| Benchmarks | `services/rca/benchmarks.py` |
| Drivers, outside facts | `services/rca/`, `workflow/rca_store.py` |
| Detection of changes | `services/scan/monitor.py` |
| Confirmed and calculated numbers | `api/computed_checks.py`, `api/phase5_store.py` |
| "Keep or drop rows without a match" | `api/model_edit_store.py`, `api/model_store.py` (`join_type`) |
| Value meanings | `services/semantic/describe.py` |

### Our code (Phase B)
Repository `https://github.com/KartavyaCephei/analytical-brain-phase-b`, branch `v1.1-dev`. The code places in section 8 were read at commit `72bdfff`. **GitHub still has the older commit `d11e12c`**, so some places can look different there until the newer one is pushed.

### What we ask from you
1. Is an item missing, or is its meaning wrong? (section 2c)
2. Is a choice different from onboarding? (section 2c)
3. Does an item do its job at the right step? (sections 1 and 2)
4. Is the build order right? (section 5)
5. Are the changes in the table at the top right?
6. Your view on the open decisions. (section 7)

Please name the item number and, for a claim about the code, the file.

## 1. The flow, with the items

| Step of the flow | What happens today | What the items add |
|---|---|---|
| **A. Load the model** (before any question) | The loader checks names, joins, keys | Checks every new item. **Confirmed numbers** are calculated and compared; a wrong one stops the version |
| **B. Search** (B3) | Finds names by meaning, words, exact name | The **new search method** (section 4b). **Glossary** words count as names. **Value meanings** are found in the question |
| **C. The AI plans** (B4) | The AI fills the form with the names it got | It also gets: area description, "use for / not for", **what one row means**, **levels**, names of the **benchmarks** |
| **D. Code checks and completes** (B5 to B7) | Dates, filter values, access rights | "One **level** down" becomes the right name. "Cancelled" becomes the right filter |
| **E. Query** (B8, B9) | Cube makes SQL, the gateway runs it | Groups and filters with the **value meaning**. Adds the query of a **benchmark** |
| **F. Facts** (B10) | Code calculates totals, shares, changes | Code decides "**better / worse**" and "above **target**" |
| **G. Why loop** (B11) | The AI picks what to split | Not in this plan (section 4) |
| **H. Text and card** (B12 to B14) | The AI writes the text from facts; code checks it | Code adds applicable rules, data problems, and dated event notices to the normal card |

## 2. Each item

### 1. Business area of a table
- **Field:** `label`, `description` on our area (view).
- **Used in:** B, C, H. The exact name of an area in a question brings that area; the area list for the AI, also in the second try of the search; the friendly name in lists and questions back to the user.
- **Example:** "How is the shop business doing?" finds the area "Retail sales".
- **The description is not used to rank the areas.** A test showed that it does not help (section 4b).
- **Without it:** the technical name, as today.

### 2. "Use for / not for" of a table
- **Field:** `when_to_use` on the table: one line, "Use for X, not for Y (use Z)", the same as in onboarding.
- **Used in:** C. The AI sees it with the table. An area shows the lines of its own tables.
- **Rule:** the line never goes into search. If it did, "not for draft invoices" would make draft questions find this table.
- **Example:** the AI takes invoices for "sales" and not the draft orders.

### 3. Glossary
- **Field:** `glossary` on the model: term, meaning, other words, linked names.
- **Used in:** B, C, H. The term becomes an extra name of each linked number. This is done in one shared place, because search, the "which one do you mean?" rule, the name check and the writer all read these extra names.
- **Two linked numbers:** our present rule applies: approved default, or ask.
- **"What does CSO mean?"** gets the approved meaning. Our explain answer takes only member names today, so it needs a small addition.
- **Rights:** a term is shown only if the user may see at least one linked name. A term without a linked name is seen by everyone of the client; the loader reports it.

### 4. What one row means
- **Field:** `row_meaning` on the table ("one row = one order line").
- **Used in:** C and H. The AI sees it with the numbers of the table. "How made" shows it for a count.
- **Example:** "How many orders?" The AI sees that rows are order lines, so it takes the number that counts orders.

### 5. Data problems
- **Field:** `data_problems` on a table or a column: kind, severity (critical, warning, info), text, optional period, state (open, accepted, handled, ignored). "Serious" below means critical.
- **Used in:** F and H. Code compares the problem with what the query really used: the tables of the chosen names, and the period.
- **Checks both periods** of a comparison, and questions over all time. Apply this work to normal answer cards.
- **Shown** in a new list on the card, directly under the answer. "How made" is too hidden for "this total is too low", and the present notice field holds only one text that other steps replace. The UI changes too.
- **Effect on other items:** with a serious problem in the period, code does not say "worse" or "below target" without the warning.
- **Rights:** a problem of a hidden table gives a neutral text: "Part of the data behind this answer has a known problem."

### 6. Business rules in words
- **Field:** `rules` on the number: short texts.
- **Used in:** H. Under "how made" and in "what does X mean?". The writer gets them, so the text cannot say the opposite.
- **Limit:** code cannot prove that the text agrees with the formula. The person who approves the model confirms it.

### 7. Levels
- **Field:** `levels` on the model: name and ordered names (region, state, city).
- **Used in:** C, D. The use inside "why" is not in this plan.
- **Follow-up:** "go one level down" is a new change of our follow-up form. Code picks the next level. "Go deeper in North" also adds the filter Region = North.
- **Check at load:** each lower value has one upper value. If "Springfield" is in two states, the loader reports it and code always groups by both levels.
- **Last level:** the answer says that there is no lower level.

### 8. Value meanings ("C" = Cancelled)
- **Field:** `dirty_value_map` exists already: business word -> stored values. No code uses it.
- **Used in:** B, D, E, F, H.
- **One shared expression.** It is not enough to change only the model given to Cube. The value index and the value lists read the column directly. Then the index would hold "C" while the query filters on "Cancelled", and the answer would be empty. So one shared "business expression" serves the display, the filter, the value index and the value lists.
- **The stored value stays** for row rights, joins and keys.
- **Rules:** two spellings become one row; a value without a meaning stays as stored; blank stays blank; one stored value under two words is refused; the stored code still finds the word; not allowed on personal data.
- **Numbers that count the codes:** "C" and "CANC" become one row, but a "number of statuses" would still count two. The loader reports each number whose formula reads a column with value meanings, and a person decides whether the formula must change. Code never changes a formula by itself.
- **Also changed:** the fixed filters of an area and the approved example questions may use stored values: the loader accepts both and stores the business word. Two areas that share a split need the same meanings, else the loader refuses.

### 9. Confirmed numbers
- **Field:** a check list beside the model: number, period, filters, value, allowed difference.
- **Used in:** A. The numbers run through our own engine and gateway, read-only, with a check user who sees all rows.
- **Two gaps today:**
  1. The first version of a client goes live without any check. That is exactly the new-client case. The gate must cover it.
  2. The command that compares two versions has no real runner; only one that refuses to run. This step builds it.
- **Built early:** the later steps can change totals (dates, value meanings). The confirmed numbers find such a mistake.
- **Publication gate:** a version that is live before this step stays live. The check starts with the next version that is loaded, so no client stops.
- **Engine regression gate:** Rerun fixed synthetic confirmed cases on engine changes, including changes made without publishing a model. Record the exact data cutoff for real confirmations, including closed periods that may be corrected later.
- **Closed periods:** a confirmed number needs a period that is finished. An open period changes every day.
- **Result:** the report shows number, expected, found. One wrong number stops the version. A person can still accept it with a name and a reason, as today.

### 10. Up is good or bad
- **Field:** `desired_direction`: increase, decrease or neutral, as in onboarding. Our present yes/no field (`higher_is_better`) still loads.
- **Used in:** F, H. Code decides "better" or "worse" and the colour. The AI only repeats it.
- **Without it:** "rose" and "fell", with no judgement.

### 11. Benchmarks
- **Field:** `benchmarks` gets a typed form: name, kind, details, approved order. The present list of plain names still loads.
- **Used in:** C, E, F, H. The AI names the benchmark in its form (new field). Code builds the comparison.

| Kind | How | New work |
|---|---|---|
| Earlier period | The comparison that we have | Small |
| Limits (warn, bad) | No extra query | Small |
| Target | A second number, also from another area; must match (see below) | Middle |
| Same month of other years (average) | One query over several years | New |
| Peers (against the average of the others) | One query by group | New |

- **A target must match the question:** same unit and currency, same period, same split and same filters. A monthly target is not compared with 10 days of sales, and a target per region does not judge one product. Without a match, the answer gives the number and says that no matching target exists. Code never divides a target by days or by products.
- "Is this good?" without a named benchmark: the first approved one. The card says which one.
- No benchmark: the answer gives the number and says that no target is defined. It does not guess.
- Peers only over values the user may see. The card says so.

### 12 and 13. Drivers and RCA split rules
Inventory only. Defer all new contracts and consumers.

### 14 and 15. Ordinary context
For a direct question about typical monthly change, compare the measured monthly change with the approved monthly range and label the range as configured. For an ordinary card, show an approved dated event only when its period, scope and visibility match. Defer causal interpretation and investigation.

## 2b. Items 16 to 21, and links between tables
Found by reading the onboarding tables and code.

### 16. Who a number is about (customer, shop, product)
Inventory only. Defer its schema, loader checks and consumers.

### 17. The date of a number
- **Collected:** yes, one date per number. We have one date per area, plus other dates that the AI may choose.
- **Field:** `date` on the number.
- **Used in:** C, D. "Deliveries in November" uses the delivery date, "orders in November" the order date, also in one area.
- **Two numbers with different dates in one question:** code makes two queries, never one with a wrong date.

### 18. Personal data: masked, or only counted
- **Collected:** hide, mask, allow, count only. We have hide and allow. Our loader refuses a model with "mask", and "count only" does not exist.
- **Used in:** A, D, E. "Count only": the number of customers is allowed, a list or a filter on one customer is not. "Mask": the value is shown masked; the real value never leaves the database.
- **Two people with the same masked name stay two rows.** For per-person results, group inside the database by an approved person key, even when real names are identical. Return only the permitted masked display. Without a suitable key, refuse a per-person listing. Distinct-name results use a separate definition. The rows get a number, so that the user can tell them apart.
- **No filter, search or sort on the real value** of a masked or count-only column. Otherwise a user can test whether a person is in the data. The refusal is the same whether the person exists or not.
- **Minimum group size:** a count of 1 can point to one person. The setting exists in our model (`min_group_size`), but the loader refuses every value above 1 today. It is built here for counts of people: a smaller group is shown as "fewer than N". Count distinct people using the approved key. The proposed default of five applies only to newly configured protected counts, subject to owner approval. Existing models retain their configured behavior.
- **Known limit:** a user can sometimes find a small group by subtracting two totals. Minimum group size makes this harder, not impossible.
- Masking per role (`column_masks`) stays refused, as today.
- Security hotspot: the strongest review.

### 19. Business rules that calculate
- **Collected:** left out (exclusion), group ("active / inactive"), limit ("at least 20 in a month").
- Item 6 shows only the words. A rule on one row can already be a field or a filter of our model. A rule "per customer per month" needs a calculation on grouped results, which we refuse today (`two_stage_agg_v1_1`).
- **Used in:** C, E. "How many active customers?" is a very usual question.
- **The format is not final in onboarding.** Its own code says "to be tightened" at the condition of a rule (`schemas/knowledge.py`). So we start small.
- **First set:** "active / inactive" and "at least / at most N", per month, quarter or year, for one column (customer, shop, product).
- **Refused with a clear code until the format is agreed:** band, mapping, free calculation, and rules that use another rule.
- This is a new calculation in the engine, so it is a step of its own.

### 20. Outside numbers over time (price of a raw material, weather)
For "why". Onboarding has a table and a check for it, but no code was found that fills it. Defer its schema, loader checks and consumers.

### 21. What changes after go-live
- **Collected:** a table or column is gone or changed, data is late (7 days without new data), a sharp drop in rows. "New values" is a planned kind, but nothing detects it yet. The nightly check is off until a client is added to the settings.
- **New codes on our side:** each time a model is loaded, our loader reports stored values that have no meaning (item 8).
- **Gap in this plan:** data problems were part of the model version, which never changes. A closed problem would stay on the answers.
- **Change:** data problems (and events, when they are used) get their own list with affected dates, incident state, repair status, approved source and as-of time. Match the answer period against those records. Approval and rights stay.
- **Late data:** our answer has a "data as of" place, and the model has settings for it, but no code was found that fills it. So the "old data" warning cannot appear today. This is added here.

### Small additions to items 1 to 15
| Item | Addition |
|---|---|
| 1, 3 | Extra names of a table are searched too |
| 3 | Onboarding has a place for the links of a term, but no code was found that fills it. A person links the term |
| 8 | A code without a meaning that appears later is reported (with 21) |
| 11 | The unit for display of one number (thousand, crore) and its format; today only one setting for the whole client |

### 22. Links between tables: keep or drop rows without a match
- Not one of the 21 items: we use the links already. This setting is missing.
- **Collected:** a person chooses "keep" (left, the default) or "drop" (inner) for each link. It is saved, but not published.
- **Correction:** version 4 said that our total differs from the total that the client confirmed. That was wrong. No calculation in onboarding was found that uses "drop", and its driver code keeps rows without a match (`services/rca/dimensions.py`), the same as our engine.
- **Danger of "drop":** a link is used only when the question needs the second table. So "total sales" would keep the rows and "sales by shop" would drop them, and the two totals would not agree.
- **Owner, 23 December 2026:** follow the design of onboarding for now. Both choices stay in the model, and onboarding is not asked to change its screen. The owner raises the question with that team later.
- **Calculation now: keep**, as in the driver code of onboarding. Rows without a match stay and show as "(no value)". Example: sales total 140, of which 100 match a shop. "Total sales" is 140; "sales by shop" is 100 for the shops and 40 without a value.
- A draft may record inner. Its publication is refused with a named reason, and the live version keeps serving, because "drop" must not be ignored without a word. Onboarding does not publish this choice yet. Inner is not built in this assignment.
- **Field:** `join_type` on the link: left or inner.
- Double counting is already tested by our loader. The default way to total a column is not needed: each of our numbers has its own formula.

## 2c. Every onboarding item and its place in our layer
Compare this inventory with an independently maintained, versioned Phase A field manifest and a representative published export. Record used, deferred, excluded and unpublished fields. Trace at least one exported item through to an answer.

**"Published":** is it in the published version of onboarding today? This matters only when A and B are joined.

### Already in our layer
| Item | Onboarding | Ours | Published |
|---|---|---|---|
| Name, description | `datasets`, `fields`, `metrics` | name, description, label | Name and description: yes. Friendly name (`display_name`): no |
| Extra names of columns and numbers | `synonyms` | `ai_context.synonyms` | Yes for columns; never filled for numbers |
| Formula, with accepted data fixes | `expression`, `data_issues.handling_expression` | expression | Yes |
| Can it be added up | `additivity` | `additivity` | Yes |
| Unit | `unit` | `unit` | Yes |
| Currency of a number | `metrics.currency` | `currency_column`, currency of the client | Place exists, never filled |
| Links between tables | `relationships` | relationships, cardinality | Yes |
| Unique key | `primary_key` | `primary_key`, `grain_keys` | Yes |
| Date columns | `is_time` | time dimensions | Yes |
| Rows always left out | `business_rules`, kind exclusion | in the formula, or fixed filter of an area | Inside the formula |
| Financial year | fact `fiscal_year` in `company_facts`; the field on the client is never filled | `calendar` | No |
| Number and date style | `tenants.country`; `locale` is never filled | `locale` | No |
| Personal data: hide, allow | `pii_classifications.action` | `pii` | Yes: hidden columns are left out |
| Formula drivers | `drivers`, kind formula | `drivers` | Only the kind, not the details |

### New places
| # | Item | Onboarding | Our place | Choices, the same as onboarding | Published |
|---|---|---|---|---|---|
| 1 | Business area | `datasets.domain` | `label`, `description` of the area | text | No |
| 2 | Use for / not for | `datasets.when_to_use` | `when_to_use` | one line | Yes |
| 3 | Glossary | `glossary_terms` | `glossary` | abbreviation, entity, concept, status, product | In the search index only |
| | Friendly name of a table (found by the inventory check, 23 Dec) | `datasets.display_name` | `label` of the table | text | No |
| 4 | What one row means | `datasets.grain` | `row_meaning` | text | Yes |
| 5 | Data problems | `data_issues` | `data_problems` | severity: critical, warning, info; state: open, accepted, handled, ignored | Accepted ones, as notes |
| 6 | Rules in words | `business_rules.description` | `rules` | text | Only the names |
| 7 | Levels | `hierarchies`, `hierarchy_levels` | `levels` | org, geography, product, customer, time | Yes |
| 8 | Value meanings | `value_mappings` | `dirty_value_map` | stored value and business word | No |
| 9 | Confirmed numbers | `validation_cases`, `validation_results` | check list beside the model | period, filters, value, allowed difference | No |
| 10 | Up is good or bad | `metrics.desired_direction` | `desired_direction` | increase, decrease, neutral | No |
| 11 | Benchmarks | `benchmarks` | `benchmarks`, typed | target, historical_baseline, peer, threshold, seasonal_baseline | Only the kind of approved ones, and nothing can approve them yet |
| 12 | Other drivers | `drivers` | `drivers`, typed | formula, dimension, leading, external | Only the kind |
| 13 | Useful and blocked splits | `allowed_dimensions`, `rca_profile` | `useful_splits`, `blocked_splits` | reasons as in item 13 | No |
| 14 | Usual change, season | `rca_profile` (`noise`, `season`) | `usual_change`, `high_months`, `low_months` | fraction, months 1 to 12 | No |
| 15 | Events | `events` | `events` | festival, price_change, weather, supply, promotion, other; effect: increase, decrease, either | No |
| 16 | Who a number is about | `metrics.entity_field_id` | `about` | one column | No |
| 17 | Date of a number | `metrics.time_field_id` | `date` | one date column | In the Wren build only |
| 18 | Personal data: mask, count only | `pii_classifications.action` | `pii` | hide, mask, allow, allow_aggregate_only | Yes |
| 19 | Rules that calculate | `business_rules` (`condition_ast`, `output`, `time_scope`) | `calculated_rules` | classification, threshold, band, mapping, calculation; per month, quarter, year, none | No |
| 20 | Outside numbers | `external_series` | `external_series` | period and value | No. No code found that proposes them |
| 21 | Changes after go-live | `change_events` | own list, outside the model version | table and column changes, row_drop, stale, new_values | No, separate list |
| 22 | Rows without a match | `join_type` in `relationships.evidence` | `join_type` | left, inner (inner is refused for now) | No |
| | Extra names of a table and of a term | `synonyms` | `synonyms` | text | Table: yes. Term: search index |
| | Display size and format of a number | `metrics.scale`, `metrics.format` | `display_scale`, `format` | thousand, crore, ... | Format: yes. Size: never filled |

### Not taken over
| Onboarding | Why |
|---|---|
| `connections`, `connection_secrets`, `connection_checks` | Technical, secret |
| `catalog_snapshots`, `physical_tables`, `physical_columns`, `column_profiles` | Scans and statistics. They help onboarding to make its proposals |
| `company_facts`, except the financial year and the currency; the website | Help onboarding only |
| `web_findings` | The useful ones become events (15) or outside facts (12) |
| `table_role`, `default_aggregation` | Help onboarding to propose numbers |
| Confidence, evidence, who approved; `review_items` | Only for the review. The result is in the item |
| `app_users`, `invites`, `notifications`, `agent_runs`, `search_index`, `semantic_model_versions` | Belong to the onboarding product. We have our own |
| `metrics.owner_user_id`, `time_grains`, `ai_context` instructions and examples, extra names of a value, links of a glossary term | A place exists, but no code was found that fills it. For a term, a person sets the link in our layer |
| Industry packages (`packages`, `package_concepts`, `package_templates`, `tenant_packages`, `concept_mappings`) | Empty tables today. They help onboarding to propose items |

## 3. Example

**Question 1: "How are cancelled orders in the shop business this November, is that good?"**

| Step | Items at work |
|---|---|
| Search | Business area: "shop business" -> Retail sales. Value meaning: "cancelled" -> Order status |
| AI plans | One row = one order line -> it takes "Number of orders". It names the benchmark "target" |
| Code checks | Status = Cancelled |
| Query | November, stored "C" and "CANC" as one value; the target for cancelled orders in November |
| Facts | 420 against a target of 300. Down is good -> "worse than target" |
| Card | Text, rule "test orders are left out", data problem "29 and 30 November are not loaded yet" |

The target is used only because it is for the same number, month and filter. If November is not finished, the monthly target is not compared.

## 4. Deferred RCA work
Items 12, 13, 16 and 20 are inventory entries only. Preserve existing formula drivers. Defer all new RCA contracts, validators, tools, scoring and hypotheses to the separate owner-led design. Scope items 14 and 15 to the normal uses described above.

## 4b. The new search method
Tested on 790 questions of three made-up businesses, without a live AI run (`reports/retrieval_test/RESULTS.md`). "Right" means: every name that the question needs reaches the AI.

| Method | Right | Average tokens |
|---|---|---|
| Search today (without the re-ranker) | 644 (82%) | 1,563 |
| **New method** | **739 (94%)** | 2,209 |

**How it works**
1. **Meaning search, better used.** The question gets the prefix that the meaning model expects. The question is compared with the full text of each name, and also with each short name alone (name, label, synonym, glossary term).
2. **Fuzzy word search.** Words with typing errors still match.
3. **All lists are joined.** The AI gets the best 15 names, plus all names of the best 3 business areas.
4. **Very short questions** (at most 4 content words, "what is my sales?"): also 3 numbers from each of 10 more areas. Then the AI sees that there are several meanings, and asks.
5. **Second try.** If the AI sees that a name is missing, it names one or two areas from the area list. Code gives it the names of these areas, one time. If it is still missing, the answer is "not available" or a question back.

**Limits that stay:** only names that the user may see, in every list and also in the area list; exact names always come first; a follow-up keeps the names of the earlier plan; the size limit of the context.

**The re-ranker of today** is measured in the product with and without the new method. It stays only if it gives more right questions.

### Do the new items help the search?
| Item | Helps? | How we know |
|---|---|---|
| 1 Description of an area | **Not for choosing the 3 areas.** 739 right with names only; 729 when names and descriptions vote together; 732 when the description chooses one of the 3 areas. As a 4th area: 745, but a 4th area chosen by names gives 744 | Tested, 23 Dec 2026 |
| 1, 2 Area name and "use for / not for" | Expected in the **second try**: the AI reads them in the area list and chooses the right area | Not tested. With only example names in the list, a test reader chose right in 51 of 51 cases |
| 3 Glossary | **A little.** The closest test used everyday phrases for each name: 751 instead of 739. The hotel set became worse (143 instead of 147). So only approved terms are used, not free phrases | Tested with phrases, not with real glossary terms |
| 7 Levels | A found level brings the other levels of its list, so "one level down" always has its name | By logic, not tested |
| 8 Value meanings | A business word in the question ("cancelled") brings its column, also when the data holds "C" | By logic, not tested |
| 11 Benchmarks | A found number brings the name of its target | By logic, not tested |
| 17 Date of a number | A found number brings its own date | By logic, not tested |
| 18 Personal data | No help, but a limit: masked and count-only values never enter the search | Rule |
| 4, 5, 6, 9, 10, 19, 21, 22 | No help in the search | - |

Each item marked "by logic" is measured in its own step. It stays in the search only if it does not make the result of the 790 questions worse.

## 4c. The new UI
The design is in the branch `ui`. The details are in a separate file, `docs/plans/2026-12-23-ui-live-plan.md`: every item of the screens, its source, and what is missing. It comes last, because its screens show the results of the steps before it.

**The earlier steps already build parts that the UI needs**

| Step | Part of the UI |
|---|---|
| 5 Search and planning | Friendly names of areas |
| 6 Honest answers | "Data up to <date>" and the warning for old data. Without this date the stored results cannot be reused, and each opening of Home would ask the warehouse again |
| 9 Good or bad | Green and red with the right meaning |

**The design has no place yet for these results of the plan.** The designer must add them: data problems, "better / worse than target" with the name of the benchmark, business rules in words, masked values and "fewer than N", and level down as a button. This is in addition to the missing cases in section 4 of the UI plan.

**Not in this plan:** the "why" items (section 4) and the forecast (needs its own spec). They stay hidden. No screen shows a sample number.

## 5. Steps
Each step: spec text -> failing tests -> code -> review -> one commit. The owner approves each block.

| Block | Step | Items | Finished when |
|---|---|---|---|
| **A** | **1. In-scope fields and load checks** | 1–11, normal uses of 14–15, 17–19, 21; publication guard for 22 | Each supported item loads; a wrong one is refused with a clear code; old versions load as before; the test of section 2c passes; "drop" (22) is refused |
| **B** | **2. Confirmed numbers** | 9 | A wrong number stops a new version, also the first one of a new client; versions that are already live stay live |
| **B** | **3. Personal data** | 18 | A masked or count-only value is never readable, in answer, search, value list or log; two people with the same masked name stay two rows; a filter on a real value is refused; small groups are not shown |
| **C** | **4. New search method** | Section 4b | The product code finds at least 739 of the 790 questions, and no set is worse than today; a name or an area that the user may not see never appears; tokens are logged |
| **C** | **5. Search and planning** | 1, 2, 3, 4, 17 | Each number uses its own date; glossary and area words find the right names; "what does X mean?" gives the approved text |
| **C** | **6. Honest answers** | 5, 6, 21 | Warnings reflect the affected dates and whether those dates were repaired; closing an ongoing incident alone does not clear its historical warning; late data is shown; a problem is shown when table and period agree, and never when they do not |
| **C** | **7. Levels** | 7 | "One level down" works in a follow-up; additive parts reconcile; distinct counts match an independent total, including a customer in two regions |
| **D** | **8. Value meanings** | 8 | Results equal hand-written SQL in Postgres and T-SQL; index, filter and value list agree; a code without a meaning, and a number that counts the codes, are reported |
| **D** | **9. Benchmarks and ordinary context** | 10, 11, 14, 15 | Monthly thresholds use matching periods; dated notices match scope and visibility.  Each kind of benchmark equals hand-written SQL; a target that does not match is never compared; a kind that is not built yet is refused, not ignored |
| **D** | **10. Rules that calculate** | 19, first set | "Active customers per month" equals hand-written SQL; every other kind of rule is refused |
| **E** | **11. Ask and Answer** | UI plan, step 1 | Headline, text, charts, table, follow-ups, "how calculated", copy, print, CSV; every case without a normal answer has its screen; every number equals the server's answer |
| **E** | **12. Evidence** | UI plan, step 2 | Real steps, times, costs and models; a user without the SQL right gets no SQL in the reply |
| **E** | **13. Progress** | UI plan, step 3 | The phases show what really happens |
| **E** | **14. Conversations** | UI plan, step 4 | An old chat shows exactly the stored answer, 10 turns at a time, with no AI call and no query |
| **F** | **15. Saved views, extra blocks** | UI plan, step 5 | A saved view runs again without AI, with today's rights and dates; the same view twice sends one query while the data is the same |
| **F** | **16. Dashboards and watchlist** | UI plan, steps 6, 7 | A user cannot open the board or rule of another user |
| **F** | **17. Home** | UI plan, step 8 | A second made-up company with other names and currency shows a correct page |
| **F** | **18. New chart kinds** | UI plan, step 9 | Treemap, heatmap and scatter only when they are correct for the data |

- Drafts may store in-scope declarations before their consumers ship. Refuse any affected question whose calculation or disclosure depends on an unsupported declaration, with a specific reason. Other supported questions can run. Refuse publication for: "mask" and "count only" until step 3 is done, because the data would load without protection; and "drop" (22), because the totals would not be what the client chose.
- Step 1 is first, because all others need it. Step 2 is next, because it protects the totals during all later steps. Step 3 comes before search and value meanings, because both must respect it.
- Steps inside one block can be built at the same time, with three exceptions. Step 4 comes before step 5, because the glossary uses the new search. Step 11 comes before 12 to 14. Step 15 comes before 16 and 17.
- The UI (blocks E and F) comes last. Until then the present test page shows the new results.

The split of the steps over the four developers is in `docs/plans/2026-12-23-team-split.md`.

## 6. Tests
- Normal-flow release check: active customers with cancelled orders → by region → below target? → fresh deliveries question. Verify approved activity rule and counts against independent SQL, retained filters, benchmark scope, delivery date and cleared prior context. Record unnecessary clarifications and refusals.
- The made-up companies get the items, each in a different way: codes in one, levels in another, targets in a third. The hidden company is last.
- Rights, for each item: a limited user never sees a hidden term, problem, value or level.
- Measures, fixed before the run: wrong numbers 0; hidden data shown 0; the 46 hidden-company questions stay right; tokens per question before and after are logged.
- Search: the 790 questions run on the product code, not on the test scripts, after each step that changes the search. The share of vague questions that are asked back needs the real AI, so it is measured in a live run.
- A live AI run needs its own approval, with the cost first.

## 7. Open decisions
| # | Question | Recommendation |
|---|---|---|
| 1 | A confirmed number is wrong | Stop the new version, also the first one of a new client |
| 2 | Minimum group size for counts of people, when a client sets nothing | Proposed: 5 distinct people for newly configured protected counts only. The client can change it |
| 3 | Which benchmarks first | Earlier period, limits, target. Then same month of other years, and peers |
| 4 | Order of the steps, and one approval per block | As in section 5 |
| 5 | What "drop rows without a match" means | Both teams agree first. Until then it is refused |
| 6 | More areas in the search: 3 (94%, about 2,200 tokens) or 6 with the best 30 names (96%, more tokens) | 3, because the second try catches the rest |
| 7 | UI: extra blocks on an answer; who sees SQL and cost; hide an old answer when the user lost access; funnel | As in section 7 of the UI plan |
| 8 | Source when A and B are joined | Only the published version of onboarding. Never the working draft, because it can change after publishing |

The facts of the first client (meanings, levels, targets, events) go only into the private tenant folder.

## 7b. What onboarding still needs, before A and B are joined
None of this stops our build. It is for the onboarding developers.
1. A way to approve benchmarks, and a way to create limits.
2. Fill the financial year, and the number and date style.
3. Publish the items with "No" in section 2c, and the full details of benchmarks and drivers. Today only their kind is published.
4. Agree with us what "drop rows without a match" means, use it in the calculations of onboarding too, and publish it.
5. Detect new codes in the nightly check.
6. Make the format of the rules final (`condition_ast`).
7. Mark in the published version which numbers a person confirmed. Calculated numbers are saved as "passed" before the client answers, so "passed" alone is not enough.
8. Three facts that our build needs and that onboarding does not collect today. Until then a person fills them in:
   - the **person key** of a column with personal data (18);
   - the **affected dates** of a data problem, and if they are repaired (5). Today only the state and the date of detection are saved;
   - the **data cutoff** of a confirmed number (9).

One rule to keep: a column that is only proposed as personal data is protected too. The export does this already.

## 8. Code places in Phase B (folder `phase_b/`)
| Item | Place |
|---|---|
| New fields | `contracts/s1_ext.py`; allowed keys of the model block are only `tenant` and `views` in `s1/loader.py` |
| Extra names of numbers | `index/cards.py _synonyms`, `flow/b4_ambiguity.py`, `flow/name_guard.py`, `flow/b12_narrate.py` |
| Area names | `index/cards.py card_rows` (label is always None for a view), `flow/naming.py` |
| Business expression | `engine/cube/translate.py dimension`, `index/s2.py build_value_index`, `index/distinct.py _expression`; raw expression for grants (`rls_name`, grant columns in both index files), joins, `grain_keys` |
| Data problems | new list on `AnswerCard` (`contracts/response.py`), `flow/b14_answer.py`, `flow/turn.py` (ordinary cards), `ui_b/app.py` |
| Levels | `FollowUpEdit` (`contracts/plan.py`), `flow/followup.py` |
| Rows without a match | `s1/loader.py` (link checks) |
| New search | `flow/b3_retrieve.py`, `index/cards.py` (new list of short names with their vectors), `index/embed.py`, `flow/b3_rerank.py`, `flow/b4_tools.py` and `flow/b4_plan.py` (second try), `config.py` |
| UI | `docs/plans/2026-12-23-ui-live-plan.md` |
| Personal data | `engine/capabilities.py PII_MASK` and `min_group_size`, `s1/loader.py`, `flow/routes.py`, `flow/b7_validate.py`, `index/s2.py` |
| Confirmed numbers | `flow/b1_load.py load` (lowest version is served without a gate), `offline/replay.py`, `offline/refusing_runner.py` |
| Benchmarks | `contracts/ir.py` or `contracts/plan.py`, `flow/plan_build.py`, `flow/facts.py` |
