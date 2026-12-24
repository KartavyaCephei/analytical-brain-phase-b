/** Made-up sales of a made-up company. Every total and change here is calculated from the rows. */
import { bars, card, change, euro, kpi, num, reply, rowsData, table, total, trend, visual, type Card, type Reply, type Row } from "./make";

export const sales: Row[] = [["North", 412000], ["South", 318000], ["East", 205000], ["West", 265000]];
export const salesBefore: Row[] = [["North", 430000], ["South", 340000], ["East", 215000], ["West", 265000]];
export const orders: Row[] = [["North", 5100], ["South", 3900], ["East", 2600], ["West", 3400]];
const ordersBefore = 15625;
const months: Row[] = [
  ["June", 1140000], ["July", 1180000], ["August", 1165000], ["September", 1210000],
  ["October", total(salesBefore)], ["November", total(sales)],
];
const targets: Row[] = [["North", 390000], ["South", 340000], ["East", 200000], ["West", 220000]];
const now = total(sales);
const before = total(salesBefore);
const scope = "Net sales · All regions · 1–30 November 2026";
const definition = { name: "Net sales", text: "The value of sold items after discounts, minus the value of returned items. Tax is not included." };

const salesTable = (more = {}) =>
  table("Net sales by region", rowsData(["Region", "Net sales"], sales), {
    grand_total: { "m.value": now },
    grand_total_text: { "m.value": euro(now) },
    ...more,
  });

export const november = (part: Partial<Card> = {}): Card =>
  card({
    question_span: "Net sales",
    scope_line: scope,
    scope_chips: ["Net sales", "All regions", "November 2026"],
    headline: `Net sales were ${euro(now)} in November.`,
    charts: [bars("Net sales by region", sales)],
    definitions: [definition],
    follow_ups: ["Same for the previous period", "Only North"],
    ...part,
  });

/** The normal answer, with each part that a data answer can have. */
export function fullAnswer(): Reply {
  const compare = {
    columns: ["d.name", "m.value__baseline", "m.value", "diff:m.value"],
    column_labels: { "d.name": "Region", "m.value__baseline": "October", "m.value": "November", "diff:m.value": "Change" },
    rows: sales.map(([n, v], i) => [n, salesBefore[i]?.[1] ?? null, v, (v ?? 0) - (salesBefore[i]?.[1] ?? 0)]),
    text: sales.map(([n, v], i) => [n, euro(salesBefore[i]?.[1] ?? 0), euro(v ?? 0), change(v ?? 0, salesBefore[i]?.[1] ?? 1)]),
    tone: sales.map(([, v], i) => [null, null, null, (v ?? 0) < (salesBefore[i]?.[1] ?? 0) ? ("worse" as const) : ("neutral" as const)]),
  };
  const byRegion = bars("Net sales by region", sales);
  const donut = visual(
    "donut",
    "Share of net sales by region",
    { ...rowsData(["Region", "Net sales"], sales), share_text: sales.map(([, v]) => ((100 * (v ?? 0)) / now).toFixed(1) + "%") },
    { dimension: "d.name" },
  );
  const twoPeriods = {
    columns: ["bucket", "m.value__baseline", "m.value"],
    column_labels: { bucket: "Week", "m.value__baseline": "October", "m.value": "November" },
    rows: [["Week 1", 300000, 290000], ["Week 2", 320000, 285000], ["Week 3", 310000, 315000], ["Week 4", 320000, 310000]],
    text: [
      ["Week 1", "€300,000", "€290,000"], ["Week 2", "€320,000", "€285,000"],
      ["Week 3", "€310,000", "€315,000"], ["Week 4", "€320,000", "€310,000"],
    ],
  };
  return reply([
    november({
      headline: `Net sales fell ${change(now, before).replace("−", "")} to ${euro(now)} in November.`,
      narrative: `North, South and East were lower than in October. West stayed at ${euro(265000)}.`,
      kpi_cards: [
        kpi("Net sales", euro(now), now, { subtitle: "1–30 November 2026" }),
        kpi("October", euro(before), before, { subtitle: "1–31 October 2026" }),
        kpi("Change", change(now, before), -4, { subtitle: "against October" }, "worse"),
      ],
      charts: [
        visual("line", "Net sales by week", twoPeriods, {
          series: ["m.value", "m.value__baseline"],
          axis_ticks: { value: [280000, 300000, 320000].map((value) => ({ value, text: euro(value) })) },
        }),
        { ...byRegion, alternatives: [donut] },
      ],
      tables: [table("November against October", compare)],
      notes: [`${euro(9000)} of sales has no region.`],
    }),
  ]);
}

