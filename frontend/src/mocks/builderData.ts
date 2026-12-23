/**
 * Mock data for the rule and metric builders (B3.5, B3.6): the tables and columns they
 * pick from (GET /model/datasets) and generated rows, so previews count real-looking
 * records and change when a value changes. Based on the messy test client database
 * (backend/tests/fixtures/client_db/expected.yaml): a date, an entity id, a Y/N flag, a
 * status, an amount, a percentage that never adds up and personal data.
 *
 * Field ids match the ones used by the Screen 5 model data (modelData.ts), so the mock
 * rules and metrics there can be opened in the builders.
 */
import type { Schemas } from "../api/client";
import { DATASET } from "./modelData";

type Field = Schemas["ModelDatasetField"];
type Dataset = Schemas["ModelDataset"];
export type Cell = string | number | boolean | null;
export type Row = Record<string, Cell>;

/* The same ids as modelData.ts (its FIELD map is private to that file). */
export const BUILDER_FIELD = {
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
  segment: "f1e1d000-0015-4c3a-8d00-000000000015",
  dataSource: "f1e1d000-0016-4c3a-8d00-000000000016",
  verified: "f1e1d000-0017-4c3a-8d00-000000000017",
  electricianPhone: "f1e1d000-0018-4c3a-8d00-000000000018",
  discountPct: "f1e1d000-0019-4c3a-8d00-000000000019",
  retailerCode: "f1e1d000-0020-4c3a-8d00-000000000020",
  customerMobile: "f1e1d000-0021-4c3a-8d00-000000000021",
  productId: "f1e1d000-0022-4c3a-8d00-000000000022",
  productGroup: "f1e1d000-0023-4c3a-8d00-000000000023",
} as const;

const F = BUILDER_FIELD;

/** The physical column behind a field (GET /catalog/columns/{id}/values takes this id). */
function columnId(fieldId: string): string {
  return `c0c0${fieldId.slice(4)}`;
}

function field(
  id: string,
  name: string,
  technical: string,
  builderType: Field["builder_type"],
  role: Field["field_role"],
  extra: Partial<Field> = {},
): Field {
  return {
    id,
    column_id: columnId(id),
    name,
    technical_name: technical,
    builder_type: builderType,
    field_role: role,
    additivity: null,
    personal_data: false,
    ...extra,
  };
}

function keyField(n:number, name:string) {
  const code=String(n).padStart(4,"0");
  return field(`f1e1d000-${code}-4c3a-8d00-00000000${code}`,name,name.replaceAll(" ","_"),"text","key");
}

export const BUILDER_DATASETS: readonly Dataset[] = [
  {
    id: DATASET.scans.id,
    name: DATASET.scans.name,
    technical_name: "dbo.secondary_kd_data19",
    description: "Coil labels scanned by electricians at retailers.",
    grain: "One row per scanned coil label",
    fields: [
      field(F.scanCode, "Scan Code", "QR_CODE", "text", "key"),
      field(F.scanDate, "Scan Date", "SCAN_DT", "date", "time"),
      keyField(24,"Electrician ID"),
      field(F.retailerRef, "Retailer", "RET_CODE", "text", "key"),
      field(F.garbageFlag, "Garbage Flag", "GARBAGE_FLG", "text", "attribute"),
      field(F.dataSource, "Data Source", "SRC_TYPE", "text", "dimension"),
      field(F.coils, "Coils", "QTY", "number", "measure", { additivity: "additive" }),
      field(F.verified, "Verified", "IS_VERIFIED", "boolean", "attribute"),
      field(F.electricianPhone, "Electrician Phone", "ELEC_MOB", "text", "attribute", { personal_data: true }),
    ],
  },
  {
    id: DATASET.salesOrders.id,
    name: DATASET.salesOrders.name,
    technical_name: "dbo.pri_sales19",
    description: "Invoices to retailers.",
    grain: "One row per invoice line",
    fields: [
      field(F.orderId, "Order ID", "INV_NO", "text", "key"),
      field(F.orderDate, "Order Date", "INV_DT", "date", "time"),
      field(F.orderStatus, "Order Status", "STATUS", "text", "dimension"),
      field(F.netAmount, "Net Amount", "NET_AMT", "number", "measure", { additivity: "additive" }),
      field(F.discountPct, "Discount %", "DISC_PCT", "number", "measure", { additivity: "non_additive" }),
      keyField(25,"Rep ID"), keyField(26,"Product reference"), keyField(28,"Region code"),
      field(F.retailerCode, "Retailer Code", "CUST_CODE", "text", "key"),
      field(F.customerMobile, "Customer Mobile", "CUST_MOB", "text", "attribute", { personal_data: true }),
    ],
  },
  {
    id: DATASET.targets.id,
    name: DATASET.targets.name,
    technical_name: "dbo.zone_target_2019",
    description: "Monthly sales targets per region.",
    grain: "One row per region and month",
    fields: [
      field(F.regionName, "Region", "ZONE", "text", "dimension"),
      field(F.targetMonth, "Target Month", "TGT_MONTH", "date", "time"),
      field(F.targetAmount, "Target Amount", "TGT_AMT", "number", "measure", { additivity: "additive" }),
    ],
  },
  {
    id: DATASET.products.id,
    name: DATASET.products.name,
    technical_name: "dbo.item_master",
    description: "Products sold, with their segment.",
    grain: "One row per product",
    fields: [
      field(F.productId, "Product ID", "ITEM_CODE", "text", "key"),
      field(F.segment, "Segment", "SEGMENT", "text", "dimension"),
      field(F.productGroup, "Product Group", "ITEM_GROUP", "text", "dimension"),
    ],
  },
  ...[DATASET.retailers,DATASET.electricians,DATASET.salesTeam,DATASET.distributors].map((d,i)=>({
    ...d,technical_name:d.name,description:d.name,grain:"One record per ID",
    fields:[keyField(29+i,["Retailer ID","Electrician ID","Rep ID","Distributor ID"][i]??"ID"),...(i===0?[keyField(27,"Distributor ID")]:[])]
  })),
];

