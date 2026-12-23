/** Mock answers for the Review 3 RCA sheet and events (O4), kept in memory for the session. */
import { http, HttpResponse } from "msw";
import type { Schemas } from "../api/client";
import { MOCK_DRIVERS } from "./modelData";

type Sheet = Schemas["RcaSheet"];
type Event = Schemas["RcaEventItem"];

const ZONE = "0e000000-0000-4000-8000-000000000001";
const STATE = "0e000000-0000-4000-8000-000000000002";
const PHONE = "0e000000-0000-4000-8000-000000000003";
const DEALER = "0e000000-0000-4000-8000-000000000004";

const sheets = new Map<string, Sheet>();
let events: Event[] = [];

function initialSheet(metricId: string): Sheet {
  const name = MOCK_DRIVERS.find((d) => d.metric_id === metricId)?.metric_name ?? "This metric";
  return {
    metric_id: metricId,
    name,
    display_name: name,
    status: "proposed",
    sheet_state: "needs_you",
    entity: { field_id: DEALER, name: "Dealer code", table: "Dealers" },
    entity_reason: "Each row belongs to one dealer.",
    entity_confirmed: false,
    entity_options: [{ field_id: DEALER, name: "Dealer code", table: "Dealers" }],
    allowed_cuts: [
      { field_id: ZONE, name: "Zone", selected: true, via_relationship_id: null, via_table: null, hierarchy_id: null, hierarchy_name: "Geography", level: 1 },
      { field_id: STATE, name: "State", selected: true, via_relationship_id: null, via_table: "Dealers", hierarchy_id: null, hierarchy_name: null, level: null },
    ],
    blocked_cuts: [{ field_id: PHONE, name: "Phone number", reason: "personal data" }],
    cuts_confirmed: false,
    cuts_checked: true,
    formula: null,
    additivity: { current: "additive", expected: "additive", mismatch: false },
    noise: 0.06,
    noise_months: 24,
    season: { seasonal: true, strength: 0.4, peak_months: [10, 11], low_months: [6], years: 3 },
    drivers: [
      { driver_id: "0e000000-0000-4000-8000-0000000000d1", field_id: ZONE, name: "Zone", strength: 0.62, status: "proposed" },
      { driver_id: "0e000000-0000-4000-8000-0000000000d2", field_id: STATE, name: "State", strength: 0.21, status: "proposed" },
    ],
  };
}

function sheetOf(id: string): Sheet {
  const found = sheets.get(id) ?? initialSheet(id);
  sheets.set(id, found);
  return found;
}

export function resetRcaMocks(): void {
  sheets.clear();
  events = [
    {
      id: "0e000000-0000-4000-8000-0000000000e1",
      name: "Diwali",
      kind: "festival",
      start_date: "2026-11-01",
      end_date: "2026-11-05",
      scope: [],
      expected_effect: "increase",
      status: "proposed",
      source: "web",
      confidence: 0.8,
      web_finding_id: null,
    },
  ];
}
resetRcaMocks();

export const rcaHandlers = [
  http.get("*/api/model/metrics/:id/rca-sheet", ({ params }) => HttpResponse.json(sheetOf(String(params.id)))),
  http.patch("*/api/model/metrics/:id/rca-sheet", async ({ params, request }) => {
    const body = (await request.json()) as Schemas["RcaSheetUpdate"];
    let sheet = sheetOf(String(params.id));
    if (body.allowed_field_ids !== undefined && body.allowed_field_ids !== null) {
      const ids = new Set(body.allowed_field_ids);
      sheet = { ...sheet, cuts_confirmed: true, allowed_cuts: sheet.allowed_cuts.map((c) => ({ ...c, selected: ids.has(c.field_id) })) };
    }
    if ("entity_field_id" in body) {
      const entity = sheet.entity_options.find((f) => f.field_id === body.entity_field_id) ?? null;
      sheet = { ...sheet, entity, entity_confirmed: true };
    }
    sheets.set(sheet.metric_id, sheet);
    return HttpResponse.json(sheet);
  }),
  http.post("*/api/model/metrics/:id/rca-sheet/approve", ({ params }) => {
    const old = sheetOf(String(params.id));
    const sheet: Sheet = {
      ...old,
      sheet_state: "confirmed",
      cuts_confirmed: true,
      entity_confirmed: true,
      drivers: old.drivers.map((d) => ({ ...d, status: "approved" })),
    };
    sheets.set(sheet.metric_id, sheet);
    return HttpResponse.json(sheet);
  }),
  http.get("*/api/model/events", () => HttpResponse.json({ items: events, total: events.length, offset: 0, limit: 500 })),
  http.post("*/api/model/events", async ({ request }) => {
    const body = (await request.json()) as Schemas["RcaEventDraft"];
    const added: Event = {
      ...body,
      id: crypto.randomUUID(),
      scope: body.scope.map((s) => ({ ...s, field_name: null })),
      status: "approved",
      source: "user",
      confidence: 1,
      web_finding_id: null,
    };
    events = [...events, added];
    return HttpResponse.json(added);
  }),
  http.put("*/api/model/events/:id", async ({ params, request }) => {
    const body = (await request.json()) as Schemas["RcaEventDraft"];
    const old = events.find((e) => e.id === params.id);
    if (old === undefined) return HttpResponse.json({ error: { code: "event_not_found", message: "No such event." } }, { status: 404 });
    const edited: Event = { ...old, ...body, scope: body.scope.map((s) => ({ ...s, field_name: null })), status: "approved" };
    events = events.map((e) => (e.id === old.id ? edited : e));
    return HttpResponse.json(edited);
  }),
  http.post("*/api/model/events/:id/:decision", ({ params }) => {
    const status = params.decision === "approve" ? "approved" : "rejected";
    events = events.map((e) => (e.id === params.id ? { ...e, status } : e));
    const found = events.find((e) => e.id === params.id);
    return found === undefined
      ? HttpResponse.json({ error: { code: "event_not_found", message: "No such event." } }, { status: 404 })
      : HttpResponse.json(found);
  }),
];
