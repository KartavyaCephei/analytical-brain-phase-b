/** Words and checks for the Review 3 events tab and the RCA sheet (O4). */
import type { Schemas } from "../../../api/client";
import type { PillStatus } from "../../../components/StatusPill";

export const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"] as const;

export type Kind = Schemas["EventKind"];
export type Effect = Schemas["EventEffect"];

export const KIND_TEXT: Record<Kind, string> = {
  festival: "Festival",
  price_change: "Price change",
  weather: "Weather",
  supply: "Supply",
  promotion: "Promotion",
  other: "Other",
};
export const EFFECT_TEXT: Record<Effect, string> = {
  increase: "Pushes numbers up",
  decrease: "Pushes numbers down",
  either: "Could go either way",
};
export const PILL: Record<Schemas["ItemStatus"], PillStatus> = {
  proposed: "needs_you",
  approved: "confirmed",
  rejected: "rejected",
  superseded: "skipped",
};
export const NAME_MAX = 200;

export type EventForm = { name: string; kind: Kind; start_date: string; end_date: string; expected_effect: Effect };
export const EMPTY_EVENT: EventForm = { name: "", kind: "festival", start_date: "", end_date: "", expected_effect: "increase" };

/** What is wrong with the form, field by field (empty: nothing). */
export function eventErrors(form: EventForm): Partial<Record<keyof EventForm, string>> {
  const errors: Partial<Record<keyof EventForm, string>> = {};
  if (form.name.trim() === "") errors.name = "Give the event a name.";
  if (form.start_date === "") errors.start_date = "Pick a start date.";
  if (form.end_date === "") errors.end_date = "Pick an end date.";
  else if (form.start_date !== "" && form.end_date < form.start_date) errors.end_date = "The end date can't be before the start date.";
  return errors;
}