/* ------------------------------------------------------------------ generated rows */

/** A small seeded random generator, so every run sees the same rows. */
function seeded(seed: number): () => number {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** The six complete months the previews cover (oldest first). */
export const PREVIEW_MONTHS = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"] as const;
/** "Today" for "in the last N days". */
export const MOCK_TODAY = "2026-12-01";

function pick<T>(random: () => number, weighted: readonly (readonly [T, number])[]): T {
  const total = weighted.reduce((sum, [, w]) => sum + w, 0);
  let r = random() * total;
  for (const [value, w] of weighted) {
    r -= w;
    if (r <= 0) return value;
  }
  const last = weighted[weighted.length - 1];
  if (last === undefined) throw new Error("pick needs options");
  return last[0];
}

function day(random: () => number): string {
  const month = PREVIEW_MONTHS[Math.floor(random() * PREVIEW_MONTHS.length)] ?? "2026-11";
  return `${month}-${String(1 + Math.floor(random() * 28)).padStart(2, "0")}`;
}

function phone(random: () => number): string {
  return `9${String(Math.floor(random() * 1e9)).padStart(9, "0")}`;
}

function scanRows(): Row[] {
  const random = seeded(19);
  return Array.from({ length: 4800 }, (_, i) => ({
    [F.scanCode]: `QR${String(100000 + i)}`,
    [F.scanDate]: day(random),
    // A few busy retailers and a long tail: "20 or more scans in a month" splits them.
    [F.retailerRef]: `R${String(1 + Math.floor(60 * random() ** 2)).padStart(3, "0")}`,
    [F.garbageFlag]: random() < 0.03 ? "Y" : "N",
    [F.dataSource]: pick(random, [["transaction", 70], ["manual", 20], ["import", 9], [null, 1]]),
    [F.coils]: 1 + Math.floor(random() * 4),
    [F.verified]: random() < 0.8,
    [F.electricianPhone]: random() < 0.95 ? phone(random) : null,
  }));
}

function orderRows(): Row[] {
  const random = seeded(7);
  return Array.from({ length: 2200 }, (_, i) => ({
    [F.orderId]: `INV${String(500000 + i)}`,
    [F.orderDate]: day(random),
    [F.orderStatus]: pick(random, [["CONFIRMED", 80], ["PENDING", 10], ["CANCELLED", 5], ["RETURNED", 5]]),
    [F.netAmount]: Math.round(500 + random() * 4500),
    [F.discountPct]: Math.round(random() * 200) / 10,
    [F.retailerCode]: `C${String(1 + Math.floor(80 * random())).padStart(4, "0")}`,
    [F.customerMobile]: phone(random),
  }));
}

function targetRows(): Row[] {
  const regions = ["North", "South", "East", "West", "Central"];
  return PREVIEW_MONTHS.flatMap((month, m) =>
    regions.map((region, r) => ({
      [F.regionName]: region,
      [F.targetMonth]: `${month}-01`,
      [F.targetAmount]: 700000 + 40000 * r + 15000 * m,
    })),
  );
}

function productRows(): Row[] {
  const random = seeded(3);
  return Array.from({ length: 40 }, (_, i) => ({
    [F.productId]: `ITM${String(1000 + i)}`,
    [F.segment]: pick(random, [["Project Wire", 4], ["House Wire", 3], ["Cables", 2], ["Flexible", 1]]),
    [F.productGroup]: pick(random, [["Wires", 2], ["Cables", 1], ["Accessories", 1]]),
  }));
}

let cache: Map<string, Row[]> | null = null;

/** The rows of a dataset (generated once). */
export function datasetRows(datasetId: string): Row[] {
  cache ??= new Map([
    [DATASET.scans.id, scanRows()],
    [DATASET.salesOrders.id, orderRows()],
    [DATASET.targets.id, targetRows()],
    [DATASET.products.id, productRows()],
  ]);
  return cache.get(datasetId) ?? [];
}

/** The dataset and field behind a physical column id, if any. */
export function findColumn(id: string): { dataset: Dataset; field: Field } | null {
  for (const dataset of BUILDER_DATASETS) {
    const found = dataset.fields.find((f) => f.column_id === id);
    if (found !== undefined) return { dataset, field: found };
  }
  return null;
}

export function findField(fieldId: string): Field | null {
  for (const dataset of BUILDER_DATASETS) {
    const found = dataset.fields.find((f) => f.id === fieldId);
    if (found !== undefined) return found;
  }
  return null;
}

/** "98•••••210": personal values never leave the mock unmasked. */
export function maskValue(value: string): string {
  return value.length <= 5 ? "•••••" : `${value.slice(0, 2)}•••••${value.slice(-3)}`;
}

/** The exact text the metric builder and the API use for "Total" on a percentage. */
export const NON_ADDITIVE_TOTAL =
  "This column is already a percentage, so it can't be totalled. Build it from its parts instead.";
