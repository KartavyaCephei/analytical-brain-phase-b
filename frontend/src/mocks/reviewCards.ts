/**
 * Review 2 cards (Screen 4 · Check our understanding), realistic for the messy test
 * client database (spec section 21): a misnamed table, personal data in several tables
 * (one a free-text column with phone numbers), every confidence level and status, and
 * 214 auto-approved items. Sample values are already masked. Review 2 has no question
 * cards: the backend answers `answer` with 409 action_not_supported on this review.
 */
import type { Schemas } from "../api/client";

type Card = Schemas["ReviewCard"];
type Section = Schemas["CardSection"];

/** Which set of cards the mock review starts with. */
export const CARD_VARIANTS = ["default", "in-progress", "answered", "empty"] as const;
export type CardsVariant = (typeof CARD_VARIANTS)[number];

export function isCardsVariant(value: string | null): value is CardsVariant {
  return value !== null && (CARD_VARIANTS as readonly string[]).includes(value);
}

let counter = 0;
function nextId(): string {
  counter += 1;
  return `00000000-0000-4000-a000-${counter.toString(16).padStart(12, "0")}`;
}

/** Fixed ids of the cards that need the user (tests use them). */
export const CARD_IDS = {
  fmegLine: "11111111-0000-4000-a000-000000000001",
  channels: "11111111-0000-4000-a000-000000000002",
  tertiaryScans: "11111111-0000-4000-a000-000000000003",
  schemePayouts: "11111111-0000-4000-a000-000000000004",
  coilScan: "11111111-0000-4000-a000-000000000005",
  invoiceDate: "11111111-0000-4000-a000-000000000006",
  mobileNumber: "11111111-0000-4000-a000-000000000007",
  fullName: "11111111-0000-4000-a000-000000000008",
  scanRemarks: "11111111-0000-4000-a000-000000000009",
  retailerType: "11111111-0000-4000-a000-00000000000a",
  pso: "11111111-0000-4000-a000-00000000000b",
} as const;

type CardInput = Partial<Omit<Card, "evidence">> &
  Pick<Card, "section" | "title"> & { evidence?: Partial<Card["evidence"]> };

/** A stable object id for a table, so its columns can point at it (details.table_id). */
export function tableObjectId(technicalName: string): string {
  let hash = 0;
  for (const ch of technicalName) hash = (hash * 33 + ch.charCodeAt(0)) % 0xffffffff;
  return `22222222-0000-4000-b000-${hash.toString(16).padStart(12, "0")}`;
}

function card(input: CardInput): Card {
  const { evidence, ...rest } = input;
  return {
    id: nextId(),
    kind: "confirm",
    technical_name: null,
    proposal: null,
    confidence: "high",
    impact: null,
    options: [],
    status: "auto_approved",
    answered_by: null,
    review: 2,
    object_type: null,
    object_id: null,
    reject_reason: null,
    answer: null,
    answered_at: null,
    edited: false,
    waiting_for: null,
    ...rest,
    evidence: {
      why: [],
      numbers: [],
      samples: [],
      chart: null,
      source: "data",
      details: {},
      ...evidence,
    },
  };
}

const MONTHS = ["Jun 2026", "Jul 2026", "Aug 2026", "Sep 2026", "Oct 2026", "Nov 2026"];

