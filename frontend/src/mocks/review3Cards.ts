/**
 * Review 3 cards (Screen 5 · Confirm your business logic), realistic for the messy test
 * client database (spec section 21): question cards whose options come from real data and
 * show what they produce (always an "Other", "We don't use this" where it makes sense,
 * a suggestion only where the data is clear), and one confirm card for each metric, rule,
 * connection (the double-counting one included) and chain of levels of modelData.ts.
 *
 * A confirm card points at its model item with `object_type` + `object_id` (as the
 * backend's review_items do), so the screen finds it even while the item's `card_id` is
 * null. Its status matches the item's review_state in modelData.ts.
 *
 * Question details the screen reads (all optional): `subject` (short name for the saved
 * line, "Active retailer = 20 or more scans per month"), `other_unit` (after the Other
 * box: "scans"), `count_unit` (what the live Other count counts: "active retailers"),
 * `per` (the default "Per:" choice; no `per` = no Per choice). A confirm card's
 * `editable` lists what PATCH edit may change.
 */
import type { Schemas } from "../api/client";
import { METRIC_IDS, MOCK_DRIVERS, MOCK_HIERARCHIES, MOCK_JOINS, MOCK_METRICS, MOCK_RULES, RULE_IDS } from "./modelData";
import type { CardHistory, CardsVariant, ReviewCardsState } from "./reviewCards";

type Card = Schemas["ReviewCard"];
type Option = Schemas["CardOption"];

/** Fixed ids of the Review 3 cards (tests use them). */
export const R3_CARD_IDS = {
  activeRetailer: "33333333-0000-4000-a000-000000000001",
  saleStatuses: "33333333-0000-4000-a000-000000000002",
  saleDate: "33333333-0000-4000-a000-000000000003",
  junkScans: "33333333-0000-4000-a000-000000000004",
  activeElectrician: "33333333-0000-4000-a000-000000000005",
  returns: "33333333-0000-4000-a000-000000000006",
  newRetailer: "33333333-0000-4000-a000-000000000007",
  fiscalYear: "33333333-0000-4000-a000-000000000008",
  targetCompare: "33333333-0000-4000-a000-000000000009",
  metric: (metricId: string) => `33333333-0001-4000-a000-${metricId.slice(-12)}`,
  rule: (ruleId: string) => `33333333-0002-4000-a000-${ruleId.slice(-12)}`,
  join: (joinId: string) => `33333333-0003-4000-a000-${joinId.slice(-12)}`,
  level: (hierarchyId: string) => `33333333-0004-4000-a000-${hierarchyId.slice(-12)}`,
} as const;

type CardInput = Partial<Omit<Card, "evidence">> &
  Pick<Card, "id" | "section" | "title"> & { evidence?: Partial<Card["evidence"]> };

function card(input: CardInput): Card {
  const { evidence, ...rest } = input;
  return {
    kind: "confirm",
    technical_name: null,
    proposal: null,
    confidence: "high",
    impact: null,
    options: [],
    status: "needs_you",
    answered_by: null,
    review: 3,
    object_type: null,
    object_id: null,
    reject_reason: null,
    answer: null,
    answered_at: null,
    edited: false,
    waiting_for: null,
    ...rest,
    evidence: { why: [], numbers: [], samples: [], chart: null, source: "data", details: {}, ...evidence },
  };
}

function value(id: string, label: string, result: string, suggested = false): Option {
  return { id, label, result, kind: "value", suggested };
}

const OTHER: Option = { id: "other", label: "Other", result: null, kind: "other", suggested: false };

function notUsed(label: string): Option {
  return { id: "not_used", label, result: null, kind: "not_used", suggested: false };
}

type QuestionInput = Omit<CardInput, "section"> & { score: number; affects: string[] };

function question(input: QuestionInput): Card {
  const { score, affects, ...rest } = input;
  return card({
    kind: "question",
    confidence: null,
    impact: { text: null, score, affects },
    ...rest,
    section: "questions",
  });
}

