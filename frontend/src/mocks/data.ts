/**
 * Realistic mock data for building and testing screens without the backend
 * (Onboarding_Screens_Spec.md section 21). Shapes come from the generated API types,
 * so a contract change breaks these mocks at compile time.
 */
import type { Schemas } from "../api/client";

export type Stage = Schemas["OnboardingStage"];

/** Which answer the read-only check gives (switch with ?scenario=... in mock mode). */
export const SCENARIOS = [
  "ok",
  "write-access",
  "unreachable",
  "wrong-login",
  "no-tables",
  "check-unavailable",
  // Fabric (B6.3): sign-in with the service principal timed out.
  "login-timeout",
  "save-fails",
  // Sign-in (B1.7): nobody is signed in; tokens expire after 30 s; sign-in is not set up.
  "signed-out",
  "session-expired",
  "auth-unavailable",
] as const;
export type Scenario = (typeof SCENARIOS)[number];

export const MOCK_TENANT_ID = "6f1c2d9e-4b7a-4e21-9c55-0a8d3e7b1f42";
export const MOCK_RUN_ID = "b0e7a4c1-93d2-4f6e-8a15-7c2b9e0d4f68";
export const MOCK_EGRESS_IPS = ["20.204.118.10", "20.204.118.11"];
export const MOCK_TABLE_COUNT = 146;

export function isScenario(value: string | null): value is Scenario {
  return value !== null && (SCENARIOS as readonly string[]).includes(value);
}

/* ------------------------------------------------------------------ Sign-in (B1.7) */

export type Role = Schemas["UserRole"];
export const ROLES: readonly Role[] = [
  "admin",
  "data_owner",
  "business_reviewer",
  "viewer",
];

export function isRole(value: string | null): value is Role {
  return value !== null && (ROLES as readonly string[]).includes(value);
}

/** The account that can sign in with email and password in mock mode. */
export const MOCK_EMAIL = "alex@example.com";
export const MOCK_PASSWORD = "correct-horse-battery";
export const MOCK_USER_ID = "3c9e1f5a-7b2d-4e8f-a1c6-5d0b9e2f7a14";
/** The user the backend's local "stub" mode returns from GET /me without a token. */
export const MOCK_DEV_EMAIL = "dev@localhost.test";
export const MOCK_DEV_USER_ID = "00000000-0000-4000-8000-000000000001";
/** The one invite link that works in mock mode (/invite/<token>); it works once. */
export const MOCK_INVITE_TOKEN = "mock-invite-7Kq2vX9pL4";
export const MOCK_INVITED_EMAIL = "sam@example.com";
export const MOCK_INVITED_USER_ID = "8a4d2c6e-1f3b-4a5d-9e7c-2b6f0d8a3c51";
/** How long a token lasts in the "session-expired" scenario. */
export const MOCK_SHORT_SESSION_MS = 30_000;

export function mockMe(
  userId: string,
  email: string,
  role: Role,
): Schemas["Me"] {
  return { user_id: userId, tenant_id: MOCK_TENANT_ID, email, role };
}

export function mockStatus(stage: Stage): Schemas["OnboardingStatus"] {
  const scanning = stage === "review_1";
  return {
    stage,
    run_id: stage === "company" || stage === "connection" ? null : MOCK_RUN_ID,
    working: false,
    steps: [
      {
        step: "scan_tables",
        state: scanning ? "done" : "pending",
        done: null,
        total: null,
        failed: 0,
      },
    ],
    findings: {
      personal_data_columns: 0,
      data_problems: 0,
      misnamed_tables: 0,
    },
    eta_seconds: null,
    review: scanning ? 1 : null,
    needs_you: scanning ? MOCK_TABLE_COUNT : 0,
    auto_approved: 0,
    last_event_seq: scanning ? 4 : 0,
  };
}

const passed = (name: Schemas["CheckName"]): Schemas["CheckOutcome"] => ({
  name,
  passed: true,
  details: {},
});
const failed = (name: Schemas["CheckName"]): Schemas["CheckOutcome"] => ({
  name,
  passed: false,
  details: {},
});

