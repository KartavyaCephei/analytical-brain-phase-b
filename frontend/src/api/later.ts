/** Types that docs/contracts/ui-openapi.json does not have yet. Remove each one when it is there. */
import type { Schemas } from "./client";

/**
 * Accepted by the lead (24 Dec 2026), server part under way: which standard blocks and value filters an area offers.
 * `kind`: a standard kind of SAV-11. Without `options`: no "Add a block" and no value filter. The values of a filter
 * come from GET /values.
 */
export type BoardOptions = {
  areas: { area: string; label: string; kinds: { kind: string; label: string }[]; filters: { dimension: string; label: string }[] }[];
};
export type BoardList = Schemas["BoardList"] & { options?: BoardOptions | null };
