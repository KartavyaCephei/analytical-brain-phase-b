/**
 * Realistic Review 3 model content for Screen 5 (Confirm your business logic), based on the
 * messy test client database (backend/tests/fixtures/client_db/expected.yaml): metrics
 * (one percentage that never adds up), business rules with their live effect, how the
 * tables connect (one double-counting connection) and one chain of levels.
 */
import type { Schemas } from "../api/client";

type Metric = Schemas["ModelMetric"];
type Rule = Schemas["ModelRule"];
type Join = Schemas["ModelJoin"];
type Hierarchy = Schemas["ModelHierarchy"];
type Driver = Schemas["ModelDriver"];

/** Which model content the mock API answers with ("error": every list fails with 503). */
export type ModelVariant = "default" | "empty" | "error";

export function isModelVariant(value: string | null): value is ModelVariant {
  return value === "default" || value === "empty" || value === "error";
}

/* Datasets (business names of the client's tables). */
export const DATASET = {
  salesOrders: { id: "5d0c1f7e-0001-4a51-9a10-000000000001", name: "Sales Orders" },
  retailers: { id: "5d0c1f7e-0002-4a51-9a10-000000000002", name: "Retailers" },
  salesTeam: { id: "5d0c1f7e-0003-4a51-9a10-000000000003", name: "Sales Team" },
  products: { id: "5d0c1f7e-0004-4a51-9a10-000000000004", name: "Products" },
  scans: { id: "5d0c1f7e-0005-4a51-9a10-000000000005", name: "Tertiary Scans" },
  electricians: { id: "5d0c1f7e-0006-4a51-9a10-000000000006", name: "Electricians" },
  distributors: { id: "5d0c1f7e-0007-4a51-9a10-000000000007", name: "Distributors" },
  targets: { id: "5d0c1f7e-0008-4a51-9a10-000000000008", name: "Region Targets" },
} as const;

const FIELD = {
  netAmount: "f1e1d000-0001-4c3a-8d00-000000000001",
  orderDate: "f1e1d000-0002-4c3a-8d00-000000000002",
  orderStatus: "f1e1d000-0003-4c3a-8d00-000000000003",
  orderId: "f1e1d000-0004-4c3a-8d00-000000000004",
  scanCode: "f1e1d000-0005-4c3a-8d00-000000000005",
  scanDate: "f1e1d000-0006-4c3a-8d00-000000000006",
  garbageFlag: "f1e1d000-0007-4c3a-8d00-000000000007",
  coils: "f1e1d000-0008-4c3a-8d00-000000000008",
  retailerRef: "f1e1d000-0009-4c3a-8d00-000000000009",
  targetAmount: "f1e1d000-0010-4c3a-8d00-000000000010",
  targetMonth: "f1e1d000-0011-4c3a-8d00-000000000011",
  regionName: "f1e1d000-0012-4c3a-8d00-000000000012",
  managerId: "f1e1d000-0013-4c3a-8d00-000000000013",
  repId: "f1e1d000-0014-4c3a-8d00-000000000014",
  segment: "f1e1d000-0015-4c3a-8d00-000000000015",
} as const;

export const RULE_IDS = {
  junkScans: "a11e0000-0001-4b00-9000-000000000001",
  cancelledOrders: "a11e0000-0002-4b00-9000-000000000002",
  activeRetailer: "a11e0000-0003-4b00-9000-000000000003",
  wiresVsCables: "a11e0000-0004-4b00-9000-000000000004",
} as const;

export const METRIC_IDS = {
  salesValue: "3e7c0000-0001-4d00-8000-000000000001",
  confirmedOrders: "3e7c0000-0002-4d00-8000-000000000002",
  tertiaryVolume: "3e7c0000-0003-4d00-8000-000000000003",
  coils: "3e7c0000-0004-4d00-8000-000000000004",
  activeRetailers: "3e7c0000-0005-4d00-8000-000000000005",
  achievement: "3e7c0000-0006-4d00-8000-000000000006",
} as const;

const MONTHS = ["2026-06-01", "2026-07-01", "2026-08-01", "2026-09-01", "2026-10-01", "2026-11-01"];