function needsYou(): Card[] {
  return [
    card({
      id: CARD_IDS.fmegLine,
      section: "business",
      title: "FMEG (fans, lights and appliances) is a separate business line",
      proposal:
        "Your sales tables have an “FMEG zone” column. We think FMEG is its own business line, not a sales region.",
      confidence: "medium",
      status: "needs_you",
      impact: {
        text: "Changes how Total Sales is split by business line",
        score: 0.18,
        affects: ["Total Sales", "Sales by Business Line"],
      },
      evidence: {
        why: [
          "4 of 12 zone values start with “FMEG”.",
          "Rows in FMEG zones sell fans and lights, not cables.",
          "Your website lists “Fans, lights and appliances” as a separate range.",
        ],
        numbers: ["18% of primary sales rows have an FMEG zone"],
        samples: ["FMEG North", "FMEG South", "FMEG East", "FMEG West"],
        source: "data",
        details: { column: "dbo.pri_sales19.FMEG_Zone", found_in: ["data", "web"] },
      },
    }),
    card({
      id: CARD_IDS.channels,
      section: "business",
      title: "Sells through distributors to retailers (KC), and electricians (KD) scan products",
      proposal: "Distributors buy from you, sell to retailers, and electricians scan a code on each coil they use.",
      confidence: "medium",
      status: "needs_you",
      impact: { text: null, score: 0.12, affects: ["Tertiary Volume", "Active Electricians"] },
      evidence: {
        why: [
          "Primary sales go to 1,920 distributors; secondary sales go to 128,400 retailers.",
          "Coil scans name an electrician, not a retailer.",
        ],
        numbers: ["4.08 M coil scans in Nov 2026"],
        source: "data",
        details: { tables: ["dbo.pri_sales19", "dbo.sec_sales19", "dbo.sec_kd_scan_tbl"] },
      },
    }),
    card({
      id: CARD_IDS.tertiaryScans,
      section: "tables",
      title: "Tertiary Scans",
      technical_name: "dbo.sec_kd_scan_tbl",
      object_type: "table",
      object_id: tableObjectId("dbo.sec_kd_scan_tbl"),
      proposal: "Coil scans by electricians (KD). One row per scanned coil.",
      confidence: "high",
      status: "needs_you",
      impact: {
        text: "Used for Tertiary Volume: 4.08 M coils in Nov 2026",
        score: 0.9,
        affects: ["Tertiary Volume", "Active Electricians"],
      },
      evidence: {
        why: [
          "Every row has an electrician code (KD) and a coil code.",
          "The name says “sec” (secondary), but no retailer or invoice amount is stored.",
          "Scan times follow working hours on building sites.",
        ],
        numbers: ["24.6 M rows", "98.7% of rows have an electrician code"],
        samples: ["KD-204118", "KD-118204", "KD-990412"],
        chart: {
          type: "bar",
          title: "Coil scans per month",
          labels: MONTHS,
          values: [3.41, 3.52, 3.66, 3.71, 3.85, 4.08],
          unit: "M scans",
          summary: "Coil scans rose 6% in November.",
        },
        source: "data",
        details: {
          misnamed: true,
          name_note: "The name says secondary, but the data is electrician scans, so we've called it Tertiary Scans.",
        },
      },
    }),
    card({
      id: CARD_IDS.schemePayouts,
      section: "tables",
      title: "Dealer Scheme Payouts",
      technical_name: "dbo.dlr_schm_pay_hist",
      object_type: "table",
      object_id: tableObjectId("dbo.dlr_schm_pay_hist"),
      proposal: "Monthly payouts to dealers under sales schemes. One row per dealer, scheme and month.",
      confidence: "medium",
      status: "needs_you",
      impact: { text: "Used for Scheme Payout: ₹4.2 cr in Nov 2026", score: 0.4, affects: ["Scheme Payout"] },
      evidence: {
        why: ["Rows join to the scheme list by scheme code.", "Amounts are paid once a month per dealer."],
        numbers: ["412,880 rows"],
        source: "data",
      },
    }),
    card({
      id: CARD_IDS.coilScan,
      section: "tables",
      title: "Coil Scan",
      technical_name: "dbo.sec_kd_scan_tbl.Coil_Scan",
      object_type: "column",
      proposal: "Number of coils in the scan.",
      confidence: "low",
      status: "needs_you",
      impact: { text: "Changes Tertiary Volume by 3.2% (Nov 2026)", score: 0.032, affects: ["Tertiary Volume"] },
      evidence: {
        why: ["Whole numbers from 1 to 40; most scans are 1 coil.", "Could also be a scan count per visit."],
        numbers: ["91% of rows are 1"],
        samples: ["1", "1", "2", "1", "12"],
        source: "data",
        details: { field_role: "measure", table_id: tableObjectId("dbo.sec_kd_scan_tbl") },
      },
    }),
    card({
      id: CARD_IDS.invoiceDate,
      section: "tables",
      title: "Invoice Date",
      technical_name: "dbo.sec_kd_scan_tbl.Inv_Dt",
      object_type: "column",
      proposal: "Date of the distributor's invoice.",
      confidence: "medium",
      status: "needs_you",
      evidence: {
        why: ["Dates fall 2 to 20 days before the scan date."],
        samples: ["16 Nov 2026", "02 Nov 2026", "28 Oct 2026"],
        source: "data",
        details: { field_role: "time", table_id: tableObjectId("dbo.sec_kd_scan_tbl") },
      },
    }),
    card({
      id: CARD_IDS.mobileNumber,
      section: "privacy",
      title: "Mobile Number (3 tables)",
      technical_name: "dbo.retailer_mst.MobileNo, dbo.kd_member_mst.Mobile, dbo.dist_mst.ContactNo",
      object_type: "column",
      proposal: "Phone numbers of retailers, electricians and distributors.",
      confidence: "high",
      status: "needs_you",
      evidence: {
        why: ["Every value is a 10-digit number starting with 6 to 9."],
        numbers: ["131,240 values"],
        samples: ["98•••••210", "70•••••118", "91•••••404"],
        source: "data",
        details: { looks_like: "Phone number", pii_action: "hide" },
      },
    }),
    card({
      id: CARD_IDS.fullName,
      section: "privacy",
      title: "Full Name",
      technical_name: "dbo.kd_member_mst.MemberName",
      object_type: "column",
      proposal: "Names of electricians in the loyalty programme.",
      confidence: "medium",
      status: "needs_you",
      waiting_for: { invite_id: "5d2b7e1a-3c4f-4a6b-9e8d-1f2a3b4c5d6e", name: "Priya", since: "2026-12-16T10:30:00Z" },
      evidence: {
        why: ["Two or three words per value, matching common first names."],
        samples: ["R••••• K•••", "S•••• P•••••"],
        source: "data",
        details: { looks_like: "Person's name", pii_action: "hide" },
      },
    }),
    card({
      id: CARD_IDS.scanRemarks,
      section: "privacy",
      title: "Scan Remarks",
      technical_name: "dbo.sec_kd_scan_tbl.Remarks",
      object_type: "column",
      proposal: "Free text typed during a scan. Some notes contain phone numbers.",
      confidence: "low",
      status: "needs_you",
      evidence: {
        why: ["Free text, but 12% of rows contain a 10-digit phone number."],
        numbers: ["2.9 M rows with a phone number"],
        samples: ["call me on 98•••••210", "dlr 70•••••118 asked", "coil ok"],
        source: "data",
        details: { looks_like: "Free text with phone numbers", pii_action: "hide" },
      },
    }),
    card({
      id: CARD_IDS.retailerType,
      section: "issues",
      title: "Retailer type is written in different ways",
      proposal: "“Retailer”, “retailer ” and “RETAILER” are counted as different types.",
      confidence: "high",
      status: "needs_you",
      impact: {
        text: "Changes Active Retailers by 4.1% (Nov 2026)",
        score: 0.041,
        affects: [
          "Active Retailers",
          "Retailer Count",
          "Sales per Retailer",
          "Tertiary Volume",
          "Scheme Payout per Retailer",
          "New Retailers",
        ],
      },
      evidence: {
        why: ["3 spellings of the same type.", "Counting them apart splits retailers into 3 groups."],
        numbers: ["5,280 rows use “retailer ” or “RETAILER”"],
        samples: ["Retailer", "retailer ", "RETAILER"],
        chart: {
          type: "bar",
          title: "Rows per spelling",
          labels: ["Capitalised", "Trailing space", "All capitals"],
          values: [123120, 4110, 1170],
          unit: "rows",
          summary: "Most rows use “Retailer”; 4% use another spelling.",
        },
        source: "data",
        details: { column: "dbo.retailer_mst.RetailerType", fix: "Treat them as the same." },
      },
    }),
    card({
      id: CARD_IDS.pso,
      section: "terms",
      title: "PSO",
      proposal: "State sales office",
      confidence: "low",
      status: "needs_you",
      evidence: {
        why: ["Appears next to state names in the targets table.", "We weren't sure; it could also mean “Primary sales order”."],
        source: "data",
        details: { synonyms: ["state office"] },
      },
    }),
  ];
}

