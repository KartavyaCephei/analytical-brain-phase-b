# Spec: onboarding items, block D (steps 8, 9, 10)

23 December 2026. Reviewed by the lead; the open questions of D.10 are decided as recommended. Plan: `docs/plans/2026-12-23-onboarding-items-plan.md`, version 7. GEN, REL, PLC, CHK, GAT and PRV point to `docs/specs/2026-12-23-onboarding-items-spec.md`. Every requirement has an ID and at least one test with that ID in its docstring.

**One rule for the whole block:** a number is calculated exactly as this text says, or the question is refused. A part of a question is never dropped silently.

**Not in this block:** "why" questions (items 12, 13, 16, 20), the link `inner` (item 22), seasonal and peer benchmarks, rules of kind band, mapping and calculation.

**What was checked for this draft:** the code was read. No test and no database was run. Points that need a run before the build are marked **(check first)**.

---

## D.1 Shared contract

### New fields of the question form (`contracts/ir.py`)

```python
class RuleUse(Contract):
    name: str                              # the name of a calculated rule, as the AI context shows it
    keep: Literal["yes", "no"] = "yes"     # yes: those the rule holds for; no: the others

class BenchmarkUse(Contract):
    kind: Literal["benchmark", "usual_change"] = "benchmark"
    asked: Literal["any", "target", "threshold", "earlier_period"] = "any"   # what the question asks for
    name: str | None = None                # only when the question gives the name

class IRv1(Contract):
    ...
    rules: list[RuleUse] = []
    benchmark: BenchmarkUse | None = None
```

New operations of `FollowUpEdit` (`contracts/plan.py`): `set_rule` (needs `rule: RuleUse`), `remove_rule` (no field), `set_benchmark` (needs `benchmark: BenchmarkUse`).

| ID | Requirement |
|---|---|
| SHR-1 | Both IR fields are empty by default. An IR stored before this block loads and gives the same query plan. The Cube query and the SQL of an IR without them are byte for byte the same as before. |
| SHR-2 | `capabilities.TABLE` gets rows for `rules` and `benchmark`. Without them `decide` raises `KeyError`. Cells: see D.6. |
| SHR-3 | The AI writes only names. It never writes a limit, a period of a rule, a target value or SQL. Code reads these from the model. |
| SHR-4 | The AI context lists a rule or a benchmark only when the user may see every member that it names. For a rule: entity, measure and the date of the measure. For a benchmark: its measure, target measure, splits, filter columns, and the members of its rule. Each benchmark is listed with its kind. |
| SHR-5 | A **rule** name in the IR that is unknown, and one that has a hidden member, give the same answer: code `deferred_feature`, its general sentence, no name (GEN-6). A **benchmark** name that is unknown or hidden is handled as if the benchmark did not exist (BEN-10). |
| SHR-6 | Names are compared without case and without repeated spaces (`item_checks._word`). |
| SHR-7 | A follow-up keeps rule and benchmark, because they are in the saved IR (REL-4). `set_measure` removes the benchmark, because it belongs to the measure. A fresh question starts without both. |

---

## D.2 Step 8: value meanings (VAL)

`dirty_value_map` = business word → stored values. Example: `{Cancelled: [C, CANC], Delivered: [D]}`.

### The one expression

New file `s1/value_meaning.py`. It imports no other module of the flow, the index or the engine. Three functions, used everywhere:

| Function | Result |
|---|---|
| `match_form(text)` | The text without spaces (U+0020) at both ends, in lower case |
| `to_word(meanings, value)` | The business word when `match_form(value)` is the form of the word or of one of its stored values. Else the value, unchanged |
| `business_sql(raw_sql, meanings, dialect)` | The SQL expression below, around the raw expression. In the translator it goes around the output of `_cubeify`, so `sqlglot` never writes the `CASE` text again |

| ID | Requirement |
|---|---|
| VAL-1 | The expression is a `CASE` with one `WHEN` for each business word, in the order of the model. The list of each `WHEN` holds the match form of the word itself and of each of its stored values. `ELSE` gives the stored value as text. |
| VAL-2 | A value without a meaning stays as stored. NULL stays NULL. An empty text stays an empty text. The two are not joined. |
| VAL-3 | Upper and lower case, and spaces at the ends, do not matter for a match. So a database with and one without case sensitivity give the same result. Spaces inside a text do matter: `IN TRANSIT` with one space does not match the same text with two. |
| VAL-4 | The words and values are written in the SQL as literals, not as parameters. Reason: one expression stands in SELECT and in GROUP BY, and two parameters would make two different expressions. |
| VAL-5 | **Safe literal.** Only letters, digits, space and underscore are written as they are. Each other character is written with its number: `CHR(n)` in Postgres, `NCHAR(n)` in T-SQL, joined with `\|\|` or `+`. So a quote, `--`, `/*`, `{`, `}`, `%`, `?`, `$1`, `@_1` or a backslash never stands in the SQL text. Reasons: `guard.check` refuses `--` and `/*` also inside a text; Cube reads `{ }`; psycopg reads `%`; pyodbc reads `?`. |
| VAL-6 | Letters outside a to z: some databases change only a to z with `LOWER`. The list therefore holds, when they differ: the full lower-case form; the form with only A to Z changed; and the full upper-case form with only A to Z changed. `match_form` in Python uses the full lower-case form. |

**Postgres**, for the raw expression `status_code`:

```sql
CASE WHEN LOWER(TRIM(CAST(status_code AS TEXT))) IN ('cancelled', 'c', 'canc') THEN 'Cancelled'
     WHEN LOWER(TRIM(CAST(status_code AS TEXT))) IN ('delivered', 'd') THEN 'Delivered'
     ELSE CAST(status_code AS TEXT) END
```

**T-SQL:**

```sql
CASE WHEN LOWER(LTRIM(RTRIM(CAST(status_code AS NVARCHAR(4000))))) IN (N'cancelled', N'c', N'canc') THEN N'Cancelled'
     WHEN LOWER(LTRIM(RTRIM(CAST(status_code AS NVARCHAR(4000))))) IN (N'delivered', N'd') THEN N'Delivered'
     ELSE CAST(status_code AS NVARCHAR(4000)) END
```

The word `Won't ship` is `'Won' || CHR(39) || 't ship'` in Postgres and `N'Won' + NCHAR(39) + N't ship'` in T-SQL.

### Where the word is used, and where the stored value stays

