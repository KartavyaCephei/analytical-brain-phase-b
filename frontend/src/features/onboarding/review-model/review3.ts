/**
 * Pure helpers for Review 3 cards (Screen 5): who may act on each tab, the guided order
 * (questions first, then metrics that need you), what blocks submitting, and reading a
 * question card (its options, the saved answer and the optional details the backend may
 * send: subject, other_unit, count_unit, per).
 */
import type { Schemas } from "../../../api/client";
import type { Permission } from "../../auth/permissions";
import { plural, type Card } from "../review-understanding/cards";

export type Option = Schemas["CardOption"];
export type TimeScope = Schemas["TimeScope"];
type Section = Schemas["CardSection"];

/** Who may act on a card of each Review 3 tab (backend api/permissions.py). */
export const SECTION_PERMISSION_3: Partial<Record<Section, Permission>> = {
  questions: "review_model",
  metrics: "edit_metrics",
  rules: "edit_rules",
  joins: "review_model",
  levels: "review_model",
  drivers: "review_model",
};

/** The tabs whose items offer "Confirm all high-confidence". */
export const BULK_SECTIONS: readonly Section[] = ["metrics", "rules", "joins", "levels"];

export const SECTION_WORD: Partial<Record<Section, [string, string]>> = {
  questions: ["question", "questions"],
  metrics: ["metric", "metrics"],
  rules: ["business rule", "business rules"],
  joins: ["connection", "connections"],
  levels: ["chain of levels", "chains of levels"],
  drivers: ["driver", "drivers"],
};

const score = (card: Card) => card.impact?.score ?? 0;

export function isQuestion(card: Card): boolean {
  return card.kind === "question";
}

/** A question still needs an answer: not answered yet, or left for later. */
export function isOpenQuestion(card: Card): boolean {
  return isQuestion(card) && (card.status === "needs_you" || card.status === "skipped");
}

/** Highest impact first. */
export function byImpact(cards: readonly Card[]): Card[] {
  return [...cards].sort((a, b) => score(b) - score(a));
}

/** Questions by impact: open ones first, answered ones after them. */
export function sortQuestions(cards: readonly Card[]): Card[] {
  return [...cards].sort((a, b) => Number(isOpenQuestion(b)) - Number(isOpenQuestion(a)) || score(b) - score(a));
}

/** Spec Screen 5: the guided review covers the questions first, then metrics that need you. */
export function guidedOrder3(cards: readonly Card[]): Card[] {
  const open = (c: Card) => c.status === "needs_you";
  const questions = byImpact(cards.filter((c) => isQuestion(c) && open(c)));
  const metrics = byImpact(cards.filter((c) => !isQuestion(c) && c.section === "metrics" && open(c)));
  const skipped = byImpact(cards.filter((c) => (isQuestion(c) || c.section === "metrics") && c.status === "skipped"));
  return [...questions, ...metrics, ...skipped];
}

/** What stops the review from being submitted: open items and questions left for later. */
export function blocking(cards: readonly Card[]): Card[] {
  return cards.filter((c) => c.status === "needs_you" || (isQuestion(c) && c.status === "skipped"));
}

/** "4 connections and 1 chain of levels still need you." for open items outside the guided queue. */
export function othersText(cards: readonly Card[]): string | null {
  const counts = new Map<Section, number>();
  for (const c of cards) counts.set(c.section, (counts.get(c.section) ?? 0) + 1);
  const parts = [...counts].map(([section, n]) => {
    const [one, many] = SECTION_WORD[section] ?? ["item", "items"];
    return plural(n, one, many);
  });
  if (parts.length === 0) return null;
  const list = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1] ?? ""}`;
  return `${list ?? ""} still need${cards.length === 1 ? "s" : ""} you. Choose Review the rest to see them.`;
}

/* Question cards (spec 5.2). */

function detailText(card: Card, key: string): string | null {
  const value = card.evidence.details[key];
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** Short name for the saved line: "Active retailer = 20 or more scans per month". */
export function subject(card: Card): string {
  return detailText(card, "subject") ?? card.title;
}

/** The word after the "Other" box ("scans"). */
export function otherUnit(card: Card): string | null {
  return detailText(card, "other_unit");
}

/** What the live "Other" count counts ("active retailers"); null: no live count. */
export function countUnit(card: Card): string | null {
  return detailText(card, "count_unit");
}

export const TIME_SCOPES: readonly { value: TimeScope; label: string; per: string }[] = [
  { value: "per_month", label: "Month", per: "per month" },
  { value: "per_quarter", label: "Quarter", per: "per quarter" },
  { value: "per_year", label: "Year", per: "per year" },
  { value: "none", label: "Whole period", per: "over the whole period" },
];

function isTimeScope(value: unknown): value is TimeScope {
  return TIME_SCOPES.some((t) => t.value === value);
}

/** The question's default "Per:" choice; null when the question has no "Per:". */
export function defaultPer(card: Card): TimeScope | null {
  if (card.answer?.per != null) return card.answer.per;
  const value = card.evidence.details.per;
  return isTimeScope(value) ? value : null;
}

/** The option chosen before: the saved answer, else the one the data strongly suggests. */
export function startOption(card: Card): Option | null {
  const saved = card.answer === null ? undefined : card.options.find((o) => o.id === card.answer?.option_id);
  return saved ?? card.options.find((o) => o.suggested) ?? null;
}

/** "20 or more scans per month", "25 scans per month", "We don't use “active retailer”". */
export function answerText(card: Card): string | null {
  const answer = card.answer;
  if (answer === null) return null;
  const option = card.options.find((o) => o.id === answer.option_id);
  if (option === undefined) return null;
  if (option.kind === "not_used") return option.label;
  const unit = otherUnit(card);
  const base =
    option.kind === "other" ? [answer.other_value ?? "", unit].filter((p) => p !== null && p !== "").join(" ") : option.label;
  const per = answer.per === null ? undefined : TIME_SCOPES.find((t) => t.value === answer.per);
  return per === undefined ? base : `${base} ${per.per}`;
}