function trend(values: readonly string[]): Schemas["PeriodValue"][] {
  return MONTHS.map((period, i) => ({ period, value: values[i] ?? null }));
}

function latest(values: readonly string[]): Schemas["PeriodValue"] {
  return { period: MONTHS[MONTHS.length - 1] ?? "2026-11-01", value: values[values.length - 1] ?? null };
}

const SALES = ["1169850.00", "1148100.00", "1151625.00", "1115175.00", "1149225.00", "1106625.00"];
const ORDERS = ["392", "385", "386", "374", "385", "371"];
const SCANS = ["1352", "1371", "1388", "1360", "1402", "1397"];
const COILS = ["2745", "2790", "2811", "2766", "2850", "2837"];
const ACTIVE = ["38", "39", "40", "39", "41", "40"];
const ACHIEVEMENT = ["33.6", "32.4", "31.9", "30.4", "31.0", "30.1"];

function simple(dataset: string, field: string, agg: string, ruleIds: string[], dateField: string) {
  return { version: 1, kind: "simple", dataset_id: dataset, field_id: field, agg, rule_ids: ruleIds, date_field_id: dateField };
}

export const MOCK_METRICS: readonly Metric[] = [
  {
    id: METRIC_IDS.salesValue,
    review_state: "needs_you",
    card_id: null,
    confidence: "medium",
    name: "sales_value",
    display_name: "Primary Sales Value",
    description: "Total invoice amount, excluding cancelled orders.",
    metric_type: "simple",
    expression: simple(DATASET.salesOrders.id, FIELD.netAmount, "sum", [RULE_IDS.cancelledOrders], FIELD.orderDate),
    unit: "₹",
    desired_direction: "increase",
    additivity: "additive",
    rule_ids: [RULE_IDS.cancelledOrders],
    latest: latest(SALES),
    trend: trend(SALES),
  },
  {
    id: METRIC_IDS.confirmedOrders,
    review_state: "confirmed",
    card_id: null,
    confidence: "high",
    name: "confirmed_orders",
    display_name: "Confirmed Orders",
    description: "Count of orders, excluding cancelled orders.",
    metric_type: "simple",
    expression: simple(DATASET.salesOrders.id, FIELD.orderId, "count_distinct", [RULE_IDS.cancelledOrders], FIELD.orderDate),
    unit: "orders",
    desired_direction: "increase",
    additivity: "additive",
    rule_ids: [RULE_IDS.cancelledOrders],
    latest: latest(ORDERS),
    trend: trend(ORDERS),
  },
  {
    id: METRIC_IDS.tertiaryVolume,
    review_state: "confirmed",
    card_id: null,
    confidence: "high",
    name: "tertiary_volume",
    display_name: "Tertiary Volume",
    description: "Count of scanned coils, excluding junk scans.",
    metric_type: "simple",
    expression: simple(DATASET.scans.id, FIELD.scanCode, "count_distinct", [RULE_IDS.junkScans], FIELD.scanDate),
    unit: "scans",
    desired_direction: "increase",
    additivity: "additive",
    rule_ids: [RULE_IDS.junkScans],
    latest: latest(SCANS),
    trend: trend(SCANS),
  },
  {
    id: METRIC_IDS.coils,
    review_state: "auto_approved",
    card_id: null,
    confidence: "high",
    name: "coils_scanned",
    display_name: "Coils Scanned",
    description: "Total coils on scanned labels, excluding junk scans.",
    metric_type: "simple",
    expression: simple(DATASET.scans.id, FIELD.coils, "sum", [RULE_IDS.junkScans], FIELD.scanDate),
    unit: "coils",
    desired_direction: "increase",
    additivity: "additive",
    rule_ids: [RULE_IDS.junkScans],
    latest: latest(COILS),
    trend: trend(COILS),
  },
  {
    id: METRIC_IDS.activeRetailers,
    review_state: "needs_you",
    card_id: null,
    confidence: "low",
    name: "active_retailers",
    display_name: "Active Retailers",
    description: "Retailers with 20 or more scans in the month.",
    metric_type: "simple",
    expression: simple(DATASET.scans.id, FIELD.retailerRef, "count_distinct", [RULE_IDS.junkScans, RULE_IDS.activeRetailer], FIELD.scanDate),
    unit: "retailers",
    desired_direction: "increase",
    additivity: "semi_additive",
    rule_ids: [RULE_IDS.junkScans, RULE_IDS.activeRetailer],
    latest: latest(ACTIVE),
    trend: trend(ACTIVE),
  },
  {
    id: METRIC_IDS.achievement,
    review_state: "confirmed",
    card_id: null,
    confidence: "high",
    name: "achievement_pct",
    display_name: "Achievement %",
    description: "Primary sales value divided by the region target.",
    metric_type: "ratio",
    expression: {
      version: 1,
      kind: "ratio",
      numerator: simple(DATASET.salesOrders.id, FIELD.netAmount, "sum", [RULE_IDS.cancelledOrders], FIELD.orderDate),
      denominator: simple(DATASET.targets.id, FIELD.targetAmount, "sum", [], FIELD.targetMonth),
      unit: "%",
    },
    unit: "%",
    desired_direction: "increase",
    additivity: "non_additive",
    rule_ids: [RULE_IDS.cancelledOrders],
    latest: latest(ACHIEVEMENT),
    trend: trend(ACHIEVEMENT),
  },
];

