/**
 * MSW handlers for the B1.3 and Screen 3 endpoints, behaving like the real backend: the
 * stage moves company -> connection -> review_1 -> understanding, a connection must pass
 * the check before it can be activated, ticks are saved, and each error case can be
 * chosen with a scenario.
 */
import { delay, http, HttpResponse } from "msw";
import type { Schemas } from "../api/client";
import { can, type Permission } from "../features/auth/permissions";
import {
  MOCK_DEV_EMAIL,
  MOCK_DEV_USER_ID,
  MOCK_EMAIL,
  MOCK_INVITED_EMAIL,
  MOCK_INVITED_USER_ID,
  MOCK_INVITE_TOKEN,
  MOCK_PASSWORD,
  MOCK_SHORT_SESSION_MS,
  MOCK_USER_ID,
  mockMe,
  type Role,

  COPIES_GROUP,
  MOCK_TABLES,
  mockColumns,
  toCatalogTable,
  type MockTable,
  MOCK_EGRESS_IPS,
  MOCK_RUN_ID,
  errorBody,
  mockConnection,
  mockConnectionBodies,
  mockReport,
  mockStatus,
  type Scenario,
  type Stage,
} from "./data";
import { builderHandlers } from "./builderHandlers";
import { insightsHandlers } from "./insightsHandlers";
import { modelHandlers } from "./modelHandlers";
import { rcaHandlers } from "./rcaHandlers";
import { validationHandlers } from "./validationHandlers";
import { buildReview3Cards } from "./review3Cards";
import { buildReviewCards, type CardsVariant, type ReviewCardsState } from "./reviewCards";

type MockState = {
  stage: Stage;
  scenario: Scenario;
  tenantExists: boolean;
  connections: Map<string, Schemas["Connection"]>;
  /** Screen 3 ticks the user changed (table or column id -> selected). */
  tableTicks: Map<string, boolean>;
  columnTicks: Map<string, boolean>;
  /** The next N saves fail with 503 (tests of auto-save retries). */
  failNextSaves: number;
  /** The signed-in user's role (switch with ?role=... in mock mode). */
  role: Role;
  /** Tokens that still work: token -> who it belongs to and when it stops working. */
  sessions: Map<string, { me: Schemas["Me"]; expiresAt: number }>;
  inviteUsed: boolean;
  /** Review 2 cards (Screen 4): which set to start from, and the live cards. */
  cardsVariant: CardsVariant;
  review: ReviewCardsState;
  /** Review 3 cards (Screen 5): questions and the model's confirm cards. */
  review3: ReviewCardsState;
  /** Bulk confirms that can be undone: batch id -> the cards as they were before. */
  batches: Map<string, Schemas["ReviewCard"][]>;
};

export const mockState: MockState = {
  stage: "company",
  scenario: "ok",
  tenantExists: true,
  connections: new Map(),
  tableTicks: new Map(),
  columnTicks: new Map(),
  failNextSaves: 0,
  role: "admin",
  sessions: new Map(),
  inviteUsed: false,
  cardsVariant: "default",
  review: buildReviewCards("default"),
  review3: buildReview3Cards("default"),
  batches: new Map(),
};

type Resettable = Omit<
  MockState,
  "connections" | "tableTicks" | "columnTicks" | "sessions" | "review" | "review3" | "batches"
>;

/** Start Reviews 2 and 3 again from a set of cards (`?cards=empty` in mock mode). */
export function resetReviewCards(variant: CardsVariant = mockState.cardsVariant): void {
  mockState.cardsVariant = variant;
  mockState.review = buildReviewCards(variant);
  mockState.review3 = buildReview3Cards(variant);
  mockState.batches = new Map();
}

export function resetMockState(overrides: Partial<Resettable> = {}): void {
  mockState.stage = overrides.stage ?? "company";
  mockState.scenario = overrides.scenario ?? "ok";
  mockState.tenantExists = overrides.tenantExists ?? true;
  mockState.failNextSaves = overrides.failNextSaves ?? 0;
  mockState.role = overrides.role ?? "admin";
  mockState.inviteUsed = overrides.inviteUsed ?? false;
  mockState.sessions = new Map();
  mockState.connections = new Map();
  mockState.tableTicks = new Map();
  mockState.columnTicks = new Map();
  resetReviewCards(overrides.cardsVariant ?? "default");
}

/* Screen 3: the catalog as the backend would list it. */

const TABLE_VIEWS: readonly Schemas["TableView"][] = [
  "recommended", "all", "not_selected", "backups", "duplicates", "empty",
];
const GROUPINGS: readonly Schemas["TableGrouping"][] = ["business_area", "schema"];
const MAX_PAGE = 500;
/** Backups, test and temp tables form the "Backups and test copies" group (as the backend). */
const COPY_CLASSES = new Set<Schemas["TriageClass"]>(["backup", "test", "temp"]);
const CLASS_LABEL: Record<Schemas["TriageClass"], string> = {
  duplicate: "Possible duplicates",
  staging: "Staging and loading",
  log: "Logs and audit",
  empty: "Empty tables",
  canonical: "Other tables",
  backup: COPIES_GROUP.label,
  test: COPIES_GROUP.label,
  temp: COPIES_GROUP.label,
};