/** What POST /connections/{id}/test returns in each scenario (A1.4's checklist). */
export function mockReport(scenario: Scenario): Schemas["ReadOnlyReport"] {
  const allPassed = [
    passed("reachable"),
    passed("login"),
    passed("no_write_privileges"),
    passed("no_ddl"),
    passed("not_superuser"),
    passed("timeout_applied"),
  ];
  switch (scenario) {
    case "write-access":
      return {
        read_only: false,
        checks: [
          passed("reachable"),
          passed("login"),
          failed("no_write_privileges"),
          passed("no_ddl"),
          passed("not_superuser"),
          passed("timeout_applied"),
        ],
        privileges_found: ["INSERT", "UPDATE", "DELETE"],
        tables_visible: MOCK_TABLE_COUNT,
      };
    case "unreachable":
      return {
        read_only: false,
        checks: [failed("reachable")],
        privileges_found: [],
        tables_visible: 0,
      };
    case "wrong-login":
      return {
        read_only: false,
        checks: [passed("reachable"), failed("login")],
        privileges_found: [],
        tables_visible: 0,
      };
    case "no-tables":
      return {
        read_only: true,
        checks: allPassed,
        privileges_found: [],
        tables_visible: 0,
      };
    case "ok":
    case "check-unavailable":
    case "login-timeout":
    case "save-fails":
    case "signed-out":
    case "session-expired":
    case "auth-unavailable":
      return {
        read_only: true,
        checks: allPassed,
        privileges_found: [],
        tables_visible: MOCK_TABLE_COUNT,
      };
  }
}

/** The bodies POST /connections received (tests check what the screen sent; secrets stay out of Connection). */
export const mockConnectionBodies: Schemas["NewConnection"][] = [];

export function mockConnection(
  id: string,
  body: Schemas["NewConnection"],
  verified: boolean,
): Schemas["Connection"] {
  return {
    id,
    tenant_id: MOCK_TENANT_ID,
    name: body.name,
    engine: body.engine,
    host: body.host ?? null,
    port: body.port ?? null,
    database_name: body.database_name ?? null,
    user_name: body.user_name ?? null,
    read_only_verified: verified,
    last_check_at: null,
    limits: {
      statement_timeout_s: 60,
      max_rows: 10_000,
      max_parallel: 3,
      max_estimated_rows: null,
      max_estimated_cost: null,
      on_estimate_over: "warn",
    },
  };
}

export function errorBody(
  code: string,
  message: string,
  details: Record<string, unknown> | null = null,
) {
  return { error: { code, message, details, request_id: "mock-request" } };
}

/* ------------------------------------------------------------------ Screen 3 catalog */

/**
 * A large, messy client database for Screen 3: 146 tables, 74 recommended, every triage
 * class (backup, duplicate, test, staging, temp, empty, log), long names, one table with
 * 128 columns and personal data in several tables. Based on the fixture client database
 * (backend/tests/fixtures/client_db/expected.yaml), scaled up.
 */

type TriageClass = Schemas["TriageClass"];

export type MockTable = Omit<Schemas["CatalogTable"], "group" | "selected"> & {
  /** The business-area group key ("copies" for backups and test copies). */
  area: string;
};

export const COPIES_GROUP = {
  key: "copies",
  label: "Backups and test copies",
} as const;

/** Business-area groups in the order the screen lists them. */
export const AREA_GROUPS = [
  { key: "sales", label: "Sales", schema: "sales" },
  { key: "marketing", label: "Marketing and loyalty", schema: "loyalty" },
  { key: "finance", label: "Finance", schema: "finance" },
  { key: "supply", label: "Inventory and supply chain", schema: "supply" },
  { key: "people", label: "People and HR", schema: "hr" },
  { key: "product", label: "Product catalogue", schema: "dbo" },
] as const;

export const WIDE_TABLE =
  "dealer_scheme_performance_monthly_snapshot_with_regional_breakdowns_fy2026";
export const WIDE_TABLE_COLUMNS = 128;

/** name, rows, days since last change (null = unknown), why. */
type Row = readonly [string, number | null, number | null, string];
type Extra = {
  triage?: TriageClass;
  copyOf?: string;
  schema?: string;
  view?: boolean;
};

