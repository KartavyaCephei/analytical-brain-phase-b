/**
 * Bodies that docs/contracts/ui-openapi.json does not have yet, from the spec (6.1, 6.2) and the changes of the lead
 * (24 Dec 2026). When the server part of a step is in the main version, its types move to `Schemas`.
 */
import type { Kind } from "../features/questions/charts/data";

/** GET /turns/{turn_id}/cards/{card_id}/extras */
export type Extras = { blocks: { view_id: string; title: string; load: "now" | "on_open" }[] };

export type BoardSummary = {
  board_id: string;
  title: string;
  block_count: number;
  edited_text: string;
  pinned: boolean;
  start_page: boolean;
  preview: { view_id: string; title: string }[];
};
/**
 * PROPOSED by the screens (24 Dec 2026), not in the spec: which standard blocks and value filters an area offers, as
 * `options.areas` of the watchlist. `kind`: a standard kind of SAV-11. Without `options`: no "Add a block" and no value
 * filter. The values of a filter come from GET /values.
 */
export type BoardOptions = {
  areas: { area: string; label: string; kinds: { kind: string; label: string }[]; filters: { dimension: string; label: string }[] }[];
};
export type BoardList = { boards: BoardSummary[]; options?: BoardOptions | null };
/** GET /values */
export type Values = { label: string; values: { value: string; label: string }[]; truncated: boolean };

/** `tile_id` is made by the server when it is empty. */
export type Tile = { tile_id: string; view_id: string; chart_kind?: Kind | null; wide: boolean };
export type BoardBody = { title: string; tiles: Tile[] };
export type Board = BoardBody & { board_id: string; revision: number; pinned: boolean; start_page: boolean };

/** A rule that the user may no longer see has null in all fields between `rule_id` and `enabled`, but `above`. */
export type Rule = {
  rule_id: string;
  area: string | null;
  measure: string | null;
  measure_label: string | null;
  scope_value: string | null;
  scope_label: string | null;
  above: boolean;
  limit: number | null;
  limit_text: string | null;
  unit_label: string | null;
  enabled: boolean;
};
export type RuleOptions = {
  measures: { area: string; measure: string; label: string; unit_label: string }[];
  /** Without `scope_label` the area has no choice of a value. */
  areas: { area: string; scope_label: string | null; scopes: { value: string; label: string }[] }[];
};
/** The limit is the number that the user typed: 12 for 12 %. The server converts it. */
export type RuleBody = { area: string; measure: string; scope_value: string | null; above: boolean; limit: number; enabled: boolean };
/** Positions are fractions of the bar, 0 to 1. */
export type RuleCheck = {
  rule_id: string;
  state: "within" | "triggered" | "paused" | "no_data" | "unavailable";
  value_text?: string | null;
  difference_text?: string | null;
  value_position?: number | null;
  limit_position?: number | null;
  message?: string | null;
};
export type WatchCheck = { period_text: string; outside_count: number; rules: RuleCheck[] };