function isSelected(table: MockTable): boolean {
  return mockState.tableTicks.get(table.id) ?? table.recommended;
}

function inView(table: MockTable, view: Schemas["TableView"]): boolean {
  switch (view) {
    case "recommended":
      return table.recommended;
    case "all":
      return true;
    case "not_selected":
      return !isSelected(table);
    case "backups":
      return table.triage_class !== null && COPY_CLASSES.has(table.triage_class);
    case "duplicates":
      return table.triage_class === "duplicate" || table.duplicate_of !== null;
    case "empty":
      return table.triage_class === "empty" || table.row_count === 0;
  }
}

type MockGroup = { rank: number; key: string; label: string; collapsed: boolean };

/** Mirrors catalog_store._group_of: areas first, then tables without an area, copies last. */
function groupOf(table: MockTable, groupBy: Schemas["TableGrouping"]): MockGroup {
  if (groupBy === "schema") {
    return { rank: 0, key: `schema:${table.schema_name}`, label: table.schema_name, collapsed: false };
  }
  if (table.triage_class !== null && COPY_CLASSES.has(table.triage_class)) {
    return { rank: 2, key: COPIES_GROUP.key, label: COPIES_GROUP.label, collapsed: true };
  }
  if (table.business_area !== null && table.business_area !== "") {
    return { rank: 0, key: `area:${table.business_area}`, label: table.business_area, collapsed: false };
  }
  const cls = table.triage_class;
  return {
    rank: 1,
    key: `class:${cls ?? "unchecked"}`,
    label: cls === null ? "Not checked yet" : CLASS_LABEL[cls],
    collapsed: false,
  };
}

function matchesSearch(table: MockTable, q: string): boolean {
  if (q === "") return true;
  const needle = q.toLowerCase();
  if (table.table_name.toLowerCase().includes(needle)) return true;
  if (table.schema_name.toLowerCase().includes(needle)) return true;
  return (mockColumns(table.id) ?? []).some((c) => c.column_name.toLowerCase().includes(needle));
}

function invalid(message: string) {
  return HttpResponse.json(errorBody("validation_error", message), { status: 422 });
}

function paging(url: URL): { offset: number; limit: number } | string {
  const offset = Number(url.searchParams.get("offset") ?? "0");
  const limit = Number(url.searchParams.get("limit") ?? "50");
  if (!Number.isInteger(offset) || offset < 0) return "offset must be 0 or more.";
  if (!Number.isInteger(limit) || limit < 1 || limit > MAX_PAGE) return `limit must be 1 to ${String(MAX_PAGE)}.`;
  return { offset, limit };
}

function selectionSummary(): Schemas["SelectionSummary"] {
  const selected = MOCK_TABLES.filter(isSelected);
  const selectedIds = new Set(selected.map((t) => t.id));
  return {
    selected_tables: selected.length,
    total_tables: MOCK_TABLES.length,
    possible_double_counts: selected
      .filter((t) => t.duplicate_of !== null && selectedIds.has(t.duplicate_of))
      .map((t) => t.id),
  };
}

const API = "*/api";

function normaliseWebsite(website: string): string {
  const text = website.trim();
  const withScheme = text.includes("://") ? text : `https://${text}`;
  const url = new URL(withScheme);
  return `${url.protocol}//${url.hostname.toLowerCase()}${url.pathname.replace(/\/+$/, "")}`;
}

function tenantMissing() {
  return HttpResponse.json(
    errorBody("tenant_not_found", "This client account does not exist yet."),
    { status: 404 },
  );
}

/* Sign-in (B1.7): like the backend in "jwt" mode, or in local "stub" mode with no token. */

/** Every token stops working (the next request answers 401 session_expired). */
export function expireMockSessions(): void {
  for (const session of mockState.sessions.values()) session.expiresAt = 0;
}

function unauthorized(code: string, message: string) {
  return HttpResponse.json(errorBody(code, message), { status: 401 });
}

function startSession(me: Schemas["Me"]) {
  const token = `mock-token-${crypto.randomUUID()}`;
  const ttl = mockState.scenario === "session-expired" ? MOCK_SHORT_SESSION_MS : 8 * 60 * 60 * 1000;
  mockState.sessions.set(token, { me, expiresAt: Date.now() + ttl });
  const response: Schemas["LoginResponse"] = {
    access_token: token,
    token_type: "bearer",
    expires_in: Math.round(ttl / 1000),
    user: me,
  };
  return HttpResponse.json(response);
}

const SIGNED_OUT_SCENARIOS = new Set<Scenario>(["signed-out", "session-expired"]);