| ID | Place | Value |
|---|---|---|
| VAL-7 | Cube dimension: display, split, sort, ranking, filter, live value search | word (`business_sql`). The Cube type is `string` |
| VAL-8 | Value index and value list (`index/s2.py`, `index/distinct.py`): the values, their count and the user's filters | word |
| VAL-9 | Row rights: the hidden `rls__` dimensions of the translator, the rights conditions of `distinct.py`, the tags of the value index | stored value |
| VAL-10 | Joins, primary keys, currency and unit guards | stored value |
| VAL-11 | A formula of a measure | stored value. Code never changes a formula. The load report has CHK-10. This includes `COUNT(DISTINCT column)`: it counts stored values |

- `distinct.py` uses one function for split, filter and rights today. It becomes two: one for the word, one for the stored value.
- The tags of a word in the value index are all tags of its stored values together. A user sees the word when at least one row with it is visible to this user.

### Filters

| ID | Requirement |
|---|---|
| VAL-12 | Every value of `eq`, `neq`, `in`, `not_in` on such a column goes through `to_word` before the SQL is made. This happens in the translator and in `distinct.py`, so it also covers an area filter of a version that is already published. Doing it twice gives the same result. |
| VAL-13 | The loader accepts words and stored values in area filters, benchmark filters, confirmed numbers and event places, and compares them after `to_word`. The model document itself is not rewritten. |
| VAL-14 | A stored code in the question ("orders with status CANC") finds the word. `s2.scan`, `s2.lookup_values` and `b6_resolve._resolve_one` use `to_word` first and check the rights as today. The answer says "Cancelled". No other stored code is named. |
| VAL-15 | An approved example with a stored code (`index/s3.py`, `_literal_visible`) is looked up by its word. The example given to the AI holds the word. Approved examples are not part of a model version, so the change is made when they are read. |
| VAL-16 | `gt`, `gte`, `lt`, `lte` and `between` on such a column are refused, code `value_meaning_order`. `contains`, `is_null` and `is_not_null` stay allowed; `contains` searches the word. The translator and `distinct.py` refuse the five operators `gt`, `gte`, `lt`, `lte` and `between`, so no path goes around it. |

### Load checks

| ID | Check | Code |
|---|---|---|
| VAL-17 | CHK-7 compares with `match_form`. It also refuses two values under two words that are equal when accents are ignored, because some databases treat them as equal | `value_meaning_repeated` |
| VAL-18 | An empty word, an empty stored value, or a word without stored values. (An empty text is not a code: it stays blank) | `value_meaning_empty` |
| VAL-19 | A control character (also tab and line break), or a character above U+FFFF, in a word or a value | `value_meaning_character` |
| VAL-20 | The column is not of type String or Integer, or is a time column | `value_meaning_wrong_type` |
| VAL-21 | The column is a key of a `last` or `first` measure, the `entity` of a calculated rule, or a `person_key`. Two people with one word would become one | `value_meaning_on_key` |
| VAL-22 | CHK-11 uses `business_sql` in its query and counts the distinct results that are not a business word. So the report cannot say "covered" when the SQL does not match | report line `value_without_meaning:<member>` |

### Rights, old models, refusal texts

| ID | Requirement |
|---|---|
| VAL-23 | A stored code that the user may not see gives the same answer as a code that does not exist. |
| VAL-24 | A model without value meanings gives the same Cube model, index and value-list SQL, byte for byte. |
| VAL-25 | `DECLARATIONS["dimension.dirty_value_map"]` becomes `None`, in the commit of this step. |
| VAL-26 | A version published before this step works after a new start of the Cube model and a new value index. Until the index is rebuilt, a word is not found in the question. The release note says: rebuild the index of each model that has value meanings. |

| Code | Text for the user |
|---|---|
| `value_meaning_order` | "This field holds words, so "more than", "less than" and "between" cannot be used on it." |

### Tests of step 8

Hand-written data, one row each. Meanings: `Cancelled: [C, CANC]`, `Delivered: [D]`.

| Row | Stored status |
|---|---|
| 1 | `C` |
| 2 | `CANC` |
| 3 | `' c '` (spaces at both ends) |
| 4 | `Cancelled` |
| 5 | `D` |
| 6 | `P` |
| 7 | NULL |
| 8 | empty text |

| Test | Expected | A likely wrong build gives |
|---|---|---|
| Rows by status | Cancelled 4, Delivered 1, `P` 1, blank 1, empty text 1 | Without trim and lower case: Cancelled 3 and a row ` c `. Codes shown raw: 6 or more text rows. NULL and empty text joined: a row with 2 |
| Filter = Cancelled | 4 | Filter on the raw column: 1 |
| Filter = `CANC` (stored code) | 4 | Without `to_word`: 0 |
| Filter not equal to Cancelled | 4 (rows 5, 6, 7, 8) | NULL lost: 3 |
| Value list | `Cancelled`, `Delivered`, `P`, empty text | Raw list: 7 texts |
| User whose right is stored value = `C` | Cancelled 1 | Right on the word: 4, a leak |
| User whose right is stored value = `D`; search "Cancelled" and "CANC" | not found, same text as for "xyz" | |

- VAL-5: one test for each of `'`, `--`, `/*`, `{`, `}`, `%`, `?`, `$1`, `@_1`, backslash and backtick, as a word and as a stored value: the question runs and the word is shown exactly.
- VAL-6: a stored value with `É` and a meaning with `é`.
- VAL-3: a value with two inner spaces is not matched, and CHK-11 reports it.
- VAL-9: the SQL holds the rights condition on the raw column, and SEC-3 passes.
- VAL-15: an old approved example with `C` is still found.
- VAL-17 to VAL-21: one refusal each.
- What a T-SQL test proves: see D.7.

---

## D.3 Step 10: business rules that calculate (RUL)

This part stands before step 9, because step 9 uses it.

### Meaning

| ID | Requirement |
|---|---|
| RUL-1 | First set: `kind` classification or threshold; `op` gte ("at least") or lte ("at most"); `per` month, quarter or year. CHK-18 and CHK-19 refuse the rest at load. Both kinds are calculated in the same way. |
| RUL-2 | The rule is evaluated for each entity and each rule period, on all rows that the measure of the rule counts. The filters, splits and ranking of the question do not enter it (REL-1). The entity is evaluated as a whole, not per region (REL-2). |
| RUL-3 | The fixed filters of the area do enter the rule, because they say what the area contains. This holds also when the question replaces such a filter: the rule keeps the filter of the model. |
| RUL-4 | The row rights of the user enter the rule. A user who sees one region gets the rule calculated on that region only. |
| RUL-5 | `keep: yes` keeps the entities for which the rule is true. `keep: no` keeps the others. From these the question's filters then select the rows. |
| RUL-6 | An entity without rows for the rule in the period has the value 0. A blank sum also counts as 0. |
| RUL-7 | A blank entity is never counted. The card says so when there are such rows. |
| RUL-8 | Only entities with at least one row in the question's own part are in the result. For "at most" and for `keep: no` the answer therefore misses entities without any row in the period. The card always says this (text RUL-T3). |
| RUL-9 | One rule for each query plan. Two rules: refused, `rule_only_one`. A split by the two labels in one query: not in the first set. The AI is told to make two query plans, one with `yes` and one with `no`. |