const REC: Record<string, readonly Row[]> = {
  sales: [
    ["pri_sales19", 967_030, 2, "Main sales data"],
    ["secondary_kd_data19", 4_072_398, 1, "Electrician scans"],
    ["sales_orders", 2_400, 1, "Sales orders, one row per order"],
    ["sales_order_lines", 9_812, 1, "Order lines; used by sales_orders"],
    ["retailers", 200, 3, "Lists your retailers"],
    ["distributors", 10, 12, "Lists your distributors"],
    ["sales_reps", 24, 20, "Your sales team"],
    ["region_targets", 48, 30, "Monthly targets by region"],
    ["B2B_pri_sales19", 1_181_746, 2, "Business-to-business sales"],
    ["sales_returns", 31_204, 4, "Returned goods"],
    ["credit_notes", 8_420, 4, "Credit notes issued to customers"],
    ["dealer_master", 3_512, 9, "Lists your dealers"],
    ["dealer_scheme_payouts", 64_118, 6, "Scheme payouts to dealers"],
    ["zone_master", 6, 60, "Sales zones; used by other sales tables"],
    ["territory_mapping", 412, 45, "Which rep covers which area"],
    ["price_list", 2_960, 7, "Current selling prices"],
    ["discount_slabs", 84, 25, "Discount rules by order size"],
    ["sales_targets_monthly", 1_152, 15, "Targets by rep and month"],
    ["beat_plans", 18_640, 3, "Planned retailer visits"],
    ["order_dispatch", 22_930, 1, "Dispatches against orders"],
    ["invoice_header", 191_404, 1, "Invoices, one row per invoice"],
    ["invoice_lines", 1_204_877, 1, "Invoice lines with products and amounts"],
    ["primary_sales_daily", 52_310, 1, "Daily sales to distributors"],
    [
      "secondary_sales_monthly",
      88_402,
      5,
      "Monthly sales from distributors to retailers",
    ],
    [
      "distributor_stock_claims",
      7_716,
      8,
      "Stock claims raised by distributors",
    ],
    [WIDE_TABLE, 14_880, 6, "Scheme results by dealer and region"],
  ],
  marketing: [
    [
      "sec_kd_scan_tbl",
      8_640,
      1,
      "Coil scans by electricians (name suggests sales; contents say scans)",
    ],
    ["electricians", 300, 2, "Lists your electricians"],
    [
      "retailer_loyalty_points_ledger_including_reversals_and_manual_adjustments",
      412_906,
      1,
      "Loyalty points earned and spent",
    ],
    ["reward_redemptions", 23_408, 2, "Rewards claimed by members"],
    ["campaign_master", 142, 14, "Your marketing campaigns"],
    ["campaign_responses", 61_230, 3, "Responses to campaigns"],
    ["scheme_master", 96, 21, "Loyalty schemes"],
    ["scheme_enrolments", 18_204, 4, "Who joined which scheme"],
    ["event_master", 13_785, 10, "Events and meets"],
    ["event_attendance", 40_112, 10, "Who attended which event"],
    ["influencer_meets", 1_830, 18, "Meets with key electricians"],
    ["gift_catalogue", 312, 40, "Gifts members can redeem"],
    ["sms_campaign_log", 902_114, 1, "Messages sent for campaigns"],
    ["qr_code_batches", 5_120, 9, "QR codes printed on packs"],
  ],
  finance: [
    ["gl_entries", 2_408_117, 1, "General ledger entries"],
    ["ar_ledger", 310_442, 1, "What customers owe you"],
    ["ap_ledger", 120_904, 1, "What you owe suppliers"],
    ["payment_receipts", 98_330, 1, "Payments received"],
    ["cost_centres", 64, 90, "Cost centres; used by the ledger"],
    ["budget_plan_fy26", 4_608, 30, "Budget for this year"],
    ["tax_invoices", 191_220, 1, "Tax invoices"],
    ["bank_reconciliation", 44_906, 2, "Bank statement matching"],
    ["credit_limits", 3_512, 12, "Credit limits by dealer"],
  ],
  supply: [
    ["warehouse_stock", 61_420, 1, "Stock on hand by warehouse"],
    ["stock_movements", 1_840_311, 1, "Every stock in and out"],
    ["purchase_orders", 12_408, 2, "Orders to suppliers"],
    ["purchase_order_lines", 58_102, 2, "Purchase order lines"],
    ["goods_receipts", 11_904, 2, "Goods received from suppliers"],
    ["suppliers", 186, 30, "Lists your suppliers"],
    ["plant_production_daily", 9_310, 1, "Daily production by plant"],
    ["dispatch_plan", 4_112, 1, "Planned dispatches"],
    ["transporters", 41, 60, "Transport companies"],
    ["freight_invoices", 20_840, 3, "Freight bills"],
    ["batch_master", 30_118, 2, "Production batches"],
    ["stock_transfer_notes", 8_802, 2, "Stock moved between warehouses"],
  ],
  people: [
    ["employees", 1_208, 5, "Your employees"],
    ["employee_attendance", 402_118, 1, "Daily attendance"],
    ["payroll_monthly", 14_496, 17, "Monthly pay"],
    ["leave_requests", 9_844, 2, "Leave taken"],
    ["sales_team_hierarchy", 24, 20, "Who reports to whom in sales"],
  ],
  product: [
    ["products", 20, 9, "Lists your products"],
    ["product_categories", 14, 120, "Product groups; used by products"],
    ["sku_master", 2_960, 7, "Every product variant (SKU)"],
    ["product_price_history", 18_204, 7, "Price changes over time"],
    ["brand_master", 9, 200, "Your brands"],
    ["pack_sizes", 36, 150, "Pack sizes and units"],
    ["product_specs", 2_960, 30, "Product technical details"],
    ["uom_conversions", 48, 200, "Unit conversions (coils, metres, boxes)"],
  ],
};