/** Who is calling: the token's user, the stub dev user, or a 401 answer. */
function caller(request: Request): Schemas["Me"] | Response {
  const header = request.headers.get("Authorization");
  if (header === null) {
    if (SIGNED_OUT_SCENARIOS.has(mockState.scenario)) return unauthorized("not_signed_in", "Please sign in.");
    return mockMe(MOCK_DEV_USER_ID, MOCK_DEV_EMAIL, mockState.role);
  }
  const session = mockState.sessions.get(header.replace(/^Bearer /, ""));
  if (session === undefined) return unauthorized("invalid_token", "Please sign in again.");
  if (session.expiresAt <= Date.now()) {
    return unauthorized("session_expired", "Your session has expired. Please sign in again.");
  }
  return { ...session.me, role: mockState.role };
}

/** The permission each change needs (backend route dependencies). */
function permissionFor(method: string, path: string): Permission | null {
  if (method === "GET") return null;
  if (method === "PUT" && path.endsWith("/onboarding/company")) return "edit_company";
  if (/\/connections(\/|$)/.test(path)) return "manage_connection";
  if (path.endsWith("/catalog/selection")) return "select_tables";
  if (path.endsWith("/onboarding/reviews/1/submit")) return "review_tables";
  if (path.endsWith("/onboarding/reviews/2/submit")) return "review_meanings";
  if (path.endsWith("/onboarding/reviews/3/submit")) return "review_model";
  // Card actions need the permission of the card's tab: checked in their handlers.
  return null;
}

/* Screens 4 and 5 · Review 2 and 3 cards (C6): list, act on one, bulk, live "Other" count, change requests. */

type ReviewCard = Schemas["ReviewCard"];
type CardAction = Schemas["ConfirmAction"] | Schemas["EditAction"] | Schemas["RejectAction"]
  | Schemas["AnswerAction"] | Schemas["UndoAction"] | Schemas["SkipAction"]
  | Schemas["NotItAction"] | Schemas["AcceptAction"];
type BulkAction = Schemas["ConfirmHighConfidence"] | Schemas["ConfirmSelected"] | Schemas["UndoBatch"];

/** The permission to act on a card of each tab (backend api/permissions.py). */
const SECTION_PERMISSION: Record<Schemas["CardSection"], Permission> = {
  business: "review_meanings",
  tables: "review_meanings",
  terms: "review_meanings",
  privacy: "review_privacy",
  issues: "review_data_problems",
  questions: "review_model",
  metrics: "edit_metrics",
  rules: "edit_rules",
  joins: "review_model",
  levels: "review_model",
  drivers: "review_model",
};
const CARD_SECTIONS = Object.keys(SECTION_PERMISSION) as Schemas["CardSection"][];
const REVIEW_STATES: readonly Schemas["ReviewState"][] = ["needs_you", "confirmed", "rejected", "auto_approved", "skipped"];
const OPEN_STATES = new Set<Schemas["ReviewState"]>(["needs_you", "skipped"]);
/** Stages after Review 2 was submitted. */
const AFTER_REVIEW_2 = new Set<Stage>(["modeling", "review_3", "validating", "published"]);
/** The tabs of each review (backend REVIEW_SECTIONS). */
const REVIEW_SECTIONS: Record<2 | 3, readonly Schemas["CardSection"][]> = {
  2: ["business", "tables", "privacy", "issues", "terms"],
  3: ["questions", "metrics", "rules", "joins", "levels", "drivers"],
};
/** The stage in which each review is open for changes. */
const OPEN_STAGE: Record<2 | 3, Stage> = { 2: "review_2", 3: "review_3" };

function reviewNo(card: ReviewCard): 2 | 3 {
  return card.review === 3 ? 3 : 2;
}

function cardsOf(n: 2 | 3): ReviewCardsState {
  return n === 3 ? mockState.review3 : mockState.review;
}

function findCard(id: string): ReviewCard | undefined {
  return mockState.review.cards.find((c) => c.id === id) ?? mockState.review3.cards.find((c) => c.id === id);
}

function forbidden() {
  return HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 });
}

function reviewSummary(cards: readonly ReviewCard[]): Schemas["ReviewSummary"] {
  const count = (state: Schemas["ReviewState"]) => cards.filter((c) => c.status === state).length;
  return {
    confirmed: count("confirmed"),
    changed: cards.filter((c) => c.status === "confirmed" && c.edited).length,
    rejected: count("rejected"),
    auto_approved: count("auto_approved"),
    skipped: count("skipped"),
    needs_you: count("needs_you"),
  };
}

function saveFails(): boolean {
  if (mockState.scenario === "save-fails" || mockState.failNextSaves > 0) {
    mockState.failNextSaves = Math.max(mockState.failNextSaves - 1, 0);
    return true;
  }
  return false;
}

function notOpen() {
  return HttpResponse.json(
    errorBody("review_closed", "This review is submitted. Use Request a change instead."),
    { status: 409 },
  );
}

function replaceCard(next: ReviewCard): void {
  const state = cardsOf(reviewNo(next));
  state.cards = state.cards.map((c) => (c.id === next.id ? next : c));
}

function remember(card: ReviewCard): void {
  const { history } = cardsOf(reviewNo(card));
  history.set(card.id, [...(history.get(card.id) ?? []), structuredClone(card)]);
}

