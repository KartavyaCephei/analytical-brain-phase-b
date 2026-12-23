/**
 * Pure helpers for Review 2 cards: tab order, guided-queue order, counts, labels, and
 * reading the loosely typed parts of a card (evidence.details, evidence.chart).
 */
import type { Schemas } from "../../../api/client";
import type { CardAction } from "../../../api/onboarding";
import type { Permission } from "../../auth/permissions";

export type Card = Schemas["ReviewCard"];
export type Section = Schemas["CardSection"];
export type PiiAction = Schemas["PiiAction"];
export type FieldRole = Schemas["FieldRole"];

/** Review 2 tabs, in screen order. */
export const SECTIONS = ["business", "tables", "privacy", "issues", "terms"] as const;
export type ReviewSection = (typeof SECTIONS)[number];
export type Tab = ReviewSection | "auto";

export const TAB_LABEL: Record<Tab, string> = {
  business: "Your business",
  tables: "Tables & columns",
  privacy: "Personal data",
  issues: "Data problems",
  terms: "Terms",
  auto: "Auto-approved",
};

/** Who may act on a card of each tab (backend api/permissions.py). */
export const SECTION_PERMISSION: Record<ReviewSection, Permission> = {
  business: "review_meanings",
  tables: "review_meanings",
  terms: "review_meanings",
  privacy: "review_privacy",
  issues: "review_data_problems",
};

export function isReviewSection(section: Section): section is ReviewSection {
  return (SECTIONS as readonly string[]).includes(section);
}

/** Needs the user: not answered yet, or skipped ("Skip for now" brings it back last). */
export function isOpen(card: Card): boolean {
  return card.status === "needs_you" || card.status === "skipped";
}

/** Answered in this review (confirmed, changed or marked not right). */
export function isAnswered(card: Card): boolean {
  return card.status === "confirmed" || card.status === "rejected";
}

function detail(card: Card, key: string): unknown {
  return card.evidence.details[key];
}

function detailText(card: Card, key: string): string | null {
  const value = detail(card, key);
  return typeof value === "string" && value !== "" ? value : null;
}

export function isMisnamed(card: Card): boolean {
  return detail(card, "misnamed") === true;
}

export function nameNote(card: Card): string | null {
  return detailText(card, "name_note");
}

export function looksLike(card: Card): string | null {
  return detailText(card, "looks_like");
}

export function fixText(card: Card): string | null {
  return detailText(card, "fix");
}

const PII_ACTIONS: readonly PiiAction[] = ["hide", "mask", "allow_aggregate_only", "allow"];

/** What we'll do with a personal-data column; Hide unless the card says otherwise. */
export function piiAction(card: Card): PiiAction {
  const value = detail(card, "pii_action");
  return PII_ACTIONS.find((a) => a === value) ?? "hide";
}

const FIELD_ROLES: readonly FieldRole[] = ["key", "time", "dimension", "measure", "attribute"];

export function fieldRole(card: Card): FieldRole | null {
  const value = detail(card, "field_role");
  return FIELD_ROLES.find((r) => r === value) ?? null;
}