const NOT_REC: Record<string, readonly (readonly [...Row, Extra?])[]> = {
  sales: [
    ["exec_view_prefs", 3, null, "Too small to be useful"],
    ["sales_forecast_2019_unused", 0, 700, "Empty table", { triage: "empty" }],
  ],
  marketing: [
    ["event_master_old_2019", 1_204, 410, "Not updated for over a year"],
    ["loyalty_tier_rules_draft", 2, 95, "Too small to be useful"],
    ["app_push_tokens", 88_204, 1, "System data, not business data"],
    ["campaign_clicks_raw", 0, 200, "Empty table", { triage: "empty" }],
    ["survey_responses_2018", 640, 900, "Not updated for over a year"],
  ],
  finance: [
    ["fx_rates_manual", 12, 60, "Too small to be useful"],
    ["finance_export_tmp", 0, 35, "Empty table", { triage: "empty" }],
    ["audit_adjustments_2017", 218, 1_300, "Not updated for over a year"],
    ["gl_mapping_draft", 4, 80, "Too small to be useful"],
    ["petty_cash_old", 1_920, 800, "Not updated for over a year"],
  ],
  supply: [
    ["stock_count_sheet_2019", 4_310, 600, "Not updated for over a year"],
    [
      "wms_sync_queue",
      120_402,
      1,
      "Activity log, not business data",
      { triage: "log" },
    ],
    ["inventory_ageing_tmp", 0, 10, "Empty table", { triage: "empty" }],
    ["bin_locations", 8, 300, "Too small to be useful"],
    ["supplier_ratings_draft", 5, 140, "Too small to be useful"],
    ["scrap_register_old", 702, 500, "Not updated for over a year"],
  ],
  people: [
    ["hr_policies_docs", 41, 70, "Documents, not data"],
    ["recruitment_pipeline_2018", 310, 1_000, "Not updated for over a year"],
    ["training_feedback_raw", 0, 40, "Empty table", { triage: "empty" }],
    ["employee_photos", 1_190, 5, "Files, not data"],
    ["org_chart_draft", 6, 100, "Too small to be useful"],
    ["exit_interviews_old", 84, 650, "Not updated for over a year"],
  ],
  product: [
    ["product_images", 2_960, 30, "Files, not data"],
    ["legacy_item_codes", 4_120, 1_100, "Not updated for over a year"],
    ["product_tags_tmp", 0, 12, "Empty table", { triage: "empty" }],
    ["color_codes", 7, 400, "Too small to be useful"],
  ],
  other: [
    [
      "app_audit_log",
      500,
      1,
      "Activity log, not business data",
      { triage: "log", schema: "admin" },
    ],
    [
      "user_sessions",
      204_118,
      1,
      "Activity log, not business data",
      { triage: "log", schema: "admin" },
    ],
    [
      "api_request_log",
      3_120_448,
      1,
      "Activity log, not business data",
      { triage: "log", schema: "admin" },
    ],
    [
      "etl_job_runs",
      18_204,
      1,
      "Data-load history, not business data",
      { triage: "log", schema: "admin" },
    ],
    [
      "sync_status",
      42,
      1,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "schema_migrations",
      118,
      30,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "app_users",
      64,
      9,
      "App accounts, not business data",
      { schema: "admin" },
    ],
    [
      "app_settings",
      31,
      60,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "feature_flags",
      18,
      20,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "notification_queue",
      2_904,
      1,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "email_outbox",
      40_118,
      1,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "error_log",
      9_310,
      1,
      "Activity log, not business data",
      { triage: "log", schema: "admin" },
    ],
    ["report_cache", 1_204, 1, "Saved copies of reports", { schema: "admin" }],
    [
      "dashboard_layouts",
      22,
      45,
      "System data, not business data",
      { schema: "admin" },
    ],
    [
      "tmp_import_errors",
      0,
      null,
      "Empty table",
      { triage: "empty", schema: "admin" },
    ],
    ["cron_locks", 3, 1, "Too small to be useful", { schema: "admin" }],
  ],
  copies: [
    [
      "sales_orders_bkp",
      1_800,
      95,
      "Backup of sales_orders",
      { triage: "backup", copyOf: "sales_orders", schema: "archive" },
    ],
    [
      "B2B_pri_sales19_bkp",
      1_181_746,
      92,
      "Backup of B2B_pri_sales19",
      { triage: "backup", copyOf: "B2B_pri_sales19", schema: "archive" },
    ],
    [
      "pri_sales19_bkp_2024",
      912_008,
      380,
      "Backup of pri_sales19",
      { triage: "backup", copyOf: "pri_sales19", schema: "archive" },
    ],
    [
      "retailers_bkp",
      198,
      60,
      "Backup of retailers",
      { triage: "backup", copyOf: "retailers", schema: "archive" },
    ],
    [
      "dealer_master_backup_mar",
      3_490,
      270,
      "Backup of dealer_master",
      { triage: "backup", copyOf: "dealer_master", schema: "archive" },
    ],
    [
      "gl_entries_bkp",
      2_201_904,
      45,
      "Backup of gl_entries",
      { triage: "backup", copyOf: "gl_entries", schema: "archive" },
    ],
    [
      "warehouse_stock_bkp_2025",
      58_118,
      300,
      "Backup of warehouse_stock",
      { triage: "backup", copyOf: "warehouse_stock", schema: "archive" },
    ],
    [
      "employees_bkp",
      1_150,
      150,
      "Backup of employees",
      { triage: "backup", copyOf: "employees", schema: "archive" },
    ],
    [
      "products_bkp",
      20,
      200,
      "Backup of products",
      { triage: "backup", copyOf: "products", schema: "archive" },
    ],
    [
      "invoice_header_bkp_old",
      150_402,
      500,
      "Backup of invoice_header",
      { triage: "backup", copyOf: "invoice_header", schema: "archive" },
    ],
    [
      "sales_orders_v2",
      2_400,
      1,
      "Same rows as sales_orders, plus one column",
      { triage: "duplicate", copyOf: "sales_orders", schema: "sales" },
    ],
    [
      "pri_sales19_copy",
      967_030,
      3,
      "Same rows as pri_sales19",
      { triage: "duplicate", copyOf: "pri_sales19", schema: "sales" },
    ],
    [
      "retailers_new",
      200,
      6,
      "Same rows as retailers",
      { triage: "duplicate", copyOf: "retailers", schema: "sales" },
    ],
    [
      "scheme_master_v2",
      96,
      21,
      "Same rows as scheme_master",
      { triage: "duplicate", copyOf: "scheme_master", schema: "loyalty" },
    ],
    [
      "payroll_monthly_copy",
      14_496,
      17,
      "Same rows as payroll_monthly",
      { triage: "duplicate", copyOf: "payroll_monthly", schema: "hr" },
    ],
    [
      "sku_master_dup",
      2_960,
      7,
      "Same rows as sku_master",
      { triage: "duplicate", copyOf: "sku_master", schema: "dbo" },
    ],
    [
      "event_master_testing",
      13_785,
      60,
      "Test copy",
      { triage: "test", copyOf: "event_master", schema: "loyalty" },
    ],
    [
      "sales_orders_test",
      240,
      40,
      "Test copy",
      { triage: "test", copyOf: "sales_orders", schema: "sales" },
    ],
    [
      "test_retailers",
      25,
      80,
      "Test copy",
      { triage: "test", copyOf: "retailers", schema: "sales" },
    ],
    [
      "uat_invoice_header",
      1_204,
      33,
      "Test copy",
      { triage: "test", copyOf: "invoice_header", schema: "sales" },
    ],
    [
      "demo_campaigns",
      12,
      120,
      "Test copy",
      { triage: "test", schema: "loyalty" },
    ],
    [
      "qa_stock_snapshot",
      610,
      75,
      "Test copy",
      { triage: "test", schema: "supply" },
    ],
    [
      "stg_sales_load",
      100,
      1,
      "Staging table for data loads",
      { triage: "staging", schema: "staging" },
    ],
    [
      "stg_inventory_feed",
      4_208,
      1,
      "Staging table for data loads",
      { triage: "staging", schema: "staging" },
    ],
    [
      "stg_payroll_import",
      1_208,
      17,
      "Staging table for data loads",
      { triage: "staging", schema: "staging" },
    ],
    [
      "tmp_sales_recalc",
      9_120,
      14,
      "Temporary table",
      { triage: "temp", schema: "staging" },
    ],
    [
      "temp_price_upload",
      2_960,
      7,
      "Temporary table",
      { triage: "temp", schema: "staging" },
    ],
    [
      "tmp_gl_fix",
      318,
      44,
      "Temporary table",
      { triage: "temp", schema: "staging" },
    ],
  ],
};