/** A C5 rule (rule_ast.schema.json) with one condition. */
function ast(dataset: string, ruleType: string, condition: Record<string, string | number>) {
  return { version: 1, dataset_id: dataset, rule_type: ruleType, where: { all: [condition] } };
}

export const MOCK_RULES: readonly Rule[] = [
  {
    id: RULE_IDS.junkScans,
    review_state: "confirmed",
    card_id: null,
    confidence: "high",
    name: "Exclude junk scans",
    description: "Ignore scans where Garbage flag = Y.",
    rule_type: "exclusion",
    dataset_id: DATASET.scans.id,
    time_scope: "none",
    condition: ast(DATASET.scans.id, "exclusion", { field_id: FIELD.garbageFlag, op: "eq", value: "Y" }),
    output: null,
    used_by_metrics: 3,
    effect_pct: 3.02,
  },
  {
    id: RULE_IDS.cancelledOrders,
    review_state: "needs_you",
    card_id: null,
    confidence: "medium",
    name: "Exclude cancelled orders",
    description: "Ignore orders whose status is Cancelled.",
    rule_type: "exclusion",
    dataset_id: DATASET.salesOrders.id,
    time_scope: "none",
    condition: ast(DATASET.salesOrders.id, "exclusion", { field_id: FIELD.orderStatus, op: "eq", value: "CANCELLED" }),
    output: null,
    used_by_metrics: 3,
    effect_pct: 5,
  },
  {
    id: RULE_IDS.activeRetailer,
    review_state: "needs_you",
    card_id: null,
    confidence: "low",
    name: "Active retailer",
    description: "20 or more scans in a month.",
    rule_type: "threshold",
    dataset_id: DATASET.scans.id,
    time_scope: "per_month",
    condition: {
      ...ast(DATASET.scans.id, "threshold", { field_id: FIELD.scanCode, op: "ge", value: 20, agg: "count" }),
      per: "month",
      entity_field_id: FIELD.retailerRef,
      date_field_id: FIELD.scanDate,
    },
    output: { match: "Active", else: "Inactive" },
    used_by_metrics: 1,
    effect_pct: 20,
  },
  {
    id: RULE_IDS.wiresVsCables,
    review_state: "auto_approved",
    card_id: null,
    confidence: "high",
    name: "Wires vs cables",
    description: "Project Wire = Wires, everything else = Cables.",
    rule_type: "classification",
    dataset_id: DATASET.products.id,
    time_scope: null,
    condition: ast(DATASET.products.id, "classification", { field_id: FIELD.segment, op: "eq", value: "Project Wire" }),
    output: { match: "Wires", else: "Cables" },
    used_by_metrics: 0,
    effect_pct: null,
  },
];