### Period and date

| ID | Requirement |
|---|---|
| RUL-10 | The question's period must be exactly **one complete** rule period, or a trend whose grain is the rule period. Complete: it starts on the first day of the period, ends at the start of the next one, and that end is not after today. |
| RUL-11 | **Trend:** each period is evaluated on its own. A period at the start or end that is not complete is left out, and the card says so. |
| RUL-12 | **Longer, without a trend** ("active customers in the last 3 months"), shorter, still open, or all time: refused, `rule_period_not_complete`. Code does not guess between "in every month", "in one of the months" and "at least N in the whole time". |
| RUL-13 | Quarters and years follow the client calendar, as `bucket_position.bucket_calendar` decides. |
| RUL-14 | The rule uses the date of its own measure: `MeasureExt.date`, else the default date of the area. The question's own measure keeps its own date (REL-5). The two parts are joined on the entity and on the start of the period. So "active customers with deliveries in March" means: active by order date in March, and with a delivery in March. |

### What can be asked with a rule

| ID | Requirement |
|---|---|
| RUL-15 | **Measures of the question.** (a) The count of the entity: a measure `COUNT(DISTINCT <raw expression of the entity>)`, nothing else inside. For a protected entity it must be `COUNT(DISTINCT <person_key>)`; a count of the protected column itself is not accepted, because two people can have one name. (b) An additive measure whose parts may be added (`summable`). Every other measure is refused, `rule_measure_not_counted`. Reason: an average, a ratio or a count of something else cannot be made from values per entity. |
| RUL-16 | The model must have the count of the entity in the same area. If the question needs it and there is none in the accepted form: refused, `rule_count_measure_missing`. Code does not invent a measure, because a benchmark, a unit and a label need a declared one. The load report has the line `rule_without_count:<rule>`. |
| RUL-17 | The entity and the measure of the rule must be in the area of the question. Else refused, `rule_not_in_area`. |
| RUL-18 | **Total.** The total of the count of entities is always its own query with the same rule, never a sum of rows. A trend of a rule has no total. |
| RUL-19 | **Filters** of the question apply only to the question's part. **Splits** are splits of the question's part. |
| RUL-20 | **Ranking, sort, limit, group filter** apply to the final numbers, after the rule. |
| RUL-21 | **Comparison of periods:** each side evaluates the rule in its own complete period. The compared period must also be complete. **Comparison of segments:** the segment filters are question filters, so they come after the rule. The two sides run as two queries and are joined as stock measures are today (`crossview._rows_apart`). |
| RUL-22 | **Share** together with a rule: refused, `rule_with_share`. |
| RUL-23 | **Entity is personal data** (section 5 of the spec). `mask`, or `allow_aggregate_only`: the rule is evaluated on the `person_key`. The key is used only inside the database and never returned. The count is a protected count (PRV-13 to PRV-18: "fewer than N"). A list of the entities follows PRV-6 and PRV-8. Without a `person_key`: refused, `masked_list_needs_key`. |
| RUL-24 | A rule that the question names, but the plan does not use, is refused, `rule_not_used`. B7 finds it with the same word check as GAT-2. The word check covers the name, the other words and the labels. The exception of GAT-2 stays: a used measure that has these words in its own name. |

### How the SQL is made: comparison and choice

| Point | Cube model (`sub_query` dimension or multi-stage measure) | Our own outer query around two Cube queries |
|---|---|---|
| Period of the question | A `sub_query` dimension is fixed in the model. It does not take the period of the question | The rule query has the period |
| Rights | `queryRewrite` in `server.js` adds the rights filter to the outer query. The inner query would read the governed table without it, and SEC-3 (`check_policy_sql`) would refuse it | Both queries are ordinary Cube queries, each with its rights filter |
| "Before the question's filters" | A member of the same query gets the same filters | Two queries, so the filters are separate |
| T-SQL | Nested forms with their own `WITH` cannot stand in a CTE | Each body is one plain SELECT |
| Existing code | None | The pattern of `semi_additive.py`; `crossview._renumber`, `_side_body`, `_quote` |

**Choice: our own outer query**, new file `engine/calculated_rules.py`. The SQL of Cube is put in unchanged. Our text is only added around it (SEC-1). The points on the Cube side come from reading the code; no Cube model was built to try them.

| ID | Requirement |
|---|---|
| RUL-25 | **Rule query (Cube):** entity, date of the rule at the grain `per`, measure of the rule; period; fixed filters of the area. |
| RUL-26 | **Question query (Cube):** entity, date of the question's measure at the grain `per`, splits, the additive measure or the count; period; filters of the question and of the area; guard columns for currency and unit. |
| RUL-27 | Both: no order, limit = `LIMITS.rule_inner_cap`. A Cube body with its own `WITH` is refused (`_side_body`). |
| RUL-28 | Parameters: first those of the rule query, then those of the question query with their numbers moved up (`_renumber`), then the value of the rule, then the numbers of the group filters. |
| RUL-29 | The number of rows of **both** inner queries comes back in hidden columns, also when no group is left. When one reaches the cap, no number is given: `rule_too_many_rows`. |
| RUL-30 | SEC-3 runs on the final text. The query goes through the gateway as every other one. The outermost SELECT has no TOP or LIMIT of its own in T-SQL, because the gateway adds it. |
| RUL-31 | Names of our CTEs start with `cr__`. The hidden columns and the marker row are removed before the result leaves the engine. |

### Full example

Question: "active customers with cancelled orders in November 2025, by region". Rule: at least 3 orders per month. The bodies of `cr__rule` and `cr__ask` show the form of Cube's text; the real text is taken from Cube as it is. The text around them is fixed by this spec. To keep it readable, aliases are short and the time-zone casts of Cube are left out.

**Postgres**, parameters: `['2025-11-01', '2025-12-01', '2025-11-01', '2025-12-01', 'Cancelled', 3]`