const several = () =>
  reply(
    [
      november({ kpi_cards: [kpi("Net sales", euro(now), now, { subtitle: `${change(now, before)} from October (${euro(before)})` })] }),
      card({
        question_span: "Number of orders",
        headline: `There were ${num(total(orders))} orders.`,
        kpi_cards: [kpi("Orders", num(total(orders)), total(orders), { subtitle: `${change(total(orders), ordersBefore)} from October (${num(ordersBefore)})` })],
        charts: [bars("Orders by region", orders, num)],
      }),
      card({
        question_span: "A forecast for next month",
        route: "not_covered",
        status: "not_covered",
        message: "I cannot forecast future values. I can only report what is already in your data.",
        offered_alternative: "Show net sales of the last six months",
      }),
    ],
    {
      turn_summary: `In November, net sales were ${euro(now)} and there were ${num(total(orders))} orders.`,
      overflow_clauses: ["“Units by product range”: too many parts in one message. Ask it on its own."],
    },
  );

const people: [string, number, number][] = [["A*** K***", 14, 8420], ["A*** K***", 9, 6150], ["M*** R***", 11, 5900], ["S*** T***", 8, 4730], ["J*** P***", 6, 3310]];

const back = () =>
  card({
    route: "clarify",
    status: "clarify",
    clarify_question: "Which sales number do you mean?",
    clarify_state_id: "state-1",
    clarify_options: ["Net sales (after returns)", "Gross sales (before returns)", "Units sold"].map((label) => ({ label, ir_patch: {} })),
  });