const DAY_MS = 86_400_000;
const MOCK_NOW = Date.now();

function uuidFor(prefix: string, n: number): string {
  return `${prefix}-0000-4000-8000-${String(n).padStart(12, "0")}`;
}

function areaSchema(area: string): string {
  return AREA_GROUPS.find((g) => g.key === area)?.schema ?? "dbo";
}

function areaLabel(area: string): string | null {
  return AREA_GROUPS.find((g) => g.key === area)?.label ?? null;
}

function buildTables(): MockTable[] {
  const tables: MockTable[] = [];
  const add = (
    area: string,
    row: Row,
    recommended: boolean,
    extra: Extra = {},
  ) => {
    const [name, rows, days, reason] = row;
    const index = tables.length;
    const copyArea = extra.copyOf === undefined ? null : findArea(extra.copyOf);
    tables.push({
      id: uuidFor("7a000000", index + 1),
      schema_name: extra.schema ?? areaSchema(area),
      table_name: name,
      object_type: extra.view === true ? "view" : "table",
      row_count: rows,
      last_modified:
        days === null ? null : new Date(MOCK_NOW - days * DAY_MS).toISOString(),
      business_area:
        area === "copies"
          ? copyArea === null
            ? null
            : areaLabel(copyArea)
          : areaLabel(area),
      triage_class: extra.triage ?? "canonical",
      duplicate_of: null,
      column_count: 0,
      recommended,
      reason,
      area,
    });
  };
  const findArea = (name: string): string | null =>
    Object.entries(REC).find(([, rows]) =>
      rows.some((r) => r[0] === name),
    )?.[0] ?? null;

  for (const group of AREA_GROUPS) {
    for (const row of REC[group.key] ?? []) add(group.key, row, true);
    for (const [name, rows, days, reason, extra] of NOT_REC[group.key] ?? []) {
      add(group.key, [name, rows, days, reason], false, extra);
    }
  }
  for (const key of ["other", "copies"]) {
    for (const [name, rows, days, reason, extra] of NOT_REC[key] ?? []) {
      add(key, [name, rows, days, reason], false, extra);
    }
  }
  // A couple of database views, and copies point at the table they copy.
  const byName = new Map(tables.map((t) => [t.table_name, t]));
  for (const name of ["sales_targets_monthly", "secondary_sales_monthly"]) {
    const table = byName.get(name);
    if (table !== undefined) table.object_type = "view";
  }
  for (const [name, , , , extra] of NOT_REC.copies ?? []) {
    const copy = byName.get(name);
    const original =
      extra?.copyOf === undefined ? undefined : byName.get(extra.copyOf);
    if (copy !== undefined && original !== undefined)
      copy.duplicate_of = original.id;
  }
  for (const table of tables) table.column_count = columnNamesFor(table).length;
  return tables;
}