```sql
WITH cr__rule AS (
  SELECT "k".customer_ref AS "ent", date_trunc('month', "k".order_date) AS "per", COUNT(*) AS "val"
  FROM wh.k_orders AS "k"
  WHERE "k".order_date >= $1::timestamp AND "k".order_date < $2::timestamp
  GROUP BY 1, 2 LIMIT 1000000
), cr__ask AS (
  SELECT "k".customer_ref AS "ent", date_trunc('month', "k".order_date) AS "per", "k".region AS "region",
         COUNT(DISTINCT "k".customer_ref) AS "customers"
  FROM wh.k_orders AS "k"
  WHERE "k".order_date >= $3::timestamp AND "k".order_date < $4::timestamp
    AND (CASE WHEN LOWER(TRIM(CAST("k".status_code AS TEXT))) IN ('cancelled', 'c', 'canc') THEN 'Cancelled'
              WHEN LOWER(TRIM(CAST("k".status_code AS TEXT))) IN ('delivered', 'd') THEN 'Delivered'
              ELSE CAST("k".status_code AS TEXT) END) = $5
  GROUP BY 1, 2, 3 LIMIT 1000000
), cr__size AS (
  SELECT (SELECT COUNT(*) FROM cr__rule) AS "cr__rule_n", (SELECT COUNT(*) FROM cr__ask) AS "cr__ask_n",
         (SELECT COUNT(*) FROM cr__ask WHERE "ent" IS NULL) AS "cr__blank_n"
), cr__kept AS (
  SELECT a.* FROM cr__ask AS a
  LEFT JOIN cr__rule AS r ON r."ent" = a."ent" AND r."per" = a."per"
  WHERE a."ent" IS NOT NULL AND COALESCE(r."val", 0) >= CAST($6 AS numeric)
), cr__out AS (
  SELECT "region", COUNT(DISTINCT "ent") AS "customers", 1 AS "cr__hit"
  FROM cr__kept GROUP BY "region"
)
SELECT o."region", o."customers", o."cr__hit", s."cr__rule_n", s."cr__ask_n", s."cr__blank_n"
FROM cr__size AS s LEFT JOIN cr__out AS o ON 1 = 1
ORDER BY o."customers" DESC NULLS LAST
```

**T-SQL**, same parameters:

```sql
WITH cr__rule AS (
  SELECT TOP 1000000 [k].[customer_ref] AS [ent], DATEADD(month, DATEDIFF(month, 0, [k].[order_date]), 0) AS [per],
         COUNT(*) AS [val]
  FROM [wh].[k_orders] AS [k]
  WHERE [k].[order_date] >= CAST(@_1 AS DATETIME2) AND [k].[order_date] < CAST(@_2 AS DATETIME2)
  GROUP BY [k].[customer_ref], DATEADD(month, DATEDIFF(month, 0, [k].[order_date]), 0)
), cr__ask AS (
  SELECT TOP 1000000 [k].[customer_ref] AS [ent], DATEADD(month, DATEDIFF(month, 0, [k].[order_date]), 0) AS [per],
         [k].[region] AS [region], COUNT(DISTINCT [k].[customer_ref]) AS [customers]
  FROM [wh].[k_orders] AS [k]
  WHERE [k].[order_date] >= CAST(@_3 AS DATETIME2) AND [k].[order_date] < CAST(@_4 AS DATETIME2)
    AND (CASE WHEN LOWER(LTRIM(RTRIM(CAST([k].[status_code] AS NVARCHAR(4000))))) IN (N'cancelled', N'c', N'canc') THEN N'Cancelled'
              WHEN LOWER(LTRIM(RTRIM(CAST([k].[status_code] AS NVARCHAR(4000))))) IN (N'delivered', N'd') THEN N'Delivered'
              ELSE CAST([k].[status_code] AS NVARCHAR(4000)) END) = @_5
  GROUP BY [k].[customer_ref], DATEADD(month, DATEDIFF(month, 0, [k].[order_date]), 0), [k].[region]
), cr__size AS (
  SELECT (SELECT COUNT(*) FROM cr__rule) AS [cr__rule_n], (SELECT COUNT(*) FROM cr__ask) AS [cr__ask_n],
         (SELECT COUNT(*) FROM cr__ask WHERE [ent] IS NULL) AS [cr__blank_n]
), cr__kept AS (
  SELECT a.* FROM cr__ask AS a
  LEFT JOIN cr__rule AS r ON r.[ent] = a.[ent] AND r.[per] = a.[per]
  WHERE a.[ent] IS NOT NULL AND COALESCE(r.[val], 0) >= CAST(@_6 AS DECIMAL(38, 10))
), cr__out AS (
  SELECT [region], COUNT(DISTINCT [ent]) AS [customers], 1 AS [cr__hit]
  FROM cr__kept GROUP BY [region]
)
SELECT o.[region], o.[customers], o.[cr__hit], s.[cr__rule_n], s.[cr__ask_n], s.[cr__blank_n]
FROM cr__size AS s LEFT JOIN cr__out AS o ON 1 = 1
ORDER BY o.[customers] DESC
```

How the parts change:

| Case | Change |
|---|---|
| `keep: no` | The condition on the value becomes `<` for "at least" and `>` for "at most" |
| Trend | `"per"` is also in the SELECT and GROUP BY of `cr__out` |
| Total | No split in `cr__ask` and in `cr__out`; no GROUP BY. This is a separate query |
| Additive measure | `SUM("<measure>")` in place of `COUNT(DISTINCT "ent")` |
| Guard columns | `MIN`, `MAX`, `SUM`, as `_GUARD_AGG` in `semi_additive.py` |
| Group filter | `HAVING` in `cr__out`. The size columns are not in it, so the cap is always seen |
| Limit | In `cr__out`: `ORDER BY ... LIMIT n`, or `TOP (n) ... ORDER BY`. The outer ORDER BY repeats the order |
| No group left | `cr__out` is empty. One row with `cr__hit` NULL comes back. The engine reads the sizes, drops the row and gives `empty` |

### Limit of the inner queries

- An inner query has one row for each entity and period. The present cap of 50,000 (`semi_additive_inner_cap`) is too low for customers of a normal company.
- New setting `LIMITS.rule_inner_cap`, proposed 1,000,000. These rows stay inside the database.
- `CUBEJS_DB_QUERY_LIMIT` is set to the same number in `process.py`. `semi_additive_inner_cap` stays 50,000.
- **(check first)** One test compiles a query with this limit through Cube in both dialects and reads the limit in the SQL. The value comes from a comment in `config.py`; it was not tried.

### Helper queries (`flow/step_shape.py`)

| ID | Requirement |
|---|---|
| RUL-32 | `grand_total`: keeps the rule and removes the benchmark. With a trend it gives no total, because the whole time is longer than the rule period. |
| RUL-33 | `diagnose` ("did the filters remove all rows?"): keeps the rule and the period, and does not set the grain to year. When rows come back, the text says that the filters **and the rule** left nothing. |

### Load checks

These stand in a new file `s1/rule_checks.py`.

| ID | Check | Code |
|---|---|---|
| RUL-34 | The measure of the rule is not additive with addable parts, and not a `COUNT` or `COUNT(DISTINCT)` | `rule_measure_not_supported` |
| RUL-35 | `value` is not a finite number, or is below 0. For "at least" it must be above 0, because "at least 0" is true for all | `rule_value_invalid` |
| RUL-36 | No area has both the entity and the measure of the rule | `rule_members_apart` |