function questions(): Card[] {
  return [
    question({
      id: R3_CARD_IDS.activeRetailer,
      title: "When is a retailer “active”?",
      technical_name: "dbo.secondary_kd_data19.RetailerCode",
      proposal: "Retailers fall into two groups: most scan 1–5 times a month, and about 18% scan 20 or more times.",
      score: 0.42,
      affects: ["Active Retailers", "Retailer Reach", "Scans per Active Retailer", "Active Retailer Share"],
      options: [
        value("1", "1 or more scans", "128,400 active retailers"),
        value("10", "10 or more scans", "52,300 active retailers"),
        value("20", "20 or more scans", "41,230 active retailers", true),
        OTHER,
        notUsed("We don't use “active retailer”"),
      ],
      evidence: {
        why: [
          "Four of your metrics count active retailers, so this choice changes all of them.",
          "Scans per retailer split into two clear groups, with a gap around 20 scans a month.",
        ],
        numbers: ["231,700 retailers scanned at least once in Nov 2026", "18% of them scanned 20 or more times"],
        chart: {
          title: "Retailers by scans in Nov 2026",
          unit: "retailers",
          labels: ["1–4", "5–9", "10–14", "15–19", "20–29", "30+"],
          values: [103300, 46000, 7400, 3700, 29600, 11630],
          markers: [
            { option_id: "1", at: "1–4" },
            { option_id: "10", at: "10–14" },
            { option_id: "20", at: "20–29" },
          ],
          summary: "Most retailers scan 1 to 9 times a month; a second group scans 20 or more times.",
        },
        details: { subject: "Active retailer", other_unit: "scans", count_unit: "active retailers", per: "per_month" },
      },
    }),
    question({
      id: R3_CARD_IDS.saleStatuses,
      title: "Which orders count as a sale?",
      technical_name: "dbo.pri_sales19.OrderStatus",
      proposal: "Your orders have 5 statuses. 5% of orders are Cancelled and 2% are On hold.",
      score: 0.38,
      affects: ["Primary Sales Value", "Confirmed Orders", "Achievement %"],
      options: [
        value("not_cancelled", "Every order except Cancelled", "₹1.11 cr in Nov 2026", true),
        value("invoiced", "Only Invoiced and Delivered orders", "₹1.04 cr in Nov 2026"),
        value("all", "Every order", "₹1.17 cr in Nov 2026"),
        OTHER,
      ],
      evidence: {
        why: ["Cancelled orders are never invoiced: their amounts stay out of your invoices.", "On hold orders are invoiced later most of the time."],
        numbers: ["371 orders in Nov 2026", "19 Cancelled (5%) · 7 On hold (2%)"],
        samples: ["INVOICED", "DELIVERED", "OPEN", "ON HOLD", "CANCELLED"],
        chart: {
          title: "Orders by status in Nov 2026",
          unit: "orders",
          labels: ["Invoiced", "Delivered", "Open", "On hold", "Cancelled"],
          values: [251, 72, 22, 7, 19],
          summary: "Most orders are invoiced; 19 were cancelled.",
        },
        details: { subject: "Sale", other_unit: "status", count_unit: "orders" },
      },
    }),
    question({
      id: R3_CARD_IDS.saleDate,
      title: "Which date decides the month of a sale?",
      technical_name: "dbo.pri_sales19.InvoiceDate",
      proposal: "Orders have an order date, an invoice date and a dispatch date. They fall in different months for 1 order in 8.",
      score: 0.31,
      affects: ["Primary Sales Value", "Confirmed Orders", "Achievement %"],
      options: [
        value("invoice_date", "Invoice date", "₹1.11 cr in Nov 2026"),
        value("order_date", "Order date", "₹1.19 cr in Nov 2026"),
        value("dispatch_date", "Dispatch date", "₹1.08 cr in Nov 2026"),
        OTHER,
      ],
      evidence: {
        why: ["Month-end orders are often invoiced in the next month.", "Your targets are set per month, so the date changes Achievement %."],
        numbers: ["12% of orders are invoiced in a later month than they were placed"],
        details: { subject: "Month of a sale", other_unit: "date column" },
      },
    }),
    question({
      id: R3_CARD_IDS.junkScans,
      title: "Which scans are junk?",
      technical_name: "dbo.secondary_kd_data19.Garbage_Flag",
      proposal: "3.2% of scans have Garbage flag = Y, and 0.4% have it blank.",
      score: 0.27,
      affects: ["Tertiary Volume", "Coils Scanned", "Active Retailers"],
      options: [
        value("flag_y", "Garbage flag = Y", "Excludes 3.2% of scans", true),
        value("flag_y_or_blank", "Garbage flag = Y or blank", "Excludes 3.6% of scans"),
        OTHER,
        notUsed("We keep every scan"),
      ],
      evidence: {
        why: ["Scans with Garbage flag = Y repeat a code that was already scanned.", "Blank flags come from the old app and look like normal scans."],
        numbers: ["3.2% of scans have Garbage flag = Y", "0.4% have it blank"],
        samples: ["Y", "N", "(blank)"],
        details: { subject: "Junk scan", other_unit: "flag value", count_unit: "scans" },
      },
    }),
    question({
      id: R3_CARD_IDS.activeElectrician,
      title: "When is an electrician “active”?",
      technical_name: "dbo.secondary_kd_data19.ElectricianId",
      proposal: "Half of your electricians scan once or twice a month; a quarter scan 10 or more times.",
      score: 0.22,
      affects: ["Active Electricians", "Scans per Active Electrician"],
      options: [
        value("1", "1 or more scans", "18,420 active electricians"),
        value("5", "5 or more scans", "9,870 active electricians"),
        value("10", "10 or more scans", "4,610 active electricians"),
        OTHER,
        notUsed("We don't use “active electrician”"),
      ],
      evidence: {
        why: ["Two of your metrics count active electricians.", "There is no clear gap in scans per electrician, so we can't suggest one."],
        numbers: ["18,420 electricians scanned at least once in Nov 2026"],
        chart: {
          title: "Electricians by scans in Nov 2026",
          unit: "electricians",
          labels: ["1–2", "3–4", "5–9", "10–19", "20+"],
          values: [9210, 3340, 1260, 2950, 1660],
          summary: "Half of the electricians scan once or twice a month.",
        },
        details: { subject: "Active electrician", other_unit: "scans", count_unit: "active electricians", per: "per_month" },
      },
    }),
    question({
      id: R3_CARD_IDS.returns,
      title: "Should returns reduce your sales?",
      technical_name: "dbo.pri_sales19.ReturnQty",
      proposal: "1.4% of order lines have a returned quantity.",
      score: 0.16,
      affects: ["Primary Sales Value", "Achievement %"],
      options: [
        value("subtract", "Yes, subtract returns", "₹1.09 cr in Nov 2026", true),
        value("separate", "No, show returns separately", "₹1.11 cr in Nov 2026"),
        OTHER,
        notUsed("We don't record returns"),
      ],
      evidence: {
        why: ["Returned quantities are stored on the same order line.", "Your finance reports show sales after returns."],
        numbers: ["1.4% of order lines have a returned quantity", "₹1.6 lakh returned in Nov 2026"],
        source: "data",
        details: { subject: "Returns", count_unit: "order lines" },
      },
    }),
    question({
      id: R3_CARD_IDS.newRetailer,
      title: "When is a retailer “new”?",
      technical_name: "dbo.secondary_kd_data19.ScanDate",
      proposal: "We can tell when each retailer scanned for the first time.",
      score: 0.11,
      affects: ["New Retailers"],
      options: [
        value("30", "First scan in the last 30 days", "2,140 new retailers"),
        value("90", "First scan in the last 90 days", "6,880 new retailers"),
        OTHER,
        notUsed("We don't track new retailers"),
      ],
      evidence: {
        why: ["One metric counts new retailers."],
        numbers: ["2,140 retailers scanned for the first time in Nov 2026"],
        details: { subject: "New retailer", other_unit: "days", count_unit: "new retailers" },
      },
    }),
    question({
      id: R3_CARD_IDS.fiscalYear,
      title: "When does your financial year start?",
      proposal: "Your targets restart every April, and your website mentions “FY26-27”.",
      score: 0.08,
      affects: ["Achievement %", "Primary Sales Value"],
      options: [
        value("april", "April", "Q3 FY26-27 is Oct–Dec 2026", true),
        value("january", "January", "Q4 2026 is Oct–Dec 2026"),
        OTHER,
      ],
      evidence: {
        why: ["Region targets start again every April.", "Your website talks about FY26-27."],
        numbers: ["12 of 12 target years start in April"],
        source: "web",
        details: { subject: "Financial year start", other_unit: "month", found_in: ["data", "web"] },
      },
    }),
    question({
      id: R3_CARD_IDS.targetCompare,
      title: "Which target do you compare sales with?",
      technical_name: "dbo.region_targets.TargetAmount",
      proposal: "You have monthly targets per region and a yearly target per zone.",
      score: 0.05,
      affects: ["Achievement %"],
      options: [
        value("monthly_region", "Monthly region target", "Achievement 30.1% in Nov 2026"),
        value("yearly_zone", "Yearly zone target, split by month", "Achievement 34.8% in Nov 2026"),
        OTHER,
        notUsed("We don't compare with targets"),
      ],
      evidence: {
        why: ["Achievement % divides sales by a target; you have two kinds of target."],
        numbers: ["36 regions have monthly targets", "6 zones have yearly targets"],
        details: { subject: "Target", other_unit: "target" },
      },
    }),
  ];
}