/* Columns: realistic names per area, personal data and system columns included. */

const SYSTEM_COLUMNS = new Set([
  "createdIP",
  "row_version",
  "etl_batch_id",
  "_sync_ts",
  "created_by_device",
]);
const PERSONAL_COLUMNS = new Set([
  "MobileNumber",
  "mobile_no",
  "email",
  "pan_no",
  "retailer_name",
  "phone",
  "aadhaar_no",
  "full_name",
  "remarks",
  "employee_name",
  "personal_email",
  "bank_account_no",
]);

const AREA_COLUMNS: Record<string, readonly string[]> = {
  sales: [
    "invoice_no",
    "invoice_date",
    "retailer_code",
    "dist_id",
    "rep_id",
    "product_id",
    "qty",
    "net_amount",
    "gross_amount",
    "discount_amount",
    "tax_amount",
    "order_status",
    "zone",
    "state",
    "city",
    "channel",
    "scheme_code",
    "currency",
  ],
  marketing: [
    "member_id",
    "scheme_code",
    "points",
    "campaign_id",
    "event_date",
    "event_type",
    "city",
    "state",
    "redeemed_on",
    "gift_code",
    "status",
    "source",
  ],
  finance: [
    "voucher_no",
    "posting_date",
    "account_code",
    "cost_centre",
    "debit_amount",
    "credit_amount",
    "currency",
    "fiscal_period",
    "narration",
    "party_code",
    "due_date",
    "status",
  ],
  supply: [
    "warehouse_code",
    "sku",
    "batch_no",
    "qty_on_hand",
    "qty_in",
    "qty_out",
    "movement_date",
    "supplier_code",
    "po_no",
    "plant_code",
    "uom",
    "status",
  ],
  people: [
    "employee_id",
    "department",
    "designation",
    "join_date",
    "manager_id",
    "region_name",
    "gross_pay",
    "net_pay",
    "pay_month",
    "leave_type",
    "status",
  ],
  product: [
    "product_id",
    "sku",
    "category_code",
    "brand",
    "pack_size",
    "uom",
    "list_price",
    "launch_date",
    "status",
    "colour",
    "core_size",
  ],
  other: [
    "user_id",
    "event_time",
    "action",
    "payload",
    "status",
    "duration_ms",
    "host",
    "job_name",
  ],
  copies: ["record_id", "loaded_at", "source_file", "status", "payload"],
};

