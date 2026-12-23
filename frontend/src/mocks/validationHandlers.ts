// Mock handlers for Screen 6: POST /validation/cases, POST /validation/run, GET /validation/results,
// POST /validation/fixes/{id}/apply, and POST /onboarding/publish. Spread into `handlers` in handlers.ts.
//
// A run answers "checking" for the first read of the results, then the finished checks.
// Also the calculated numbers the user confirms: GET/POST /validation/computed,
// POST /validation/computed/add and PATCH /validation/computed/{id}.
import { delay, http, HttpResponse, type RequestHandler } from "msw";
import type { Schemas } from "../api/client";
import type { ComputedCheck, ComputedCheckPage, DecisionBody } from "../api/validationChecks";
import { errorBody } from "./data";
// Read only at request time, so the import cycle with handlers.ts is safe.
import { mockState } from "./handlers";
import { METRIC_IDS, MOCK_METRICS as mockMetrics } from "./modelData";
import {
  FIX_ID,
  OUR_NUMBERS,
  checkingCheck,
  finishedCheck,
  toValidationCase,
  type MockCase,
} from "./validationData";

const API = "*/api";
const MAX_PAGE = 500;

type ValidationMock = { cases: MockCase[]; running: boolean; checkingReads: number; nextId: number };

const mock: ValidationMock = { cases: [], running: false, checkingReads: 0, nextId: 1 };

let computed: ComputedCheck[] = [];

/** Forget saved numbers and runs (tests call this between tests). */
export function resetValidationMocks(): void {
  computed = [];
  mock.cases = [];
  mock.running = false;
  mock.checkingReads = 0;
  mock.nextId = 1;
}

function newId(): string {
  const n = mock.nextId++;
  return `ca5e0000-${String(n).padStart(4, "0")}-4d00-8000-000000000000`;
}

function isTrusted(value: unknown): value is Schemas["TrustedNumber"] {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.metric_id === "string" &&
    typeof v.period_start === "string" &&
    typeof v.period_end === "string" &&
    (typeof v.expected_value === "number" || typeof v.expected_value === "string")
  );
}

function results() {
  const items =
    mock.running && mock.checkingReads > 0
      ? mock.cases.map(checkingCheck)
      : mock.running
        ? mock.cases.map(finishedCheck)
        : [];
  if (mock.running && mock.checkingReads > 0) mock.checkingReads -= 1;
  const canPublish = items.length >= 3 && items.every((i) => i.state === "matches" || i.state === "accepted");
  return { items, canPublish };
}

function monthStart(back: number): string {
  const today = new Date();
  const d = new Date(today.getFullYear(), today.getMonth() - back, 1);
  return `${String(d.getFullYear())}-${String(d.getMonth() + 1).padStart(2, "0")}-01`;
}

function monthEndOf(start: string): string {
  const [y, m] = start.split("-").map(Number);
  const last = new Date(y ?? 1970, m ?? 1, 0).getDate();
  return `${start.slice(0, 8)}${String(last).padStart(2, "0")}`;
}

function metricName(id: string): string {
  const m = mockMetrics.find((x) => x.id === id);
  return m === undefined ? "Metric" : (m.display_name ?? m.name);
}

function computedCheck(metricId: string, back: number): ComputedCheck {
  const ours = OUR_NUMBERS[metricId] ?? 1_000;
  const start = monthStart(back);
  return {
    case_id: newId(),
    metric_id: metricId,
    metric_name: metricName(metricId),
    period_start: start,
    period_end: monthEndOf(start),
    value: String(ours),
    unit: null,
    trend: [6, 5, 4, 3, 2, 1].map((b, i) => ({ period: monthStart(b), value: String(Math.round(ours * (0.9 + i * 0.02))) })),
    decision: "pending",
    reason: null,
    user_value: null,
  };
}

function computedPage(): ComputedCheckPage {
  const confirmed = computed.filter((c) => c.decision === "confirmed").length;
  const flagged = computed.filter((c) => c.decision === "flagged").length;
  return { items: computed, confirmed, flagged, needed: 3, can_publish: confirmed >= 3 && flagged === 0 };
}