/** One confirm card per model item, with the item's status and confidence. */
function modelCards(): Card[] {
  const metricImpact: Partial<Record<string, string>> = {
    [METRIC_IDS.salesValue]: "We used the net amount after discount, without tax.",
    [METRIC_IDS.activeRetailers]: "Depends on your answer about active retailers.",
  };
  const metrics = MOCK_METRICS.map((m) =>
    card({
      id: R3_CARD_IDS.metric(m.id),
      section: "metrics",
      title: m.display_name ?? m.name,
      technical_name: m.name,
      proposal: m.description,
      confidence: m.confidence,
      status: m.review_state,
      object_type: "metric",
      object_id: m.id,
      impact: { text: null, score: m.review_state === "needs_you" ? 0.2 : 0.05, affects: [m.display_name ?? m.name] },
      evidence: {
        why: [metricImpact[m.id] ?? "Built from the tables and rules you confirmed."],
      },
    }),
  );
  const rules = MOCK_RULES.map((r) =>
    card({
      id: R3_CARD_IDS.rule(r.id),
      section: "rules",
      title: r.name,
      proposal: r.description,
      confidence: r.confidence,
      status: r.review_state,
      object_type: "business_rule",
      object_id: r.id,
      impact: { text: null, score: r.id === RULE_IDS.cancelledOrders ? 0.15 : 0.05, affects: [] },
    }),
  );
  const joins = MOCK_JOINS.map((j) =>
    card({
      id: R3_CARD_IDS.join(j.id),
      section: "joins",
      title: `${j.from_name} → ${j.to_name}`,
      proposal: j.description,
      confidence: j.confidence,
      status: j.review_state,
      object_type: "relationship",
      object_id: j.id,
      impact: { text: j.fan_out_risk ? "Totals would be counted twice" : null, score: j.fan_out_risk ? 0.3 : 0.04, affects: [] },
    }),
  );
  const levels = MOCK_HIERARCHIES.map((h) =>
    card({
      id: R3_CARD_IDS.level(h.id),
      section: "levels",
      title: h.name,
      proposal: [...h.levels].sort((a, b) => a.level_no - b.level_no).map((l) => l.name).join(" → "),
      confidence: h.confidence,
      status: h.review_state,
      object_type: "hierarchy",
      object_id: h.id,
      impact: { text: null, score: 0.06, affects: [] },
      evidence: { details: { editable: ["title", "proposal"] } },
    }),
  );
  // Drivers carry their card id (card_id) in modelData.ts; "Change" sends a note as proposal.
  const drivers = MOCK_DRIVERS.flatMap((d) =>
    d.card_id === null
      ? []
      : [
          card({
            id: d.card_id,
            section: "drivers",
            title: d.metric_name,
            proposal: null,
            confidence: d.confidence,
            status: d.review_state,
            object_type: "driver",
            object_id: d.id,
            impact: { text: null, score: 0.03, affects: [d.metric_name] },
            evidence: { details: { editable: ["proposal"] } },
          }),
        ],
  );
  return [...metrics, ...rules, ...joins, ...levels, ...drivers];
}