function joinField(n:number) {
  const code=String(n).padStart(4,"0");
  return `f1e1d000-${code}-4c3a-8d00-00000000${code}`;
}
let joinSeq = 0;
function join(
  from: { id: string; name: string },
  to: { id: string; name: string },
  keys: [number,number],
  description: string,
  extra: Partial<Join> = {},
): Join {
  joinSeq += 1;
  return {
    id: `c0be0000-${String(joinSeq).padStart(4, "0")}-4e00-9000-${String(joinSeq).padStart(12, "0")}`,
    review_state: "needs_you",
    card_id: null,
    confidence: "high",
    from_field_id: joinField(keys[0]),
    to_field_id: joinField(keys[1]),
    from_columns: [], to_columns: [],
    join_type: "left",
    from_dataset_id: from.id,
    from_name: from.name,
    to_dataset_id: to.id,
    to_name: to.name,
    description,
    cardinality: "many_to_one",
    match_pct: 100,
    fan_out_risk: false,
    ...extra,
  };
}

export const MOCK_JOINS: readonly Join[] = [
  join(DATASET.scans, DATASET.retailers, [9,29], "Each scan belongs to one retailer (matched on retailer ID).", { join_type: "inner", match_pct: 99 }),
  join(DATASET.scans, DATASET.electricians, [24,30], "Each scan was made by one electrician (matched on electrician ID).", {
    review_state: "confirmed",
  }),
  join(DATASET.salesOrders, DATASET.retailers, [20,29], "Each order is for one retailer (matched on retailer code).", {
    review_state: "confirmed",
  }),
  join(DATASET.salesOrders, DATASET.salesTeam, [25,31], "Each order is booked by one sales rep (matched on rep ID)."),
  join(DATASET.salesOrders, DATASET.products, [26,22], "Each order is for one product (matched on product ID).", {
    review_state: "auto_approved",
  }),
  join(DATASET.retailers, DATASET.distributors, [27,32], "Each retailer buys from one distributor (matched on distributor ID).", {
    confidence: "medium",
    match_pct: 96,
  }),
  join(DATASET.salesOrders, DATASET.targets, [28,12], "One sale matches several target rows.", {
    confidence: "medium",
    cardinality: "many_to_many",
    fan_out_risk: true,
  }),
];

export const MOCK_HIERARCHIES: readonly Hierarchy[] = [
  {
    id: "4e7a0000-0001-4f00-8000-000000000001",
    review_state: "needs_you",
    card_id: null,
    confidence: "high",
    name: "Sales team",
    kind: "org",
    levels: [
      { level_no: 1, name: "Zone head", field_id: FIELD.regionName },
      { level_no: 2, name: "Area sales manager", field_id: FIELD.managerId },
      { level_no: 3, name: "Sales executive", field_id: FIELD.repId },
    ],
  },
];

/* "What drives your numbers": one per metric (card_id = the Review 3 card behind it). */
const DIM = {
  zone: { field_id: FIELD.regionName, name: "Zone" },
  manager: { field_id: FIELD.managerId, name: "Area sales manager" },
  rep: { field_id: FIELD.repId, name: "Sales executive" },
  segment: { field_id: FIELD.segment, name: "Product group" },
  retailer: { field_id: FIELD.retailerRef, name: "Retailer" },
} as const;

function dims(...items: [{ field_id: string; name: string }, number][]): Schemas["DriverDimension"][] {
  return items.map(([dim, share]) => ({ ...dim, share }));
}

export const DRIVER_CARD_IDS = {
  salesValue: "d71e0000-0001-4c00-9000-000000000001",
  confirmedOrders: "d71e0000-0002-4c00-9000-000000000002",
  tertiaryVolume: "d71e0000-0003-4c00-9000-000000000003",
  coils: "d71e0000-0004-4c00-9000-000000000004",
  activeRetailers: "d71e0000-0005-4c00-9000-000000000005",
  achievement: "d71e0000-0006-4c00-9000-000000000006",
} as const;