export const validationHandlers: RequestHandler[] = [
  http.get(`${API}/validation/computed`, async () => {
    await delay();
    return HttpResponse.json(computedPage());
  }),

  http.post(`${API}/validation/computed`, async () => {
    await delay();
    computed = [METRIC_IDS.salesValue, METRIC_IDS.tertiaryVolume, METRIC_IDS.activeRetailers].map((id) =>
      computedCheck(id, 1),
    );
    return HttpResponse.json(computedPage());
  }),

  http.post(`${API}/validation/computed/add`, async ({ request }) => {
    await delay();
    const body = (await request.json()) as { metric_id?: unknown; period_start?: unknown };
    if (typeof body.metric_id !== "string" || typeof body.period_start !== "string") {
      return HttpResponse.json(errorBody("validation_error", "Choose a metric and a month."), { status: 422 });
    }
    const start = `${body.period_start.slice(0, 7)}-01`;
    const back = [1, 2, 3, 4, 5, 6].find((b) => monthStart(b) === start);
    if (back === undefined) {
      return HttpResponse.json(errorBody("validation_blocked", "We have no number for that month."), { status: 409 });
    }
    const metricId = body.metric_id;
    computed = [...computed.filter((c) => !(c.metric_id === metricId && c.period_start === start)), computedCheck(metricId, back)];
    return HttpResponse.json(computedPage());
  }),

  http.patch(`${API}/validation/computed/:id`, async ({ params, request }) => {
    await delay();
    const body = (await request.json()) as DecisionBody;
    const target = computed.find((c) => c.case_id === params.id);
    if (target === undefined) {
      return HttpResponse.json(errorBody("not_found", "No such number."), { status: 404 });
    }
    const flagged = body.decision === "flag";
    computed = computed.map((c) =>
      c.case_id === target.case_id
        ? {
            ...c,
            decision: flagged ? "flagged" : "confirmed",
            reason: body.reason ?? null,
            user_value: flagged && body.user_value != null ? String(body.user_value) : null,
          }
        : c,
    );
    return HttpResponse.json(computedPage());
  }),

  http.post(`${API}/validation/cases`, async ({ request }) => {
    await delay();
    const body: unknown = await request.json();
    const cases = typeof body === "object" && body !== null ? (body as { cases?: unknown }).cases : undefined;
    if (!Array.isArray(cases) || !cases.every(isTrusted)) {
      return HttpResponse.json(errorBody("validation_error", "The numbers are not valid."), { status: 422 });
    }
    mock.cases = cases.map((c) => ({
      id: newId(),
      metric_id: c.metric_id,
      period_start: c.period_start,
      period_end: c.period_end,
      expected: Number(c.expected_value),
      fixed: false,
    }));
    mock.running = false;
    return HttpResponse.json({ items: mock.cases.map(toValidationCase) });
  }),

  http.post(`${API}/validation/run`, async () => {
    await delay();
    if (mock.cases.length === 0) {
      return HttpResponse.json(errorBody("validation_error", "Save your numbers first."), { status: 422 });
    }
    mock.running = true;
    mock.checkingReads = 1;
    const accepted: Schemas["ValidationRunAccepted"] = { run_id: "mock-validation-run", cases: mock.cases.length };
    return HttpResponse.json(accepted, { status: 202 });
  }),

  http.get(`${API}/validation/results`, async ({ request }) => {
    await delay();
    const url = new URL(request.url);
    const offset = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number(url.searchParams.get("limit") ?? "100");
    if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(limit) || limit < 1 || limit > MAX_PAGE) {
      return HttpResponse.json(errorBody("validation_error", "offset or limit is not valid."), { status: 422 });
    }
    const { items, canPublish } = results();
    return HttpResponse.json({
      total: items.length,
      offset,
      limit,
      items: items.slice(offset, offset + limit),
      can_publish: canPublish,
    });
  }),

  http.post(`${API}/validation/fixes/:id/apply`, async ({ params }) => {
    await delay();
    const target = mock.cases.find((c) => !c.fixed && params.id === FIX_ID && finishedCheck(c).fix !== null);
    if (target === undefined) {
      return HttpResponse.json(errorBody("not_found", "No such fix."), { status: 404 });
    }
    target.fixed = true;
    return HttpResponse.json(finishedCheck(target));
  }),

  http.post(`${API}/onboarding/publish`, async () => {
    await delay();
    const published: Schemas["PublishResponse"] = {
      version_id: "9e5b0000-0001-4d00-8000-000000000001",
      version: "v1",
      tables: 12,
      metrics: 6,
      rules: 4,
      published_at: "2026-12-17T10:00:00Z",
    };
    mockState.stage = "published";
    return HttpResponse.json(published);
  }),
];