The engine repeats RUL-34 and RUL-35 for a version that is already published, and refuses the question with `calculated_rule_not_supported`.

### Refusal codes and texts

`<rule>` is the name of the rule in the model. It is shown only when the user may see the rule.

| Code | Text for the user |
|---|---|
| `rule_period_not_complete` | "The rule "<rule>" is counted per <month>. Ask for one complete <month>, or ask for the numbers by <month>." |
| `rule_measure_not_counted` | "This number cannot be calculated together with the rule "<rule>"." |
| `rule_count_measure_missing` | "The data has no approved count for the rule "<rule>", so it cannot be counted." |
| `rule_not_in_area` | "The rule "<rule>" cannot be used for this part of the data." |
| `rule_not_used` | "The question uses the rule "<rule>", but the calculation did not use it. Please ask the question again in other words." |
| `rule_only_one` | "Only one business rule can be used in one question." |
| `rule_with_share` | "A share of the total cannot be combined with a business rule yet." |
| `rule_too_many_rows` | "There are too many <entity name> in this period to calculate the rule safely." |

Texts on a normal card:

| ID | When | Text |
|---|---|---|
| RUL-T1 | always | "<rule>: at least <value> <measure name> per <month>. The rule uses all rows of the period, before the filters of the question." ("at most" for lte. For `keep: no` the text starts with "Not <rule>. The rule is:") |
| RUL-T2 | blank entities | "Rows without <entity name> are not counted." |
| RUL-T3 | "at most", or `keep: no` | "<entity name> without any matching row in the period are not in this result." |
| RUL-T4 | trend with an open or cut period | "Only complete periods are shown." |
| RUL-T5 | grouped count | "One <entity name> can be in several groups, so the groups may add up to more than the total." |

### Rights and old models

| ID | Requirement |
|---|---|
| RUL-37 | The rule is calculated only from rows that the user may see. No text says that other rows exist. The field `rls_applied` of the card stays as today. |
| RUL-38 | A model without rules, and a question without a rule, give the same SQL as before. |
| RUL-39 | `DECLARATIONS["calculated_rules"]` becomes `None`, in the commit of this step. |

### Tests of step 10

Rule "active customers": at least 3 orders per month, entity customer, measure number of orders. All orders are in November 2025, except one. Today is 10 December 2025.

| Customer | Orders (region, stored status) |
|---|---|
| K1 | North `D`, North `C`, South `D` |
| K2 | North `C`, South `CANC`, South `D` |
| K3 | North `C`, North `C`; and in October North `D` |
| K4 | North `D`, North `D`, North `D` |
| K5 | South `CANC`, South `CANC`, South `CANC` |
| K6 | North `C` |

| Test | Expected | Customers |
|---|---|---|
| Active customers, November | 4 | K1, K2, K4, K5 |
| ... with cancelled orders | **3** | K1, K2, K5 |
| ... by region | North 2, South 2, total 3 | North K1, K2; South K2, K5 |
| Cancelled orders of active customers | 6; North 2, South 4 | additive measure |
| Not active, November | 2 | K3, K6 |
| Rule "at most 2 orders" | 2 | K3, K6 |
| Trend October and November, active | engine result: no row for October, 4 for November. The card treats the missing month as today | |
| User with rights on North only: active / with cancelled | 1 / 0 | K4 / none |

"With cancelled orders" must be 3. Each wrong build gives another number:

| Wrong build | Result |
|---|---|
| Filter before the rule | 1 (K5) |
| No rule | 5 |
| Only the code `C`, without `CANC` | 2 |
| Rule on all time, October too | 4 (K3 comes in) |
| "more than" in place of "at least" | 0 |
| Rows counted, not customers | 6 |
| Total as the sum of the regions | 4 |
| Rule per region | North 0, South 1 |

More tests:
- RUL-12: last 3 months without a trend, 1 to 15 November, the open December, all time: each refused.
- RUL-14: rule date and question date differ. Data in the shop company: orders and deliveries in March.
- RUL-23: two active customers with the same name count as 2 (count of names: 1); a model with only the count of names is refused.
- RUL-23: masked entity: no key and no name in result, log, trace or AI prompt; a count of 3 with N = 5 shows "fewer than 5".
- RUL-28: different values in both bodies, and more than 9 parameters in total. Swapped numbers must give another result.
- RUL-29: cap set to 5: the rule query reaches it; the question query reaches it; it is reached and no group is left. Each is refused.
- RUL-30: the rights condition is in both bodies. If one is removed by hand, SEC-3 refuses the text.
- RUL-24 and SHR-5: rule named but not used; rule with a hidden member gives the general sentence only.
- The company "shop" has the rule with 2 orders: active in March = 3; with cancelled orders = 2 (`expected_items.sql`).

---

## D.4 Step 9: direction, benchmarks, usual change, notices (BEN)

### Direction

| ID | Requirement |
|---|---|
| BEN-1 | One function gives the direction of a measure: `desired_direction`, else `higher_is_better`, else the Ossie direction, else none. CHK-12 makes sure that they agree. |
| BEN-2 | Direction `increase`: higher is better. `decrease`: lower is better. `neutral` or none: the answer says only "rose", "fell", "above", "below". It never says "better", "worse", "good" or "bad". |
| BEN-3 | Code decides the word and gives it to the writer as a fact. The writer may not use a judging word without such a fact. |
| BEN-4 | When a critical data problem touches the table and the period of the answer or of the benchmark (step 6), no judging word is given. The numbers stay, with the warning of step 6. |

### Which benchmark

| ID | Requirement |
|---|---|
| BEN-5 | The AI sets `benchmark` only when the question asks for a judgement ("below target?", "is that good?"). A question without it gets no benchmark. |
| BEN-6 | Only benchmarks whose members the user may see count. A hidden one is handled everywhere as if it did not exist. With a name: that benchmark. Without a name: the first typed one in the list of the measure (approved order) of the kind in `asked`; with `any` the first of all. "Below target?" therefore never takes a threshold. The card says which one (BEN-T1). Text entries of the list are not used. |
| BEN-7 | The chosen one is seasonal or peer: refused, `benchmark_kind_not_supported`. Code does not take the next one silently. |
| BEN-8 | The question names a benchmark of a used measure that the user may see, but the plan has none: refused, `benchmark_not_used`. Same word check as GAT-4. For a hidden one there is no refusal. |
| BEN-9 | One measure for each query plan with a benchmark. With several measures, or together with `compare`, `rank`, `share` or a comparison of several plans: refused, `benchmark_with_other_parts`. The text for the AI says: "For `usual_change` and for a benchmark, leave `compare` out: code makes the comparison." |
| BEN-10 | These two are not refusals; the number is given. No benchmark that the user may see (none defined, hidden, or unknown name): BEN-T2. A visible benchmark that does not match, or that BEN-30 to BEN-32 stop: BEN-T3. |