export const MOCK_DRIVERS: readonly Driver[] = [
  {
    id: "d71e0001-0001-4c00-9000-000000000001",
    review_state: "needs_you",
    card_id: DRIVER_CARD_IDS.salesValue,
    confidence: "medium",
    metric_id: METRIC_IDS.salesValue,
    metric_name: "Primary Sales Value",
    // Orders alone do not reconcile with the invoice amount (order value differs a lot).
    made_of: [METRIC_IDS.confirmedOrders, METRIC_IDS.achievement],
    adds_up: false,
    explained_by: dims([DIM.zone, 0.46], [DIM.segment, 0.31], [DIM.manager, 0.12]),
    compared_with: ["target", "historical_baseline"],
    outside_factors: ["Festival dates", "Copper price changes"],
    driver_types: ["formula", "dimension", "external"],
  },
  {
    id: "d71e0001-0002-4c00-9000-000000000002",
    review_state: "confirmed",
    card_id: DRIVER_CARD_IDS.confirmedOrders,
    confidence: "high",
    metric_id: METRIC_IDS.confirmedOrders,
    metric_name: "Confirmed Orders",
    made_of: [],
    adds_up: null,
    explained_by: dims([DIM.rep, 0.38], [DIM.zone, 0.27], [DIM.segment, 0.14]),
    compared_with: ["historical_baseline", "seasonal_baseline"],
    outside_factors: ["Festival dates"],
    driver_types: ["dimension", "external"],
  },
  {
    id: "d71e0001-0003-4c00-9000-000000000003",
    review_state: "needs_you",
    card_id: DRIVER_CARD_IDS.tertiaryVolume,
    confidence: "high",
    metric_id: METRIC_IDS.tertiaryVolume,
    metric_name: "Tertiary Volume",
    made_of: [METRIC_IDS.activeRetailers, METRIC_IDS.coils],
    adds_up: true,
    explained_by: dims([DIM.segment, 0.21], [DIM.zone, 0.52], [DIM.manager, 0.17]),
    compared_with: ["target", "historical_baseline"],
    outside_factors: ["Festival dates", "Monsoon months"],
    driver_types: ["formula", "dimension", "external"],
  },
  {
    id: "d71e0001-0004-4c00-9000-000000000004",
    review_state: "auto_approved",
    card_id: DRIVER_CARD_IDS.coils,
    confidence: "high",
    metric_id: METRIC_IDS.coils,
    metric_name: "Coils Scanned",
    made_of: [METRIC_IDS.tertiaryVolume],
    adds_up: true,
    explained_by: dims([DIM.segment, 0.44], [DIM.retailer, 0.29], [DIM.zone, 0.18]),
    compared_with: ["seasonal_baseline"],
    outside_factors: [],
    driver_types: ["formula", "dimension", "leading"],
  },
  {
    id: "d71e0001-0005-4c00-9000-000000000005",
    review_state: "needs_you",
    card_id: DRIVER_CARD_IDS.activeRetailers,
    confidence: "low",
    metric_id: METRIC_IDS.activeRetailers,
    metric_name: "Active Retailers",
    made_of: [],
    adds_up: null,
    explained_by: dims([DIM.zone, 0.33], [DIM.manager, 0.24], [DIM.rep, 0.2]),
    compared_with: ["peer", "threshold"],
    outside_factors: ["Festival dates", "Loyalty scheme launches"],
    driver_types: ["dimension", "leading", "external"],
  },
  {
    id: "d71e0001-0006-4c00-9000-000000000006",
    review_state: "confirmed",
    card_id: DRIVER_CARD_IDS.achievement,
    confidence: "high",
    metric_id: METRIC_IDS.achievement,
    metric_name: "Achievement %",
    made_of: [METRIC_IDS.salesValue],
    adds_up: null,
    explained_by: dims([DIM.zone, 0.58], [DIM.manager, 0.22], [DIM.rep, 0.09]),
    compared_with: ["target", "peer"],
    outside_factors: [],
    driver_types: ["formula", "dimension"],
  },
];

/** The model lists for a variant ("empty": nothing was built yet). */
export function modelContent(variant: ModelVariant) {
  if (variant !== "default") return { metrics: [], rules: [], joins: [], hierarchies: [], drivers: [] };
  return {
    metrics: MOCK_METRICS,
    rules: MOCK_RULES,
    joins: MOCK_JOINS,
    hierarchies: MOCK_HIERARCHIES,
    drivers: MOCK_DRIVERS,
  };
}