export function synonyms(card: Card): string[] {
  const value = detail(card, "synonyms");
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

/** Where a fact came from: "data", "web", "user" (several when details.found_in lists them). */
export function sources(card: Card): ("data" | "web" | "user")[] {
  const value = detail(card, "found_in");
  const listed = Array.isArray(value)
    ? value.filter((v): v is "data" | "web" | "user" => v === "data" || v === "web" || v === "user")
    : [];
  const base: ("data" | "web" | "user")[] = card.evidence.source === null ? [] : [card.evidence.source];
  return [...new Set([...base, ...listed])];
}

const SOURCE_WORDS = { data: "your data", web: "website", user: "you" } as const;

/** "Found in your data", "Found in your data + website", "You told us". */
export function sourceLabel(card: Card): string | null {
  const list = sources(card);
  if (list.length === 0) return null;
  if (list.length === 1 && list[0] === "user") return "You told us";
  if (list.length === 1 && list[0] === "web") return "From your website";
  return `Found in ${list.map((s) => SOURCE_WORDS[s]).join(" + ")}`;
}

/** Column type words (spec Screen 4) mapped one to one onto FieldRole (CHANGES.md B0.5). */
export const FIELD_ROLE_OPTIONS: readonly { value: FieldRole; label: string }[] = [
  { value: "key", label: "ID" },
  { value: "time", label: "Date" },
  { value: "dimension", label: "Category" },
  { value: "measure", label: "Amount" },
  { value: "attribute", label: "Text" },
];

export function fieldRoleLabel(role: FieldRole | null): string | null {
  return FIELD_ROLE_OPTIONS.find((o) => o.value === role)?.label ?? null;
}

export const PII_OPTIONS: readonly { value: PiiAction; label: string; meaning: string }[] = [
  { value: "hide", label: "Hide", meaning: "Never used or shown" },
  { value: "mask", label: "Mask", meaning: "Shown partly, like 98•••••210" },
  { value: "allow_aggregate_only", label: "Count only", meaning: "Can be counted, never listed" },
  { value: "allow", label: "Show", meaning: "Shown in full" },
];

export const REJECT_REASONS: readonly { value: Schemas["RejectReason"]; label: string }[] = [
  { value: "wrong_name", label: "Wrong name" },
  { value: "wrong_meaning", label: "Wrong meaning" },
  { value: "wrong_table", label: "Wrong table" },
  { value: "not_used", label: "Not used by us" },
  { value: "other", label: "Other" },
];

/** "Leave it" on a data problem: not fixed. The contract has no own reason for it. */
export const LEAVE_IT: CardAction = { action: "reject", reason: "other", note: "Leave it as it is." };

export function isLeftAsIs(card: Card): boolean {
  return card.section === "issues" && card.status === "rejected";
}

/** The main button of a card, by tab (spec: "Looks right", "Fix it", "Confirm"). */
export function confirmLabel(card: Card): string {
  if (card.section === "business") return "Looks right";
  if (card.section === "issues") return "Save";
  return "Confirm";
}

// The backend names cards after the model (dataset, field); older data used table, column.
const TABLE_TYPES = new Set(["table", "dataset"]);
const COLUMN_TYPES = new Set(["column", "field", "value_mapping"]);

export function isTable(card: Card): boolean {
  return card.section === "tables" && TABLE_TYPES.has(card.object_type ?? "");
}

export function isColumn(card: Card): boolean {
  return card.section === "tables" && COLUMN_TYPES.has(card.object_type ?? "");
}

/**
 * Whether a column belongs to a table: by `details.table_id` (the table card's
 * object_id) or, failing that, by technical name ("dbo.t.col" under "dbo.t"). Business
 * reviewers get no technical names, so the id link is the one that works for them.
 */
export function belongsTo(column: Card, table: Card): boolean {
  const tableId = detail(column, "table_id");
  if (typeof tableId === "string" && table.object_id !== null) return tableId === table.object_id;
  const prefix = table.technical_name === null ? null : `${table.technical_name}.`;
  return prefix !== null && column.technical_name?.startsWith(prefix) === true;
}

export function columnsOf(table: Card, all: readonly Card[]): Card[] {
  return all.filter((c) => isColumn(c) && belongsTo(c, table));
}

/** Columns we can't place under any table (still shown, never hidden). */
export function looseColumns(all: readonly Card[]): Card[] {
  const tables = all.filter(isTable);
  return all.filter((c) => isColumn(c) && !tables.some((t) => belongsTo(c, t)));
}

const score = (card: Card) => card.impact?.score ?? 0;
const STATUS_RANK: Record<Schemas["ReviewState"], number> = {
  needs_you: 0,
  skipped: 1,
  rejected: 2,
  confirmed: 3,
  auto_approved: 4,
};

/** A tab's cards: misnamed tables first, then what needs you, each by impact. */
export function sortForTab(cards: readonly Card[]): Card[] {
  return [...cards].sort(
    (a, b) =>
      Number(isMisnamed(b)) - Number(isMisnamed(a)) ||
      STATUS_RANK[a.status] - STATUS_RANK[b.status] ||
      score(b) - score(a),
  );
}

/**
 * The guided queue (spec 5.3): highest impact first, related items together. Tabs are
 * ordered by their most important item; inside a tab misnamed tables lead, then impact.
 * Items skipped before come last.
 */
export function guidedOrder(cards: readonly Card[]): Card[] {
  const open = cards.filter((c) => c.status === "needs_you");
  const skipped = cards.filter((c) => c.status === "skipped");
  const top = new Map<Section, number>();
  for (const c of open) top.set(c.section, Math.max(top.get(c.section) ?? 0, score(c)));
  const sectionIndex = (s: Section) => SECTIONS.indexOf(s as ReviewSection);
  const order = (list: Card[]) =>
    [...list].sort(
      (a, b) =>
        (top.get(b.section) ?? 0) - (top.get(a.section) ?? 0) ||
        sectionIndex(a.section) - sectionIndex(b.section) ||
        Number(isMisnamed(b)) - Number(isMisnamed(a)) ||
        score(b) - score(a),
    );
  return [...order(open), ...order(skipped)];
}

export type Summary = Schemas["ReviewSummary"];

/** The live counts, from the cards on the page (optimistic changes included). */
export function summarise(cards: readonly Card[]): Summary {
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

/** What the card looks like right after an action, before the server answers. */
export function applyOptimistic(card: Card, body: CardAction): Card {
  switch (body.action) {
    case "confirm":
      return { ...card, status: "confirmed" };
    case "edit": {
      const details = { ...card.evidence.details };
      if (body.pii_action != null) details.pii_action = body.pii_action;
      if (body.field_role != null) details.field_role = body.field_role;
      if (body.synonyms != null) details.synonyms = body.synonyms;
      // Adding or removing a word on an open card only changes the words: the card stays
      // open until Confirm (the server does the same).
      const wordsOnly = body.title == null && body.proposal == null && body.field_role == null && body.pii_action == null;
      if (wordsOnly && (card.status === "needs_you" || card.status === "skipped")) {
        return { ...card, evidence: { ...card.evidence, details } };
      }
      return {
        ...card,
        status: "confirmed",
        edited: true,
        title: body.title ?? card.title,
        proposal: body.proposal ?? card.proposal,
        evidence: { ...card.evidence, details },
      };
    }
    case "reject":
      return { ...card, status: "rejected", reject_reason: body.reason };
    case "answer":
      return {
        ...card,
        status: "confirmed",
        answer: { option_id: body.option_id, other_value: body.other_value ?? null, per: body.per ?? null },
      };
    case "skip":
      return { ...card, status: "skipped" };
    case "undo":
      return card;
  }
}

export type ChartSpec = { title: string | null; labels: string[]; values: number[]; unit: string | null; summary: string | null };

/** evidence.chart as a small bar chart, if it has labels and values of the same length. */
export function chartSpec(card: Card): ChartSpec | null {
  const chart = card.evidence.chart;
  if (chart === null) return null;
  const labels = Array.isArray(chart.labels) ? chart.labels.filter((l): l is string => typeof l === "string") : [];
  const values = Array.isArray(chart.values) ? chart.values.filter((v): v is number => typeof v === "number") : [];
  const text = (v: unknown) => (typeof v === "string" && v !== "" ? v : null);
  if (labels.length === 0 || labels.length !== values.length) {
    const summary = text(chart.summary);
    return summary === null ? null : { title: text(chart.title), labels: [], values: [], unit: null, summary };
  }
  return { title: text(chart.title), labels, values, unit: text(chart.unit), summary: text(chart.summary) };
}

export function plural(n: number, one: string, many: string = `${one}s`): string {
  return `${new Intl.NumberFormat().format(n)} ${n === 1 ? one : many}`;
}

const PICKABLE_COLUMN_TYPES = new Set(["field", "column"]);

/** Column cards that point at a saved column, by name: what "Add …" forms let the user pick. */
export function pickableColumns(cards: readonly Card[]): Card[] {
  return cards
    .filter((c) => c.section === "tables" && PICKABLE_COLUMN_TYPES.has(c.object_type ?? "") && c.object_id !== null)
    .sort((a, b) => a.title.localeCompare(b.title));
}