### Earlier period (`historical_baseline`)

| ID | Requirement |
|---|---|
| BEN-11 | Code makes a comparison with the same measure, splits, filters and rule, with the period moved back by `offset_months` calendar months. It uses the comparison that exists today (`arbitrary_periods`). |
| BEN-12 | The period must start on the first day of a month. It must end at a month start, or be the current month or period up to today. For an open period the compared part has the same number of days. It is never the whole earlier period. |
| BEN-13 | Another period, a trend, or all time: BEN-T3. With a rule, both periods must be complete (RUL-21), else the refusal of RUL-12. |

### Threshold

| ID | Requirement |
|---|---|
| BEN-14 | Compared only when: no split, no filter in the question, no rule, and the period is one complete period `per` or a trend with this grain. Else BEN-T3. |
| BEN-15 | Direction `increase`: the limit is reached when the value is equal to it or lower. Direction `decrease`: when it is equal or higher. `bad` is tested before `warn`. |
| BEN-16 | Without direction, or neutral: only "above", "below" or "equal to" the limit. |
| BEN-17 | Load check: with direction `increase`, `bad` must be below `warn`; with `decrease`, above. Else `benchmark_limits_reversed`. |

### Target

The target value comes from its own measure, often in another area. It is a second query through the gateway, with the rights of the user.

| ID | Requirement |
|---|---|
| BEN-18 | **All** these must hold. If one does not, the number is given with BEN-T3, and no target value is shown. |
| BEN-19 | **Period:** exactly one complete period `per`, or a trend with this grain. A target for a month is not compared with 10 days, a quarter or an open month. Months of a target are never added. |
| BEN-20 | **Rule:** the rule of the question is the rule of the benchmark, with `keep: yes`; or both have none. |
| BEN-21 | **Split:** each member of `splits` is either a split of the question, or has a filter `eq` with one value in the question. The question has no other split. Two dimensions are the same when they have the same id or the same `shared_dimension_id`. |
| BEN-22 | **Filters:** the filters of the question, without those that BEN-21 used, equal the filters of the benchmark. Order does not matter. Values are compared after `to_word`. |
| BEN-23 | **Unit and currency:** same unit, and one currency on both sides, equal, read from the rows by `unit_guard`. Nothing is converted. |
| BEN-24 | A target is **never divided**: not by days, months, regions or products. It is also never added over regions. "Total against target", when the target is per region, is therefore BEN-T3 in the first set. |
| BEN-25 | The period of the target is read by the date of the target measure (`MeasureExt.date`, else the default date of its area). |
| BEN-26 | The filters of BEN-21 also go to the target query. The fixed filters of the target's area apply. |
| BEN-27 | The rows are joined in Python on the split values and the period. Two keys that differ only in case or spaces: refused as today (`merge_key_ambiguous`). A result cut by the row limit is not compared: BEN-T3. |
| BEN-28 | A group without a target shows its number and "no target". It has no difference. A target of 0 gives a difference, but no percentage. |
| BEN-29 | A target for a group that has no rows in the answer is not shown as a row. A user without row limits gets BEN-T5 with the number of such groups. |

### Rights of a target

A user who may see one region gets a partial number. A target for the whole company would then look "missed". That is a wrong answer.

| ID | Requirement |
|---|---|
| BEN-30 | The comparison is made only when, in the area of the number and in the area of the target, every row right of the user (also a "not allowed" rule) is on a column that belongs to `splits`. A user without row limits always passes. |
| BEN-31 | With a rule in the question, a user with any row limit on the number gets BEN-T3. Reason: the rule was calculated from a part of the rows (RUL-4), and the target was set for all. |
| BEN-32 | The same holds for a threshold and for the usual change: with any row limit there is no judgement, only BEN-T3. |
| BEN-33 | A hidden target and a target that does not exist give exactly the same card (BEN-T2). A target stopped by a right gives the same text as one that does not match (BEN-T3). No text says that a right was the reason. |
| BEN-48 | When a rights column has value meanings, the comparison gives BEN-T3 for a user with this right. Reason: rights use stored values. A user may see only a part of the rows of one word. |

### Usual monthly change (item 14)

| ID | Requirement |
|---|---|
| BEN-34 | Used only when the question asks if a change is normal (`kind: usual_change`). |
| BEN-35 | One complete month against the complete month before. No split, no filter, no rule. Else BEN-T3. |
| BEN-36 | The change is inside the range when its size, as a fraction, is not more than `usual_change`. Compared before rounding, with exact numbers. |
| BEN-37 | The month before is 0, blank or negative; or `change_unit` is not `pct`: no judgement, BEN-T3. |
| BEN-38 | When one of the two months is in `high_months` or `low_months`, the text BEN-T8 is added. It gives no reason for the change. |
| BEN-39 | The text always says that the range is configured, with its source. Code calculated nothing from history. |

### Dated notices (item 15)

| ID | Requirement |
|---|---|
| BEN-40 | Events are stored beside the model, in a table for each client. The lead gives the migration number. Storing uses the check CHK-21. |
| BEN-41 | A notice is shown when all hold: `approved`; the days overlap with the period of the answer (`end` is the last day); the place matches; the user may see the place. |
| BEN-42 | **Place matches:** the event has no place; or the answer has a split or a filter on the place column that includes the value (after `to_word`). An event with a place is not shown on an answer for the whole company. |
| BEN-43 | A place that the user may not see: the notice is not shown at all. Nothing says that one was left out. |
| BEN-44 | A notice never says that the event changed the number. `expected_effect` is not shown and not given to the writer. |
| BEN-45 | At most 3 notices, by start date, then by name. More: "and <n> more". They stand in the notice list that step 6 adds to the card. |

### Texts

| ID | Text |
|---|---|
| BEN-T1 | "Compared with "<benchmark>" (approved by: <source>)." |
| BEN-T2 | "No target or other benchmark is available for this number." |
| BEN-T3 | "There is no matching benchmark for this question, so the number is not judged." With `asked: target`: "There is no matching target for this question, so the number is not compared." |
| BEN-T4 | Facts: "above", "below" or "equal to" the target. With a direction also "better than" or "worse than". Threshold: "past the warning limit", "past the critical limit", "within the limits" |
| BEN-T5 | "<n> groups have a target but no data in this period." |
| BEN-T6 | "The change is within the usual monthly change of <x> % (configured by: <source>)." |
| BEN-T7 | "The change is larger than the usual monthly change of <x> % (configured by: <source>)." |
| BEN-T8 | "<Month> is marked as a high month." or "... low month." |
| BEN-T9 | "In this period: <event name>, <start> to <end>." With a place: "... in <place>." |