function answered(card: ReviewCard, who: Schemas["Me"], change: Partial<ReviewCard>): ReviewCard {
  return { ...card, answered_by: who.user_id, answered_at: new Date().toISOString(), waiting_for: null, ...change };
}

/** What a Review 3 card may change: listed in its details.editable (nothing by default). */
function editableFields(card: ReviewCard): readonly string[] {
  const listed = card.evidence.details.editable;
  return Array.isArray(listed) ? listed.filter((v): v is string => typeof v === "string") : [];
}

/** What each kind of card may change (backend Review 2 rules; Review 3: details.editable). */
function editAllowed(card: ReviewCard, body: Schemas["EditAction"]): boolean {
  const sent = (["title", "proposal", "synonyms", "pii_action", "field_role"] as const).filter((k) => body[k] != null);
  const allowed: readonly string[] =
    card.review === 3
      ? editableFields(card)
      : card.section === "issues"
      ? []
      : card.section === "privacy"
        ? ["pii_action"]
        : card.section === "business"
          ? ["title"]
          : card.object_type === "column"
            ? ["title", "proposal", "synonyms", "field_role"]
            : ["title", "proposal", "synonyms"];
  return sent.length > 0 && sent.every((k) => allowed.includes(k));
}

/** Technical names go only to admins and data owners. */
function forRole(card: ReviewCard, who: Schemas["Me"]): ReviewCard {
  return who.role === "admin" || who.role === "data_owner" ? card : { ...card, technical_name: null };
}

function applyAction(card: ReviewCard, body: CardAction, who: Schemas["Me"]): ReviewCard | Response {
  switch (body.action) {
    case "confirm":
      return answered(card, who, { status: "confirmed" });
    case "edit": {
      if (!editAllowed(card, body)) {
        return HttpResponse.json(errorBody("edit_not_allowed", "This item can't be changed that way."), { status: 422 });
      }
      if (body.pii_action === "allow" && !can(who.role, "show_personal_data")) return forbidden();
      const details = { ...card.evidence.details };
      if (body.pii_action != null) details.pii_action = body.pii_action;
      if (body.field_role != null) details.field_role = body.field_role;
      if (body.synonyms != null) details.synonyms = body.synonyms;
      return answered(card, who, {
        status: "confirmed",
        edited: true,
        title: body.title ?? card.title,
        proposal: body.proposal ?? card.proposal,
        evidence: { ...card.evidence, details },
      });
    }
    case "reject":
      return answered(card, who, { status: "rejected", reject_reason: body.reason });
    case "skip":
      return answered(card, who, { status: "skipped" });
    case "undo":
      return card;
    case "answer": {
      if (card.kind !== "question") break;
      const option = card.options.find((o) => o.id === body.option_id);
      if (option === undefined) return invalid("Choose one of the answers.");
      const other = body.other_value?.trim() ?? "";
      if (option.kind === "other" && other === "") return invalid("Type a value for Other.");
      return answered(card, who, {
        status: "confirmed",
        answer: { option_id: option.id, other_value: option.kind === "other" ? other : null, per: body.per ?? null },
      });
    }
    case "not_it":
    case "accept":
      break;
  }
  return HttpResponse.json(errorBody("action_not_supported", "This action is not used on this review."), { status: 409 });
}

function submitReview2() {
  if (AFTER_REVIEW_2.has(mockState.stage)) return notOpen();
  if (mockState.stage !== "review_2") {
    return HttpResponse.json(errorBody("not_at_review", "Onboarding is not waiting for this review."), { status: 409 });
  }
  const summary = reviewSummary(mockState.review.cards);
  if (summary.needs_you > 0) {
    return HttpResponse.json(
      errorBody("needs_you", `${String(summary.needs_you)} items still need you.`, { needs_you: summary.needs_you }),
      { status: 409 },
    );
  }
  mockState.stage = "modeling";
  const response: Schemas["SubmitReviewResponse"] = { review: 2, summary, stage: mockState.stage };
  return HttpResponse.json(response);
}

function submitReview3() {
  if (mockState.stage === "validating" || mockState.stage === "published") return notOpen();
  if (mockState.stage !== "review_3") {
    return HttpResponse.json(errorBody("not_at_review", "Onboarding is not waiting for this review."), { status: 409 });
  }
  const { cards } = mockState.review3;
  const summary = reviewSummary(cards);
  // Questions left for later still block: every question needs an answer.
  const blocking = summary.needs_you + cards.filter((c) => c.kind === "question" && c.status === "skipped").length;
  if (blocking > 0) {
    return HttpResponse.json(
      errorBody("needs_you", `${String(blocking)} items still need you.`, { needs_you: blocking }),
      { status: 409 },
    );
  }
  mockState.stage = "validating";
  const response: Schemas["SubmitReviewResponse"] = { review: 3, summary, stage: mockState.stage };
  return HttpResponse.json(response);
}