/** What the mock server answers in each of the 21 cases (section 8). */
export const cases: { id: string; no: number; title: string; turns: { question: string; reply: () => Reply; verdict?: "correct" | "wrong" }[] }[] = [
  { id: "question-back", no: 1, title: "Question back to you", turns: [{ question: "Show sales for North last month", reply: () => reply([back()]) }] },
  {
    id: "cannot-answer", no: 2, title: "Cannot answer",
    turns: [{
      question: "What will sales be next March?",
      reply: () => reply([card({
        route: "not_covered", status: "not_covered",
        message: "I cannot forecast future values. I can only report what is already in your data.",
        offered_alternative: "Show net sales of the last six months",
      })]),
    }],
  },
  {
    id: "no-data", no: 3, title: "No data found",
    turns: [{
      question: "Net sales for West on 29 November 2026",
      reply: () => reply([card({
        status: "empty",
        message: "No data found for West on 29 November 2026. This does not mean that the value is zero.",
        follow_ups: ["Show all of November for West"],
      })]),
    }],
  },
  {
    id: "partial", no: 4, title: "Only a part found",
    turns: [{
      question: "Net sales and store visitors by region for November",
      reply: () => reply([november({
        status: "partial", partial: true,
        message: "Found: net sales by region. Not found: store visitors. There is no visitor data for November 2026.",
      })]),
    }],
  },
  {
    id: "error", no: 5, title: "Error",
    turns: [{ question: "How were net sales in November?", reply: () => reply([card({ status: "error", message: "The data could not be read." })], { trace_id: "T-4821" }) }],
  },
  {
    id: "no-access", no: 6, title: "No access",
    turns: [{ question: "Show margin by store", reply: () => reply([card({ status: "policy_denied", message: "I cannot answer this with your access. If you need it, ask your administrator." })]) }],
  },
  {
    id: "several-answers", no: 7, title: "Several answers",
    turns: [{ question: "For November: net sales, number of orders, a forecast for next month, and units by product range", reply: several }],
  },
  {
    id: "text-left-out", no: 8, title: "Text left out",
    turns: [{
      question: "How were net sales in November?",
      reply: () => reply([november({
        headline: null,
        narrative_notice: "The text was left out because a number did not match. The numbers, the chart and the table come from your data and are shown.",
        kpi_cards: [kpi("Net sales", euro(now), now, { subtitle: "1–30 November 2026" })],
        tables: [salesTable()],
      })]),
    }],
  },
  {
    id: "notes", no: 9, title: "Notes on the answer",
    turns: [{
      question: "Net sales by region this month",
      reply: () => reply([november({
        scope_line: "Net sales · 1–20 December 2026",
        scope_chips: ["Net sales", "All regions", "1–20 December 2026"],
        headline: `Net sales are ${euro(610000)} so far in December.`,
        charts: [
          bars("Net sales by region", [["North", 268000], ["South", 201000], ["East", 132000], ["No region", 9000], ["West", null]]),
          trend("Net sales by month", [...months.slice(3), ["December", 610000]], [600000, 900000, 1200000, 1500000], euro, { partial_buckets: ["December"] }),
        ],
        notes: [
          "December is not finished. The values cover 1–20 December.",
          `${euro(9000)} of sales has no region. It is shown as “No region”.`,
          "12 rows have a blank amount. They are not counted.",
          "West has no value for this period. This is not the same as zero.",
        ],
      })]),
    }],
  },
  {
    id: "old-data", no: 10, title: "Old data warning",
    turns: [{
      question: "How were net sales in November?",
      reply: () => reply([november({ stale_text: "The newest data is from 30 November 2026, 23 days ago. It is usually updated every day. Newer sales are not in this answer." })]),
    }],
  },
  {
    id: "feedback", no: 11, title: "Correct or wrong",
    turns: [
      { question: "How were net sales in November?", reply: () => reply([november()]) },
      { question: "How many orders were there in November?", reply: () => reply([card({ scope_line: "Orders · November 2026", headline: `There were ${num(total(orders))} orders.` })]) },
    ],
  },
  { id: "blocks", no: 12, title: "One block loading or failed", turns: [] },
  {
    id: "no-number", no: 13, title: "Answers without a number",
    turns: [
      { question: "What does net sales mean?", reply: () => reply([card({ route: "explain", headline: "Net sales", narrative: definition.text, how_made: null })]) },
      {
        question: "Which regions are there?",
        reply: () => reply([card({
          route: "distinct_values", headline: "Regions (4)", how_made: null,
          tables: [table("Regions", { columns: ["d.name"], column_labels: { "d.name": "Region" }, rows: sales.map(([n]) => [n]), text: sales.map(([n]) => [n]) })],
        })]),
      },
      {
        question: "What can I ask about?",
        reply: () => reply([card({
          route: "catalog_overview", headline: "You can ask about", how_made: null,
          narrative: "Numbers: net sales, orders, units sold, active customers.\nSplit by: region, city, store, product range, month.",
          follow_ups: ["Net sales by region in November", "Orders by region in November"],
        })]),
      },
      { question: "Thank you", reply: () => reply([card({ route: "acknowledge", narrative: "You are welcome. Ask another question about your data when you are ready.", how_made: null })]) },
    ],
  },
  {
    id: "data-problem", no: 14, title: "Data problem",
    turns: [
      {
        question: "Net sales by region for November",
        reply: () => reply([november({
          warnings: [{ severity: "critical", title: "Data problem (serious): the total may be too low", text: "Sales of East are missing for 3–5 November 2026. This is not repaired yet." }],
          charts: [], tables: [salesTable()],
        })]),
      },
      {
        question: "How many orders were there in November?",
        reply: () => reply([card({
          scope_line: "Orders · November 2026", headline: `There were ${num(total(orders))} orders.`,
          data_problems: [{ severity: "warning", text: "Part of the data behind this answer has a known problem." }],
        })]),
      },
    ],
  },
  {
    id: "target", no: 15, title: "Better or worse than target",
    turns: [
      {
        question: "Are net sales on target in November?",
        reply: () => reply([november({
          charts: [],
          benchmark: {
            status: "compared", name: "Monthly sales target 2026", tone: "better",
            words: "Better than target. For net sales, higher is better.",
            target_text: euro(total(targets)), difference_text: "+" + euro(now - total(targets)), change_text: change(now, total(targets)),
            rows: sales.map(([n, v], i) => ({
              Region: n, "Net sales": euro(v ?? 0), Target: euro(targets[i]?.[1] ?? 0),
              Result: (v ?? 0) >= (targets[i]?.[1] ?? 0) ? "Better than target" : "Worse than target",
              tone: (v ?? 0) >= (targets[i]?.[1] ?? 0) ? "better" : "worse",
            })),
          },
        })]),
      },
      {
        question: "What was the return rate in November?",
        reply: () => reply([card({
          scope_line: "Return rate · November 2026", headline: "The return rate was 3.8%.",
          benchmark: { status: "compared", name: "Return rate limit 2026", tone: "worse", words: "Worse than target. For the return rate, lower is better.", target_text: "3.0% or lower", difference_text: "+0.8 points" },
        })]),
      },
    ],
  },
  {
    id: "no-target", no: 16, title: "No matching target",
    turns: [{
      question: "Orders by region in November. Are they on target?",
      reply: () => reply([card({
        scope_line: "Orders · November 2026", headline: `There were ${num(total(orders))} orders.`,
        benchmark: { status: "no_match", words: "There is no approved target for orders for this period and these regions. No better or worse is shown." },
        charts: [bars("Orders by region", orders, num)],
      })]),
    }],
  },
  {
    id: "rules", no: 17, title: "Business rules in words",
    turns: [{
      question: "How many active customers did we have in November?",
      reply: () => reply([card({
        scope_line: "Active customers · November 2026", headline: `There were ${num(2340)} active customers.`,
        rules: ["A customer is active with at least 1 order in the month.", "Cancelled orders are not counted.", "Test accounts are left out."],
      })]),
    }],
  },
  {
    id: "masked", no: 18, title: "Masked values",
    turns: [{
      question: "Top 5 customers by net sales in November",
      reply: () => reply([card({
        scope_line: "Net sales · November 2026", headline: "Top 5 customers",
        tables: [table("Customers", {
          columns: ["row", "d.name", "m.orders", "m.value"],
          column_labels: { row: "Row", "d.name": "Customer", "m.orders": "Orders", "m.value": "Net sales" },
          rows: people.map(([n, o, v], i) => [i + 1, n, o, v]),
          text: people.map(([n, o, v], i) => [String(i + 1), n, num(o), euro(v)]),
        })],
        notes: ["Names are masked. Each row is one person. Two rows with the same masked name are two different people."],
      })]),
    }],
  },
  {
    id: "small-groups", no: 19, title: "Small groups",
    turns: [{
      question: "How many customers returned an item in November, by region?",
      reply: () => reply([card({
        scope_line: "Customers with a return · November 2026", headline: "Customers with a return, by region",
        tables: [table("Customers with a return", rowsData(["Region", "Customers"], [["North", 42], ["South", 31], ["East", null], ["West", 18]], num, "fewer than 5"))],
        notes: ["A group with fewer than 5 people is shown as “fewer than 5”. No total is shown, so that the hidden value stays hidden."],
      })]),
    }],
  },
  {
    id: "level-down", no: 20, title: "One level down",
    turns: [{
      question: "Net sales by region for November",
      reply: () => reply([november({
        level: {
          label: "Showing regions.",
          down: { label: "One level down", question: "Net sales by city for November" },
          values: sales.map(([n]) => ({ label: n, question: `Net sales by city in ${n} for November` })),
        },
      })]),
    }],
  },
  {
    id: "notice", no: 21, title: "Dated notice",
    turns: [{
      question: "How were net sales in November?",
      reply: () => reply([november({ notices: [{ title: "New delivery partner started", period_text: "10–12 November 2026", text: "In this period: New delivery partner started, 10 to 12 November 2026." }] })]),
    }],
  },
];