| Code | Text for the user |
|---|---|
| `benchmark_kind_not_supported` | "This kind of benchmark is not supported yet." |
| `benchmark_not_used` | "The question names a benchmark, but the calculation did not use it. Please ask the question again in other words." |
| `benchmark_with_other_parts` | "A benchmark can be used for one number at a time, without a ranking, a share or another comparison." |

### Second part, not in this step

- **Seasonal:** the same months of the last `years` years. Open: average or range, and what to do with a missing year.
- **Peer:** the other groups of the `by` column. Open: average or middle value, and small groups.
- Both load today and are refused in a question (BEN-7).

### Old models

| ID | Requirement |
|---|---|
| BEN-46 | A question without `benchmark` sends the same queries as before. A model without the new fields gives the same card. |
| BEN-47 | `DECLARATIONS["measure.benchmarks"]` becomes `None`, in the commit of this step. The kinds that are not built are refused by BEN-7. `REFUSALS["deferred_feature:target_baseline"]` stays for old records. |

### Tests of step 9

Company "shop", March 2025, order value. Target per region and month: North 1200, South 300. Direction `increase`.

| Test | Expected | A likely wrong build gives |
|---|---|---|
| March by region against the target | North 1300, target 1200, above, +100. South 250, target 300, below, -50 | By delivery date: North 1200, "equal". April too: North 2150 |
| March without a split | 1550 and BEN-T3 | Targets added: 1500, "above" |
| March, filter North | 1300 against 1200 | Filter not sent to the target: 1500, "below" |
| 1 to 15 March by region | BEN-T3 | Target divided by days |
| First quarter by region | BEN-T3 | Compared with the March target |
| March by region and status | BEN-T3 | Each status judged against the region target |
| March by region, only cancelled orders | BEN-T3 | Cancelled value against the full target |
| User with rights on North, by region | North 1300 against 1200; South is not named anywhere | |
| User with rights on status `D`, by region | BEN-T3 | North 1000 against 1200, "below" |
| User without the target area; and the same question on a model without a target | BEN-T2 in both, the cards are equal | A text that shows that a target exists |
| Region stored as `North` and `N`, both with the word North; user with a right on stored value `N` | BEN-T3 | A part of North against the full target |

Earlier period, `offset_months: 1`:

| Test | Expected | Wrong build |
|---|---|---|
| March against February | 1550 against 200 | |
| 1 to 5 April (today is 6 April) | 450 against 600 (1 to 5 March) | Whole March: 1550 |

Threshold on the number of orders, `warn: 10`, `bad: 5`, per month, direction `increase`:

| Test | Expected |
|---|---|
| February, 1 order | past the critical limit |
| March, 8 orders | past the warning limit |
| Value exactly 5, and exactly 10 (made data) | critical, and warning |
| The same with direction `decrease`, `warn: 5`, `bad: 10`, March | past the warning limit |
| No direction, March | "below" 10 and "above" 5; no judging word |

Usual change 0.2: 100 → 120 is inside; 100 → 121 is outside; 100 → 80 is inside; 0 → 50 is not judged; an open month is not judged.

Target on a rule, with the customers of D.3. Benchmark on the count of customers: rule "active customers", filter status = `C` (a stored code, on purpose), per month, split region. Targets for November: North 1, South 3.

| Test | Expected |
|---|---|
| Active customers with cancelled orders by region, "below target?" | North 2, target 1, above. South 2, target 3, below |
| The same without the rule | BEN-T3 |
| The same without "cancelled" | BEN-T3 |
| The same, total | 3 and BEN-T3. Never 4 |
| The same, user with rights on North | BEN-T3 (BEN-31) |

Notices: last day inside, one day after the end, not approved, place in another region, place hidden from the user, event without a place.

---

## D.5 The release conversation

| Turn | Edit of the plan | Answer on the data of D.3 |
|---|---|---|
| "How many active customers with cancelled orders in November?" | new: count of customers, rule, filter Cancelled | 3 |
| "by region" | `set_grouping` | North 2, South 2, total 3 |
| "below target?" | `set_benchmark` | North above, South below |
| "How many deliveries in November?" | fresh question | **14**, by delivery date; no rule, no filter, no target |

Delivery dates for the last turn: every order is delivered in the month of the order, except two orders of K5 (delivered in December) and the October order of K3 (delivered in November). Wrong builds of the last turn: order date used 15; rule kept 10; "cancelled" kept 7; both kept 4.

---

## D.6 Capability table

Codes have the prefix of their neighbours where the file uses one. Every code of the refusal tables above gets an entry in `REFUSALS`.

| Row | single | same view compare | compared plans, rows | compared plans, totals |
|---|---|---|---|---|
| `rules` | built | built | built | built |
| `benchmark` | built | `benchmark_with_other_parts` | `benchmark_with_other_parts` | `benchmark_with_other_parts` |
| `rules:several` (more than one rule, added by `operations_of`) | `rule_only_one` | same | same | same |
| conflict `rules` + `share` | `rule_with_share` | same | same | same |
| conflict `benchmark` + `rank`, `benchmark` + `share` | `benchmark_with_other_parts` | same | same | same |

- An earlier-period benchmark becomes a comparison only **after** this check, inside our code. The check reads the plan of the AI.
- The codes in this table need a text for the AI (`planner`), as each code of the table has.
- Text for the AI, rules: "Use `rules` when the question uses the name of a listed rule. For several months, set time_grain to the period of the rule."

---

## D.7 What a T-SQL test proves

There is no SQL Server in the tests. A T-SQL test does this, and says so in its docstring:

1. Cube compiles with `engine="mssql"` (as `test_engine_sum_div_const.py`).
2. The final text passes SEC-3 and the gateway guard with `add_row_limit`.
3. The text equals a hand-written T-SQL text, for the parts that we write ourselves.

**No T-SQL result is calculated.** The numbers are proved in Postgres only. `DuckDbReadOnlyRunner` cannot help here. This was tried with its translator (`sqlglot`, text only): `NCHAR(39)`, `N'...'` and `+` between texts stay as they are, and the month form of T-SQL becomes `0 + INTERVAL ...`. The plan asks for equal results in both dialects, so this part of "finished when" stays open (open question 9).

The case rules (collation) and the speed of a real SQL Server or Fabric are also not proved. VAL-3 is written so that the case rules do not matter.

### Tests for every code