const SPECIAL_COLUMNS: Record<string, readonly string[]> = {
  secondary_kd_data19: [
    "scan_id",
    "invoicedate",
    "ScanCode",
    "zone_head",
    "state",
    "city",
    "retailer_code",
    "elec_ref",
    "product_id",
    "coils",
    "points",
    "garbage_flag",
    "MobileNumber",
    "remarks",
    "createdIP",
    "created_at",
  ],
  sec_kd_scan_tbl: [
    "scan_id",
    "scan_code",
    "scan_date",
    "elec_ref",
    "retailer_ref",
    "product_id",
    "coils",
    "garbage_flag",
    "remarks",
    "created_at",
  ],
  retailers: [
    "retailer_id",
    "retailer_name",
    "retailer_type",
    "city",
    "state",
    "dist_id",
    "mobile_no",
    "email",
    "pan_no",
    "onboarded_on",
    "created_at",
  ],
  electricians: [
    "electrician_id",
    "full_name",
    "phone",
    "aadhaar_no",
    "city",
    "state",
    "tier",
    "joined_on",
    "created_at",
  ],
  employees: [
    "employee_id",
    "employee_name",
    "personal_email",
    "phone",
    "department",
    "designation",
    "manager_id",
    "join_date",
    "bank_account_no",
    "created_at",
  ],
  products: [
    "product_id",
    "sku",
    "product_name",
    "category_code",
    "list_price",
    "uom",
    "status",
  ],
};

function wideColumns(): string[] {
  const regions = ["north", "south", "east", "west"];
  const measures = [
    "target_value",
    "actual_value",
    "payout_amount",
    "eligible_dealers",
    "active_dealers",
    "volume_coils",
    "growth_pct",
    "achievement_pct",
  ];
  const columns = [
    "snapshot_id",
    "snapshot_month",
    "dealer_code",
    "scheme_code",
  ];
  for (const region of regions) {
    for (const measure of measures) {
      for (const period of ["mtd", "ytd", "ly", "ly_ytd"]) {
        columns.push(`${region}_${measure}_${period}`);
      }
    }
  }
  return columns
    .slice(0, WIDE_TABLE_COLUMNS - 3)
    .concat(["etl_batch_id", "row_version", "_sync_ts"]);
}

function hash(text: string): number {
  let h = 0;
  for (const ch of text) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h;
}