/** The mock server knows a few words; every other question gets the full answer. */
export function answerTo(question: string): Reply {
  const known = cases.flatMap((c) => c.turns).find((t) => t.question === question && !question.startsWith("How were"));
  if (known) return known.reply();
  if (/six months|over time/i.test(question))
    return reply([november({ scope_line: "Net sales · June to November 2026", headline: "Net sales by month", charts: [trend("Net sales by month", months, [1100000, 1150000, 1200000, 1250000])] })]);
  if (/city|cities/i.test(question))
    return reply([november({ headline: "Net sales in North, by city", scope_line: "Net sales · North · November 2026", charts: [bars("Net sales by city", [["Harbour", 180000], ["Hillside", 132000], ["Riverton", 100000]], euro, "City")] })]);
  if (/orders/i.test(question)) return reply([card({ headline: `There were ${num(total(orders))} orders.`, scope_line: "Orders · November 2026", charts: [bars("Orders by region", orders, num)] })]);
  return fullAnswer();
}

export const clarified = (label: string): Reply =>
  reply([
    card(
      /gross/i.test(label)
        ? { headline: `Gross sales for North were ${euro(431500)} in November.` }
        : /units/i.test(label)
          ? { headline: `North sold ${num(12400)} units in November.` }
          : { headline: `Net sales for North were ${euro(412000)} in November.`, scope_line: "North · 1–30 November 2026" },
    ),
  ]);
