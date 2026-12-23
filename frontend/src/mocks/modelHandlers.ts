// Mock handlers for the Review 3 model lists: GET /model/joins|hierarchies|rules|metrics|drivers
// (Screen 5, B3.7, B4.5). Spread into `handlers` in handlers.ts.
//
// Which content they answer with: `?model=empty` (or `?model=error`) in the page address
// when the mocks start, or setModelVariant() in tests. browser.ts is shared, so the address
// is read here once, when this module loads (before the app changes the address).
import { delay, http, HttpResponse, type RequestHandler } from "msw";
import { errorBody } from "./data";
import { isModelVariant, modelContent, type ModelVariant } from "./modelData";

const API = "*/api";
const MAX_PAGE = 500;

function variantFromAddress(): ModelVariant {
  const search = typeof window === "undefined" ? "" : window.location.search;
  const value = new URLSearchParams(search).get("model");
  return isModelVariant(value) ? value : "default";
}

let variant: ModelVariant = variantFromAddress();

/** Answer the model lists with this content until the next call (tests reset to "default"). */
export function setModelVariant(next: ModelVariant): void {
  variant = next;
}

async function page(request: Request, items: readonly unknown[]) {
  await delay();
  const url = new URL(request.url);
  const offset = Number(url.searchParams.get("offset") ?? "0");
  const limit = Number(url.searchParams.get("limit") ?? "100");
  if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(limit) || limit < 1 || limit > MAX_PAGE) {
    return HttpResponse.json(errorBody("validation_error", "offset or limit is not valid."), { status: 422 });
  }
  if (variant === "error") {
    return HttpResponse.json(errorBody("unavailable", "The model is not available right now."), { status: 503 });
  }
  return HttpResponse.json({ total: items.length, offset, limit, items: items.slice(offset, offset + limit) });
}

export const modelHandlers: RequestHandler[] = [
  http.get(`${API}/model/metrics`, ({ request }) => page(request, modelContent(variant).metrics)),
  http.get(`${API}/model/rules`, ({ request }) => page(request, modelContent(variant).rules)),
  http.get(`${API}/model/joins`, ({ request }) => page(request, modelContent(variant).joins)),
  http.get(`${API}/model/hierarchies`, ({ request }) => page(request, modelContent(variant).hierarchies)),
  http.get(`${API}/model/drivers`, ({ request }) => page(request, modelContent(variant).drivers)),
  // Review 3: the user adds, edits and removes joins and levels (answers only; lists stay as they are).
  http.post(`${API}/model/joins`, async ({ request }) => HttpResponse.json(savedJoin(crypto.randomUUID(), await request.json()), { status: 201 })),
  http.put(`${API}/model/joins/:id`, async ({ request, params }) => HttpResponse.json(savedJoin(String(params.id), await request.json()))),
  http.delete(`${API}/model/joins/:id`, () => new HttpResponse(null, { status: 204 })),
  http.post(`${API}/model/hierarchies`, async ({ request }) =>
    HttpResponse.json(savedHierarchy(crypto.randomUUID(), await request.json()), { status: 201 }),
  ),
  http.put(`${API}/model/hierarchies/:id`, async ({ request, params }) => HttpResponse.json(savedHierarchy(String(params.id), await request.json()))),
  http.delete(`${API}/model/hierarchies/:id`, () => new HttpResponse(null, { status: 204 })),
];

type Body = Record<string, unknown>;

function asBody(value: unknown): Body {
  return typeof value === "object" && value !== null ? (value as Body) : {};
}

function savedJoin(id: string, raw: unknown) {
  const body = asBody(raw);
  const cardinality = typeof body.cardinality === "string" ? body.cardinality : "many_to_one";
  return {
    id,
    review_state: "confirmed",
    card_id: null,
    confidence: "high",
    from_dataset_id: "mock-from",
    from_name: "First table",
    to_dataset_id: "mock-to",
    to_name: "Second table",
    description: "Added by you.",
    cardinality,
    match_pct: null,
    fan_out_risk: cardinality === "many_to_many" || cardinality === "one_to_many",
  };
}

function savedHierarchy(id: string, raw: unknown) {
  const body = asBody(raw);
  const levels = Array.isArray(body.levels) ? body.levels.map(asBody) : [];
  return {
    id,
    review_state: "confirmed",
    card_id: null,
    confidence: "high",
    name: typeof body.name === "string" ? body.name : "Levels",
    kind: typeof body.kind === "string" ? body.kind : null,
    levels: levels.map((lv, i) => ({
      level_no: i + 1,
      name: typeof lv.name === "string" ? lv.name : "",
      field_id: typeof lv.field_id === "string" ? lv.field_id : null,
    })),
  };
}