function columnNamesFor(
  table: Pick<MockTable, "table_name" | "area">,
): string[] {
  if (table.table_name === WIDE_TABLE) return wideColumns();
  const special = SPECIAL_COLUMNS[table.table_name];
  if (special !== undefined) return [...special];
  const pool = AREA_COLUMNS[table.area] ?? AREA_COLUMNS.other ?? [];
  const count = 4 + (hash(table.table_name) % Math.max(pool.length - 3, 1));
  const start = hash(`${table.table_name}#`) % pool.length;
  const picked: string[] = [];
  for (let i = 0; i < count; i += 1) {
    const name = pool[(start + i) % pool.length];
    if (name !== undefined && !picked.includes(name)) picked.push(name);
  }
  const system = hash(table.table_name) % 3 === 0 ? ["etl_batch_id"] : [];
  return ["id", ...picked, "created_at", "updated_at", ...system];
}

function typeOf(name: string): readonly [string, string] {
  const n = name.toLowerCase();
  if (
    n === "id" ||
    n.endsWith("_id") ||
    n.endsWith("_ref") ||
    n === "row_version"
  )
    return ["bigint", "number"];
  if (
    n.includes("date") ||
    n.endsWith("_at") ||
    n.endsWith("_on") ||
    n.endsWith("_ts") ||
    n.endsWith("_time") ||
    n.endsWith("_month")
  ) {
    return n.includes("date") || n.endsWith("_on")
      ? ["date", "date"]
      : ["timestamp", "date/time"];
  }
  if (/(amount|value|price|qty|pay|points|coils|pct|dealers|ms)/.test(n))
    return ["numeric(18,2)", "number"];
  if (n.endsWith("_flag") || n.startsWith("is_")) return ["char(1)", "yes/no"];
  return ["varchar(100)", "text"];
}

function buildColumns(
  table: MockTable,
  tableIndex: number,
): Schemas["CatalogColumn"][] {
  return columnNamesFor(table).map((name, i) => {
    const [dataType, typeLabel] = typeOf(name);
    const personal = PERSONAL_COLUMNS.has(name);
    const system = SYSTEM_COLUMNS.has(name) || name === "etl_batch_id";
    const recommended = !personal && !system;
    // As the backend: a reason only for personal data (free text is masked, the rest hidden).
    const reason = !personal
      ? null
      : name === "remarks"
        ? "Personal data — we'll mask it"
        : "Personal data — we'll hide it anyway";
    return {
      id: `c${String(tableIndex).padStart(7, "0")}-0000-4000-8000-${String(i + 1).padStart(12, "0")}`,
      table_id: table.id,
      column_name: name,
      data_type: dataType,
      type_label: typeLabel,
      strategy: recommended ? "sample" : null,
      null_pct: recommended ? i % 5 : null,
      empty_pct: recommended ? 0 : null,
      distinct_count: recommended ? Math.min(table.row_count ?? 0, 17 * (i+1)) : null,
      distinct_is_approx: recommended ? true : null,
      recommended,
      reason,
      selected: recommended,
    };
  });
}

export const MOCK_TABLES: readonly MockTable[] = buildTables();

const columnCache = new Map<string, Schemas["CatalogColumn"][]>();

/** The columns of a mock table (null when the table does not exist). */
export function mockColumns(
  tableId: string,
): Schemas["CatalogColumn"][] | null {
  const cached = columnCache.get(tableId);
  if (cached !== undefined) return cached;
  const index = MOCK_TABLES.findIndex((t) => t.id === tableId);
  const table = MOCK_TABLES[index];
  if (table === undefined) return null;
  const columns = buildColumns(table, index + 1);
  columnCache.set(tableId, columns);
  return columns;
}

/** A mock table as the API lists it (the internal area key left out). */
export function toCatalogTable(
  table: MockTable,
  group: string,
  selected: boolean,
): Schemas["CatalogTable"] {
  return {
    id: table.id,
    schema_name: table.schema_name,
    table_name: table.table_name,
    object_type: table.object_type,
    row_count: table.row_count,
    last_modified: table.last_modified,
    business_area: table.business_area,
    group,
    triage_class: table.triage_class,
    duplicate_of: table.duplicate_of,
    column_count: table.column_count,
    recommended: table.recommended,
    reason: table.reason,
    selected,
  };
}

export function mockTableByName(name: string): MockTable {
  const table = MOCK_TABLES.find((t) => t.table_name === name);
  if (table === undefined) throw new Error(`No mock table named ${name}`);
  return table;
}