- Each refusal code of D.2 to D.4, at load and at a question, has one test that gets it and one test of the nearest allowed case that does not. The question test compares the full text for the user.
- `rule_measure_not_counted`: an average with a rule. `rule_not_in_area`: a rule of another area. `rule_with_share`, `rule_only_one`: one question each. `benchmark_with_other_parts`: one test each for two measures, `compare`, `rank`, `share` and compared plans. `benchmark_kind_not_supported`: a seasonal and a peer benchmark, also when it is the first of the list.
- `rule_measure_not_supported`: an average and a stock measure. `rule_value_invalid`: "at least 0". `rule_members_apart`: entity and measure without a common area. `benchmark_limits_reversed`: both directions.

---

## D.8 Files and owners (round 3)

One owner for each file. Files marked **new owner** are not in the round 3 table of the team split.

| Developer | Files |
|---|---|
| **Dev 1** (step 8) | `s1/value_meaning.py` (new), `engine/cube/translate.py`, `index/s2.py`, `index/distinct.py`; **new owner:** `index/s3.py`, `flow/b6_resolve.py`, `s1/item_checks.py`, `s1/loader.py`, `engine/cube/live_lookup.py` |
| **Dev 2** | tests only: `tests/fixtures/companies/`, the release conversation |
| **Lead** (step 10) | `engine/calculated_rules.py` (new), `s1/rule_checks.py` (new), `engine/capabilities.py`, `flow/b7_validate.py`; **new owner:** `contracts/ir.py`, `flow/b7_gates.py`, `engine/cube/engine.py`, `engine/cube/process.py`, `engine/crossview.py`, `config.py`, `flow/step_shape.py`, `flow/b4_plan.py`, `flow/b4_tools.py` |
| **Dev 4** (step 9) | `flow/benchmarks.py` (new), `s1/benchmark_checks.py` (new), `flow/notices.py` (new), the migration, `flow/facts.py`, `flow/plan_build.py`, `contracts/plan.py`, `flow/turn.py`, `flow/b12_narrate.py`; **new owner:** `contracts/response.py`, `flow/b14_answer.py`, `flow/followup.py`, `flow/disclosures.py`, `flow/notes.py`, `flow/naming.py` |

- `engine/capabilities.py`: Dev 1 and Dev 4 change only their own entry of `DECLARATIONS`, as the team split says. All other new rows and codes come from the lead in the first delivery.
- `s1/item_checks.py` calls `rule_checks.check` and `benchmark_checks.check`. Dev 1 adds both calls. The two files start with an empty check, delivered by the lead.
- BEN-1 (direction) is in `flow/benchmarks.py`. BEN-17 is in `s1/benchmark_checks.py`.
- BEN-7 to BEN-9 are checked in `flow/b7_validate.py`. The lead writes these checks in the first delivery. They use `benchmarks.choose(info, user, measure, use)` of Dev 4; the lead delivers its empty form.
- `s1/beside.py` (event places and confirmed numbers, VAL-13): Dev 1. `flow/b10_shape.py` (text of RUL-33): lead.
- Not changed: `engine/semi_additive.py`, `engine/sql_checks.py`, `engine/rls.py`, `index/policy.py`, `flow/routes.py`. The value list of `routes.py` uses `index/distinct.py`.

**Additions that Dev 2 makes to the company "shop"** (it lacks them today):
- a measure `COUNT(DISTINCT customer_ref)`, in the area `shopping`. Without it the rule cannot be counted (RUL-16);
- `desired_direction: increase` on the order value;
- one user with rights on North, and one with rights on status `D`;
- the customers K1 to K6 in a table of their own, with their targets.

---

## D.9 Order and dependencies

| Needs | Why |
|---|---|
| All three need the first delivery of the lead: IR fields, capability rows, codes, empty check files | Nobody waits for a shared file later |
| 9 needs 8 | Filters are compared as words (BEN-22) |
| 9 needs 10 | A target may name a rule (BEN-20) |
| 10 needs 8 | Only for the tests with "cancelled" |
| 10 needs step 3 | Masked entity (RUL-23). Until then a rule on personal data is refused |
| 10 and 9 need step 5 | The date of a measure. `measure.date` must be `None` in `DECLARATIONS` |
| 9 needs step 6 | Data problems (BEN-4) and the notice list (BEN-45) |
| The release conversation (Dev 2) needs 8, 9 and 10 | |

Steps 8 and 10 can be built at the same time. In step 9 the direction, earlier period, threshold, usual change and notices do not wait for 8 and 10. The target part comes last.

---

## D.10 Open questions

| # | Question | Recommended answer |
|---|---|---|
| 1 | Must the model have a declared count of the entity (RUL-16), or may code make one? | Declared. A target, a label and a unit need a place. Ask the onboarding team to publish one for each rule |
| 2 | May the inner limit be 1,000,000 rows (RUL-27)? It costs memory in the client warehouse, not in our server | Yes, after the check with Cube. Above it the question is refused |
| 3 | "Active customers in the last 3 months" without a trend: refuse, or show it by month? | Refuse with the text that says how to ask. The three possible meanings give different numbers |
| 4 | "Total against target" when targets are per region: refuse, or add the targets when the number can be added? | Refuse in the first set. Later only for additive numbers with a target for every group |
| 5 | A user with row limits and a target on a rule (BEN-31): no comparison at all? | Yes. The partial rule would make a wrong "below target" |
| 6 | A question replaces a fixed filter of the area. Does the rule keep the filter of the model (RUL-3)? | Yes. It is part of what the area means |
| 7 | One query with both labels, "active" and "not active", as a split (RUL-9)? | Later. Two query plans give the same numbers now |
| 8 | Is a value that is exactly on a limit already past it (BEN-15)? | Yes. Onboarding must confirm |
| 9 | How are T-SQL results proved (D.7)? | A SQL Server test container with invented data, never a client warehouse. Until then the release note says "T-SQL: text checked, numbers not checked" |

## D.11 Decisions of the lead on the questions of step 10 (23 December 2026)

- RUL-25: the rule query carries the currency and unit guard of its measure. Several currencies: refused with `mixed_currency`.
- The full text of a refusal leaves the engine in `EngineResult.notice`; the texts RUL-T1 to RUL-T5 leave it in `EngineResult.notes`.
- RUL-16: `rule_count_measure_missing` when a distinct count is asked and the area has no accepted count of the entity; `rule_measure_not_counted` in all other cases.
- RUL-33: "The filters and the rule removed all rows."
- A count total when no entity is kept is 0, not blank.
- D.6: the planner texts for rules and benchmarks enter the prompt only of a model that has a visible rule or benchmark.
- RUL-27: a body with its own WITH is refused in both dialects.
- SHR-4: when the measure of a rule declares no date, the default date of the area is one of the members of the rule.