const BUSINESS_FACTS: readonly [string, Schemas["Evidence"]["source"], string[]][] = [
  ["Makes and sells wires and cables", "data", ["data", "web"]],
  ["Runs a loyalty programme for electricians", "data", ["data"]],
  ["Business lines: B2C and B2B", "data", ["data"]],
  ["Financial year: April to March", "data", ["data"]],
];

const TERMS: readonly [string, string, string[]][] = [
  ["KD", "Electrician", ["electrician", "loyalty member"]],
  ["KC", "Retailer", ["retailer", "counter"]],
  ["DLR", "Dealer", ["dealer", "distributor"]],
  ["SKU", "Product code", ["item code"]],
  ["MRP", "Maximum retail price", ["list price"]],
  ["FY", "Financial year", ["fiscal year"]],
];

const AUTO_PRIVACY: readonly [string, string, string][] = [
  ["PAN Number", "dbo.dist_mst.PAN_No", "Tax ID"],
  ["Email", "dbo.retailer_mst.Email_Id", "Email address"],
  ["Bank Account Number", "dbo.dist_mst.Bank_AcNo", "Bank account"],
];

const AUTO_ISSUES: readonly [string, string][] = [
  ["Extra spaces in state names", "“Gujarat ” and “Gujarat” are the same state. Fixed automatically."],
  ["Test rows in primary sales", "312 rows with customer “TEST” are left out. Fixed automatically."],
  ["Dates stored as text in returns", "Return dates are read as dates. Fixed automatically."],
  ["Negative quantities in returns", "Returns are stored as negative numbers; totals already allow for this."],
];