/** A believable live count for a typed "Other" value: numbers as thresholds, words by hash. */
function otherCount(value: string): number {
  const n = Number(value);
  if (Number.isFinite(n) && n >= 0) return Math.round(140_000 / (1 + n * 0.12));
  let hash = 0;
  for (const ch of value.toLowerCase()) hash = (hash * 31 + ch.charCodeAt(0)) % 100_000;
  return 1_000 + hash;
}

/**
 * Waits like the network, then tells whether the review was reset meanwhile (a test
 * ended while this request was on its way): such a request must not change new state.
 */
async function delayedReview(): Promise<boolean> {
  const { review, review3 } = mockState;
  await delay();
  return mockState.review !== review || mockState.review3 !== review3;
}

function staleRequest() {
  return HttpResponse.json(errorBody("review_closed", "The review was reset."), { status: 409 });
}

function reviewHandlers() {
  return [
    http.get(`${API}/reviews/:n/cards`, async ({ params, request }) => {
      await delay();
      if (params.n !== "2" && params.n !== "3") {
        return HttpResponse.json(errorBody("not_found", "No cards for this review yet."), { status: 404 });
      }
      const n = params.n === "3" ? 3 : 2;
      const who = caller(request);
      if (who instanceof Response) return who;
      const url = new URL(request.url);
      const tab = url.searchParams.get("tab");
      const state = url.searchParams.get("status");
      if (tab !== null && !(CARD_SECTIONS as string[]).includes(tab)) return invalid("Unknown tab.");
      if (state !== null && !(REVIEW_STATES as readonly string[]).includes(state)) return invalid("Unknown status.");
      const page = paging(url);
      if (typeof page === "string") return invalid(page);
      const { cards } = cardsOf(n);
      const matches = cards
        .filter((c) => (tab === null || c.section === tab) && (state === null || c.status === state))
        .sort((a, b) => (b.impact?.score ?? 0) - (a.impact?.score ?? 0));
      const sections: Schemas["SectionCount"][] = REVIEW_SECTIONS[n].map(
        (section) => ({
          section,
          needs_you: cards.filter((c) => c.section === section && c.status === "needs_you").length,
          total: cards.filter((c) => c.section === section).length,
        }),
      );
      const response: Schemas["CardPage"] = {
        total: matches.length,
        offset: page.offset,
        limit: page.limit,
        items: matches.slice(page.offset, page.offset + page.limit).map((c) => forRole(c, who)),
        summary: reviewSummary(cards),
        sections,
      };
      return HttpResponse.json(response);
    }),

    http.patch(`${API}/cards/:id`, async ({ params, request }) => {
      if (await delayedReview()) return staleRequest();
      const card = findCard(String(params.id));
      if (card === undefined) return HttpResponse.json(errorBody("card_not_found", "This item does not exist."), { status: 404 });
      const who = caller(request);
      if (who instanceof Response) return who;
      if (!can(who.role, SECTION_PERMISSION[card.section])) return forbidden();
      if (mockState.stage !== OPEN_STAGE[reviewNo(card)]) return notOpen();
      if (saveFails()) {
        return HttpResponse.json(errorBody("unavailable", "Saving is not available just now."), { status: 503 });
      }
      const body = (await request.json()) as CardAction;
      if (body.action === "undo") {
        const list = cardsOf(reviewNo(card)).history.get(card.id) ?? [];
        const previous = list.pop();
        if (previous === undefined) {
          return HttpResponse.json(errorBody("nothing_to_undo", "There is nothing to undo on this item."), { status: 409 });
        }
        replaceCard(previous);
        return HttpResponse.json(forRole(previous, who));
      }
      const next = applyAction(card, body, who);
      if (next instanceof Response) return next;
      remember(card);
      replaceCard(next);
      return HttpResponse.json(forRole(next, who));
    }),

    http.post(`${API}/cards/bulk`, async ({ request }) => {
      if (await delayedReview()) return staleRequest();
      const who = caller(request);
      if (who instanceof Response) return who;
      const body = (await request.json()) as BulkAction;
      if (body.action === "undo") {
        const before = mockState.batches.get(body.batch_id);
        if (before === undefined) return HttpResponse.json(errorBody("batch_not_found", "Nothing to undo."), { status: 404 });
        const first = before[0];
        if (first !== undefined && mockState.stage !== OPEN_STAGE[reviewNo(first)]) return notOpen();
        for (const card of before) {
          replaceCard(card);
          cardsOf(reviewNo(card)).history.get(card.id)?.pop();
        }
        mockState.batches.delete(body.batch_id);
        const result: Schemas["BulkActionResult"] = {
          batch_id: body.batch_id,
          updated: before.length,
          card_ids: before.map((c) => c.id),
        };
        return HttpResponse.json(result);
      }
      let targets: ReviewCard[];
      if (body.action === "confirm_high_confidence") {
        const n = body.review === 3 ? 3 : 2;
        if (mockState.stage !== OPEN_STAGE[n]) return notOpen();
        if (!can(who.role, SECTION_PERMISSION[body.section])) return forbidden();
        targets = cardsOf(n).cards.filter(
          (c) => c.section === body.section && c.status === "needs_you" && c.confidence === "high" && c.kind === "confirm",
        );
      } else {
        const ids = new Set(body.card_ids);
        targets = [...mockState.review.cards, ...mockState.review3.cards].filter(
          (c) => ids.has(c.id) && OPEN_STATES.has(c.status),
        );
        if (targets.some((c) => mockState.stage !== OPEN_STAGE[reviewNo(c)])) return notOpen();
        if (targets.some((c) => !can(who.role, SECTION_PERMISSION[c.section]))) return forbidden();
      }
      const batchId = crypto.randomUUID();
      mockState.batches.set(batchId, targets.map((c) => structuredClone(c)));
      for (const card of targets) {
        remember(card);
        replaceCard(answered(card, who, { status: "confirmed" }));
      }
      const result: Schemas["BulkActionResult"] = {
        batch_id: batchId,
        updated: targets.length,
        card_ids: targets.map((c) => c.id),
      };
      return HttpResponse.json(result);
    }),

    http.get(`${API}/cards/:id/other-count`, async ({ params, request }) => {
      await delay();
      const card = findCard(String(params.id));
      if (card?.kind !== "question") {
        return HttpResponse.json(errorBody("card_not_found", "This question does not exist."), { status: 404 });
      }
      const value = (new URL(request.url).searchParams.get("value") ?? "").trim();
      if (value === "") return invalid("Type a value.");
      // A stable, realistic count for the typed value (never sample rows).
      const response: Schemas["OtherValueCount"] = { card_id: card.id, count: otherCount(value) };
      return HttpResponse.json(response);
    }),

    http.post(`${API}/reviews/:n/change-requests`, async ({ params, request }) => {
      if (await delayedReview()) return staleRequest();
      const body = (await request.json()) as Schemas["ChangeRequest"];
      const card = mockState.review.cards.find((c) => c.id === body.card_id);
      if (card === undefined) return HttpResponse.json(errorBody("card_not_found", "This item does not exist."), { status: 404 });
      const who = caller(request);
      if (who instanceof Response) return who;
      if (!can(who.role, SECTION_PERMISSION[card.section])) return forbidden();
      if (params.n !== "2" || !AFTER_REVIEW_2.has(mockState.stage)) {
        return HttpResponse.json(errorBody("review_not_submitted", "This review is still open; change the item directly."), { status: 409 });
      }
      if (body.reason.trim() === "") return invalid("Say what should change.");
      replaceCard({ ...card, status: "needs_you" });
      const response: Schemas["ChangeRequestAccepted"] = {
        card_id: card.id,
        review: 2,
        rerun_steps: ["joins", "levels", "rules", "metrics", "drivers"],
      };
      return HttpResponse.json(response, { status: 202 });
    }),
  ];
}