const USER = "3c9e1f5a-7b2d-4e8f-a1c6-5d0b9e2f7a14";
const JOIN = (n: number) => MOCK_JOINS[n]?.id ?? "";
const LEVEL = MOCK_HIERARCHIES[0]?.id ?? "";

/** A fresh copy of the Review 3 cards for a variant (`?cards=` in mock mode). */
export function buildReview3Cards(variant: CardsVariant = "default"): ReviewCardsState {
  let cards = [...questions(), ...modelCards()];
  const history: CardHistory = new Map();

  const answer = (id: string, change: Partial<Card>) => {
    cards = cards.map((c) => {
      if (c.id !== id) return c;
      history.set(id, [...(history.get(id) ?? []), structuredClone(c)]);
      return { ...c, answered_at: "2026-12-17T09:00:00Z", answered_by: USER, ...change };
    });
  };
  const pick = (id: string, optionId: string, extra: Partial<Schemas["CardAnswer"]> = {}) => {
    answer(id, { status: "confirmed", answer: { option_id: optionId, other_value: null, per: null, ...extra } });
  };

  // Items that were already confirmed carry their earlier version, so Undo works on them.
  for (const c of cards) {
    if (c.kind === "confirm" && c.status === "confirmed") {
      history.set(c.id, [{ ...structuredClone(c), status: "needs_you" }]);
    }
  }

  if (variant === "in-progress") {
    pick(R3_CARD_IDS.activeRetailer, "20", { per: "per_month" });
    pick(R3_CARD_IDS.saleStatuses, "not_cancelled");
    pick(R3_CARD_IDS.junkScans, "other", { other_value: "Y or D" });
    answer(R3_CARD_IDS.saleDate, { status: "skipped" });
    answer(R3_CARD_IDS.join(JOIN(0)), { status: "confirmed" });
  }
  if (variant === "answered") {
    pick(R3_CARD_IDS.activeRetailer, "20", { per: "per_month" });
    pick(R3_CARD_IDS.saleStatuses, "not_cancelled");
    pick(R3_CARD_IDS.saleDate, "invoice_date");
    pick(R3_CARD_IDS.junkScans, "flag_y");
    pick(R3_CARD_IDS.activeElectrician, "5", { per: "per_month" });
    pick(R3_CARD_IDS.returns, "subtract");
    pick(R3_CARD_IDS.newRetailer, "not_used");
    pick(R3_CARD_IDS.fiscalYear, "april");
    pick(R3_CARD_IDS.targetCompare, "monthly_region");
    for (const c of cards) {
      if (c.kind === "confirm" && c.status === "needs_you") answer(c.id, { status: "confirmed" });
    }
    answer(R3_CARD_IDS.rule(RULE_IDS.cancelledOrders), { status: "rejected", reject_reason: "wrong_meaning" });
    answer(R3_CARD_IDS.level(LEVEL), {
      status: "confirmed",
      edited: true,
      proposal: "Zone head → ASM → Sales executive",
    });
  }
  if (variant === "empty") {
    // No questions, and nothing else needs the user.
    cards = cards
      .filter((c) => c.kind !== "question")
      .map((c) => (c.status === "needs_you" ? { ...c, status: "auto_approved" as const } : c));
  }
  return { cards, history };
}