type TableSpec = { title: string; name: string; proposal: string; columns: [string, string, string, Schemas["FieldRole"]][] };

/** The selected tables, with their own columns; shared columns fill the rest. */
const TABLES: readonly TableSpec[] = [
  { title: "Tertiary Scans", name: "dbo.sec_kd_scan_tbl", proposal: "", columns: [
    ["Scan Code", "Scan_Cd", "Unique code of each scanned coil", "key"],
    ["Zone Head", "Zone_Head", "Name of the zone head", "dimension"],
    ["Scan Date", "Scan_Dt", "Date of the scan", "time"],
    ["Electrician Code", "KD_Code", "Code of the electrician who scanned", "key"],
  ] },
  { title: "Dealer Scheme Payouts", name: "dbo.dlr_schm_pay_hist", proposal: "", columns: [
    ["Scheme Code", "Schm_Cd", "Code of the sales scheme", "key"],
    ["Payout Amount", "Pay_Amt", "Amount paid to the dealer", "measure"],
    ["Payout Month", "Pay_Month", "Month the payout is for", "time"],
  ] },
  { title: "Primary Sales", name: "dbo.pri_sales19", proposal: "Invoices from you to distributors. One row per invoice line.", columns: [
    ["Invoice Number", "Inv_No", "Number of the invoice", "key"],
    ["Invoice Amount", "Inv_Amt", "Invoice value before tax", "measure"],
    ["FMEG Zone", "FMEG_Zone", "FMEG zone of the sale", "dimension"],
    ["Quantity", "Qty", "Coils or units sold", "measure"],
  ] },
  { title: "Secondary Sales", name: "dbo.sec_sales19", proposal: "Sales from distributors to retailers. One row per invoice line.", columns: [
    ["Retailer Code", "KC_Code", "Code of the retailer", "key"],
    ["Sale Amount", "Sale_Amt", "Sale value before tax", "measure"],
  ] },
  { title: "Retailers", name: "dbo.retailer_mst", proposal: "Every retailer, with type, town and distributor.", columns: [
    ["Retailer Type", "RetailerType", "Type of shop", "dimension"],
    ["Town", "Town_Nm", "Town of the shop", "dimension"],
  ] },
  { title: "Electricians", name: "dbo.kd_member_mst", proposal: "Electricians in the loyalty programme.", columns: [
    ["Joining Date", "Join_Dt", "Date the electrician joined", "time"],
    ["Tier", "Tier_Cd", "Loyalty tier", "dimension"],
  ] },
  { title: "Distributors", name: "dbo.dist_mst", proposal: "Every distributor, with zone and state.", columns: [
    ["Distributor Code", "Dist_Cd", "Code of the distributor", "key"],
  ] },
  { title: "Products", name: "dbo.item_mst", proposal: "Every product, with range, size and MRP.", columns: [
    ["Product Code", "Item_Cd", "SKU of the product", "key"],
    ["MRP", "MRP", "Maximum retail price", "measure"],
    ["Product Range", "Range_Nm", "Range, such as House Wire or FMEG", "dimension"],
  ] },
  { title: "Loyalty Points", name: "dbo.bandhu_points_txn", proposal: "Points earned and redeemed by electricians.", columns: [
    ["Points", "Pts", "Points earned (negative when redeemed)", "measure"],
  ] },
  { title: "Zones", name: "dbo.zone_mst", proposal: "Sales zones and the states in each.", columns: [
    ["Zone Name", "Zone_Nm", "Name of the zone", "dimension"],
  ] },
  { title: "Sales Targets", name: "dbo.tgt_monthly", proposal: "Monthly sales targets per state sales office.", columns: [
    ["Target Amount", "Tgt_Amt", "Target for the month", "measure"],
  ] },
  { title: "Sales Returns", name: "dbo.sales_return19", proposal: "Goods returned by distributors.", columns: [
    ["Return Quantity", "Ret_Qty", "Quantity returned", "measure"],
  ] },
  { title: "Schemes", name: "dbo.schm_mst", proposal: "Sales schemes with their dates and rules.", columns: [
    ["Scheme Start", "Start_Dt", "First day of the scheme", "time"],
  ] },
];