const OPEN_PATHS = ["/auth/login", "/auth/invites/accept", "/auth/logout"];

export const handlers = [
  // Runs before every other handler: answers 401/403 like the backend, else passes on.
  http.all(`${API}/*`, ({ request }) => {
    const path = new URL(request.url).pathname;
    if (OPEN_PATHS.some((open) => path.endsWith(open))) return undefined;
    const who = caller(request);
    if (who instanceof Response) return who;
    const permission = permissionFor(request.method, path);
    if (permission !== null && !can(who.role, permission)) {
      return HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 });
    }
    return undefined;
  }),

  http.post(`${API}/auth/login`, async ({ request }) => {
    await delay();
    if (mockState.scenario === "auth-unavailable") {
      return HttpResponse.json(errorBody("auth_not_configured", "Sign-in is not set up on this server."), {
        status: 503,
      });
    }
    const body = (await request.json()) as Schemas["LoginRequest"];
    if (body.email.trim().toLowerCase() !== MOCK_EMAIL || body.password !== MOCK_PASSWORD) {
      return unauthorized("invalid_login", "That email and password don't match.");
    }
    return startSession(mockMe(MOCK_USER_ID, MOCK_EMAIL, mockState.role));
  }),

  http.post(`${API}/auth/logout`, async () => {
    await delay();
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${API}/me`, async ({ request }) => {
    await delay();
    const who = caller(request);
    return who instanceof Response ? who : HttpResponse.json(who);
  }),

  http.post(`${API}/auth/invites/accept`, async ({ request }) => {
    await delay();
    if (mockState.scenario === "auth-unavailable") {
      return HttpResponse.json(errorBody("auth_not_configured", "Sign-in is not set up on this server."), {
        status: 503,
      });
    }
    const body = (await request.json()) as Schemas["AcceptInviteRequest"];
    if (body.password.length < 10 || body.password.length > 256) {
      return invalid("Use 10 to 256 characters.");
    }
    if (body.token !== MOCK_INVITE_TOKEN || mockState.inviteUsed) {
      return HttpResponse.json(
        errorBody("invite_invalid", "This invite link is not valid any more. Ask for a new one."),
        { status: 400 },
      );
    }
    mockState.inviteUsed = true;
    return startSession(mockMe(MOCK_INVITED_USER_ID, MOCK_INVITED_EMAIL, mockState.role));
  }),

  // The mock run has no live events. Keep its stream request inside the fixture.
  http.get(`${API}/onboarding/events`, () => new HttpResponse(null, { status: 204 })),

  http.get(`${API}/onboarding/status`, async () => {
    await delay();
    if (!mockState.tenantExists) return tenantMissing();
    const status = mockStatus(mockState.stage);
    if (mockState.stage === "review_2" || mockState.stage === "review_3") {
      const n = mockState.stage === "review_3" ? 3 : 2;
      const { cards } = cardsOf(n);
      status.review = n;
      status.needs_you = cards.filter((c) => c.status === "needs_you").length;
      status.auto_approved = cards.filter((c) => c.status === "auto_approved").length;
    }
    return HttpResponse.json(status);
  }),

  // Try again (admin only): the mock run is never stopped for real, so it just reports working.
  http.post(`${API}/onboarding/runs/retry`, async () => {
    await delay();
    if (!mockState.tenantExists) return tenantMissing();
    if (mockState.role !== "admin") {
      return HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 });
    }
    return HttpResponse.json({ ...mockStatus(mockState.stage), working: true });
  }),

  http.put(`${API}/onboarding/company`, async ({ request }) => {
    await delay();
    if (!mockState.tenantExists) return tenantMissing();
    const body = (await request.json()) as Schemas["SaveCompanyRequest"];
    let website: string;
    try {
      website = normaliseWebsite(body.website);
    } catch {
      return HttpResponse.json(errorBody("website_invalid", "Enter a web address like acme.com."), {
        status: 422,
      });
    }
    if (mockState.stage === "company") mockState.stage = "connection";
    const response: Schemas["CompanyResponse"] = {
      name: body.name.trim(),
      website,
      country: body.country ?? null,
      currency: body.currency ?? null,
      stage: mockState.stage,
      research_started: false,
    };
    return HttpResponse.json(response);
  }),

  http.get(`${API}/connections/egress-ips`, async () => {
    await delay();
    const response: Schemas["EgressIps"] = { ips: MOCK_EGRESS_IPS };
    return HttpResponse.json(response);
  }),

  http.post(`${API}/connections`, async ({ request }) => {
    await delay();
    const body = (await request.json()) as Schemas["NewConnection"];
    mockConnectionBodies.push(body);
    if (body.engine !== "postgres" && body.engine !== "fabric") {
      return HttpResponse.json(
        errorBody("engine_not_supported", "This database type is not supported yet.", {
          supported: ["postgres", "fabric"],
        }),
        { status: 422 },
      );
    }
    const connection = mockConnection(crypto.randomUUID(), body, false);
    mockState.connections.set(connection.id, connection);
    return HttpResponse.json(connection, { status: 201 });
  }),

  http.post(`${API}/connections/:id/test`, async ({ params }) => {
    await delay();
    const connection = mockState.connections.get(String(params.id));
    if (connection === undefined) {
      return HttpResponse.json(errorBody("connection_not_found", "This connection does not exist."), {
        status: 404,
      });
    }
    if (mockState.scenario === "check-unavailable") {
      return HttpResponse.json(
        errorBody("check_unavailable", "The check could not run just now. Please try again in a minute."),
        { status: 503 },
      );
    }
    if (mockState.scenario === "login-timeout") {
      return HttpResponse.json(
        errorBody("login_timeout", "Sign-in timed out. Check the service principal and the tenant setting."),
        { status: 422 },
      );
    }
    const report = mockReport(mockState.scenario);
    mockState.connections.set(connection.id, { ...connection, read_only_verified: report.read_only });
    return HttpResponse.json(report);
  }),

  http.post(`${API}/connections/:id/activate`, async ({ params }) => {
    await delay();
    const connection = mockState.connections.get(String(params.id));
    if (connection === undefined) {
      return HttpResponse.json(errorBody("connection_not_found", "This connection does not exist."), {
        status: 404,
      });
    }
    if (!connection.read_only_verified) {
      return HttpResponse.json(
        errorBody("connection_not_verified", "Run the read-only check first; this connection has not passed it."),
        { status: 409 },
      );
    }
    mockState.stage = "review_1";
    const response: Schemas["ActivateConnectionResponse"] = {
      connection_id: connection.id,
      run_id: MOCK_RUN_ID,
      stage: "connection",
    };
    return HttpResponse.json(response);
  }),

  http.get(`${API}/catalog/tables`, async ({ request }) => {
    await delay();
    const url = new URL(request.url);
    const rawView = url.searchParams.get("view") ?? "recommended";
    const rawGroupBy = url.searchParams.get("group_by") ?? "business_area";
    const q = url.searchParams.get("q") ?? "";
    if (!(TABLE_VIEWS as readonly string[]).includes(rawView)) return invalid("Unknown view.");
    if (!(GROUPINGS as readonly string[]).includes(rawGroupBy)) return invalid("Unknown grouping.");
    const view = rawView as Schemas["TableView"];
    const groupBy = rawGroupBy as Schemas["TableGrouping"];
    if (q.length > 200) return invalid("Search is limited to 200 characters.");
    const page = paging(url);
    if (typeof page === "string") return invalid(page);

    const matches = MOCK_TABLES.filter((t) => inView(t, view) && matchesSearch(t, q))
      .map((t) => ({ table: t, group: groupOf(t, groupBy) }))
      .sort(
        (a, b) =>
          a.group.rank - b.group.rank ||
          a.group.label.toLowerCase().localeCompare(b.group.label.toLowerCase()) ||
          Number(!a.table.recommended) - Number(!b.table.recommended) ||
          (b.table.row_count ?? 0) - (a.table.row_count ?? 0) ||
          a.table.table_name.toLowerCase().localeCompare(b.table.table_name.toLowerCase()),
      );

    const groups = new Map<string, Schemas["TableGroup"]>();
    for (const { table, group } of matches) {
      const entry = groups.get(group.key) ?? {
        key: group.key,
        label: group.label,
        tables: 0,
        selected: 0,
        collapsed: group.collapsed,
      };
      entry.tables += 1;
      if (isSelected(table)) entry.selected += 1;
      groups.set(group.key, entry);
    }

    const items: Schemas["CatalogTable"][] = matches
      .slice(page.offset, page.offset + page.limit)
      // Like the backend, an item names its group by label.
      .map(({ table, group }) => toCatalogTable(table, group.key, isSelected(table)));
    const response: Schemas["CatalogTablePage"] = {
      total: matches.length,
      offset: page.offset,
      limit: page.limit,
      items,
      groups: [...groups.values()],
      selected_count: MOCK_TABLES.filter(isSelected).length,
      tables_found: MOCK_TABLES.length,
    };
    return HttpResponse.json(response);
  }),

  http.get(`${API}/catalog/tables/:id/columns`, async ({ params, request }) => {
    await delay();
    const columns = mockColumns(String(params.id));
    if (columns === null) {
      return HttpResponse.json(errorBody("table_not_found", "This table does not exist."), { status: 404 });
    }
    const url = new URL(request.url);
    const page = paging(url);
    if (typeof page === "string") return invalid(page);
    const q = (url.searchParams.get("q") ?? "").toLowerCase();
    const matches = columns.filter((c) => c.column_name.toLowerCase().includes(q));
    const response: Schemas["CatalogColumnPage"] = {
      total: matches.length,
      offset: page.offset,
      limit: page.limit,
      items: matches
        .slice(page.offset, page.offset + page.limit)
        .map((c) => ({ ...c, selected: mockState.columnTicks.get(c.id) ?? c.selected })),
    };
    return HttpResponse.json(response);
  }),

  http.patch(`${API}/catalog/selection`, async ({ request }) => {
    await delay();
    if (mockState.scenario === "save-fails" || mockState.failNextSaves > 0) {
      mockState.failNextSaves = Math.max(mockState.failNextSaves - 1, 0);
      return HttpResponse.json(errorBody("unavailable", "Saving is not available just now."), { status: 503 });
    }
    const body = (await request.json()) as Schemas["SelectionUpdate"];
    for (const tick of body.tables) mockState.tableTicks.set(tick.table_id, tick.selected);
    for (const tick of body.columns) mockState.columnTicks.set(tick.column_id, tick.selected);
    return HttpResponse.json(selectionSummary());
  }),

  http.post(`${API}/onboarding/reviews/:n/submit`, async ({ params }) => {
    await delay();
    if (mockState.stage === "company" || mockState.stage === "connection") {
      return HttpResponse.json(errorBody("no_run", "Onboarding has not started yet."), { status: 409 });
    }
    if (params.n === "2") return submitReview2();
    if (params.n === "3") return submitReview3();
    if (params.n !== "1" || mockState.stage !== "review_1") {
      return HttpResponse.json(errorBody("not_at_review", "Onboarding is not waiting for this review."), {
        status: 409,
      });
    }
    const summary = selectionSummary();
    if (summary.selected_tables === 0) {
      return HttpResponse.json(errorBody("nothing_selected", "Select at least one table to continue."), { status: 409 });
    }
    mockState.stage = "understanding";
    const changed = [...mockState.tableTicks].filter(([id, selected]) => {
      const table = MOCK_TABLES.find((t) => t.id === id);
      return table !== undefined && table.recommended !== selected;
    }).length;
    const response: Schemas["SubmitReviewResponse"] = {
      review: 1,
      summary: {
        confirmed: summary.selected_tables,
        changed,
        rejected: 0,
        auto_approved: 0,
        skipped: 0,
        needs_you: 0,
      },
      stage: mockState.stage,
    };
    return HttpResponse.json(response);
  }),
  ...reviewHandlers(),
  ...modelHandlers,
  ...rcaHandlers,
  ...insightsHandlers,
  ...builderHandlers,
  ...validationHandlers,
];