/** Columns most tables have. */
const SHARED_COLUMNS: readonly [string, string, string, Schemas["FieldRole"]][] = [
  ["Created On", "Created_On", "When the row was added", "time"],
  ["Updated On", "Updated_On", "When the row last changed", "time"],
  ["Created By", "Created_By", "Who added the row", "attribute"],
  ["State", "State_Nm", "State", "dimension"],
  ["City", "City_Nm", "City", "dimension"],
  ["Branch Code", "Branch_Cd", "Code of the branch", "key"],
  ["Status", "Status_Flg", "Whether the row is active", "dimension"],
  ["Region", "Region_Nm", "Sales region", "dimension"],
  ["Financial Year", "Fin_Yr", "Financial year, such as FY26-27", "time"],
  ["Month", "Mon_No", "Month number", "time"],
  ["Remarks Code", "Rmk_Cd", "Short code for a remark", "attribute"],
  ["Source System", "Src_Sys", "System the row came from", "attribute"],
  ["Batch Number", "Batch_No", "Load batch", "attribute"],
  ["Sync Date", "Sync_Dt", "When the row was copied in", "time"],
];

const TOTAL_AUTO_COLUMNS = 186;

function autoApproved(): Card[] {
  const cards: Card[] = [];
  for (const [title, source, sources] of BUSINESS_FACTS) {
    cards.push(
      card({
        section: "business",
        title,
        confidence: "high",
        evidence: { why: [`We found this in ${sources.includes("web") ? "your data and on your website" : "your data"}.`], source, details: { found_in: sources } },
      }),
    );
  }
  for (const spec of TABLES.slice(2)) {
    cards.push(
      card({
        section: "tables",
        object_type: "table",
        object_id: tableObjectId(spec.name),
        title: spec.title,
        technical_name: spec.name,
        proposal: spec.proposal,
        evidence: { why: ["The name and the contents agree."] },
      }),
    );
  }
  // Own columns first, then shared columns round-robin until 186 columns.
  const columns: Card[] = [];
  const column = (spec: TableSpec, [title, name, proposal, role]: [string, string, string, Schemas["FieldRole"]]) =>
    card({
      section: "tables",
      object_type: "column",
      title,
      technical_name: `${spec.name}.${name}`,
      proposal: `${proposal}.`,
      evidence: { why: ["The values match the name."], details: { field_role: role, table_id: tableObjectId(spec.name) } },
    });
  for (const spec of TABLES) for (const c of spec.columns) columns.push(column(spec, c));
  let round = 0;
  while (columns.length < TOTAL_AUTO_COLUMNS) {
    for (const spec of TABLES) {
      const shared = SHARED_COLUMNS[round % SHARED_COLUMNS.length];
      if (shared === undefined || columns.length >= TOTAL_AUTO_COLUMNS) break;
      columns.push(column(spec, shared));
    }
    round += 1;
  }
  cards.push(...columns);
  for (const [title, name, looks] of AUTO_PRIVACY) {
    cards.push(
      card({
        section: "privacy",
        object_type: "column",
        title,
        technical_name: name,
        proposal: `${looks} values.`,
        evidence: { why: ["Every value has the shape of this kind of personal data."], samples: ["AB•••••4F"], details: { looks_like: looks, pii_action: "hide" } },
      }),
    );
  }
  for (const [title, proposal] of AUTO_ISSUES) {
    cards.push(card({ section: "issues", title, proposal, evidence: { why: ["Minor problem; it does not change any metric by more than 0.1%."] } }));
  }
  for (const [term, meaning, synonyms] of TERMS) {
    cards.push(card({ section: "terms", title: term, proposal: meaning, evidence: { why: ["Used across table and column names."], details: { synonyms } } }));
  }
  return cards;
}

/** Undo history the mock server keeps: card id -> earlier versions, newest last. */
export type CardHistory = Map<string, Card[]>;

export type ReviewCardsState = { cards: Card[]; history: CardHistory };

const SECTION_WITH_DATA: ReadonlySet<Section> = new Set(["privacy", "issues"]);

/** A fresh copy of the Review 2 cards for a variant. */
export function buildReviewCards(variant: CardsVariant = "default"): ReviewCardsState {
  counter = 0;
  const open = needsYou();
  const auto = autoApproved();
  const history: CardHistory = new Map();
  let cards = [...open, ...auto];

  const answer = (id: string, change: Partial<Card>) => {
    cards = cards.map((c) => {
      if (c.id !== id) return c;
      history.set(id, [structuredClone(c)]);
      return { ...c, answered_at: "2026-12-17T09:00:00Z", answered_by: "3c9e1f5a-7b2d-4e8f-a1c6-5d0b9e2f7a14", ...change };
    });
  };

  if (variant === "in-progress") {
    answer(CARD_IDS.channels, { status: "confirmed" });
    answer(CARD_IDS.tertiaryScans, { status: "confirmed" });
    answer(CARD_IDS.coilScan, { status: "rejected", reject_reason: "wrong_meaning" });
    answer(CARD_IDS.retailerType, { status: "skipped" });
  }
  if (variant === "answered") {
    // 9 confirmed (2 of them changed), 1 not right, 1 left for later.
    answer(CARD_IDS.fmegLine, { status: "confirmed" });
    answer(CARD_IDS.channels, { status: "confirmed" });
    answer(CARD_IDS.tertiaryScans, { status: "confirmed" });
    answer(CARD_IDS.schemePayouts, { status: "confirmed", edited: true, title: "Scheme Payouts" });
    answer(CARD_IDS.coilScan, { status: "rejected", reject_reason: "wrong_meaning" });
    answer(CARD_IDS.invoiceDate, { status: "confirmed", edited: true, proposal: "Date the retailer was invoiced." });
    answer(CARD_IDS.mobileNumber, { status: "confirmed" });
    answer(CARD_IDS.fullName, { status: "confirmed", waiting_for: null });
    answer(CARD_IDS.scanRemarks, { status: "confirmed" });
    answer(CARD_IDS.retailerType, { status: "skipped" });
    answer(CARD_IDS.pso, { status: "confirmed" });
  }
  if (variant === "empty") {
    // Nothing needs the user, and no personal data or data problems were found.
    cards = cards.filter((c) => c.status !== "needs_you" && !SECTION_WITH_DATA.has(c.section));
  }
  return { cards, history };
}
