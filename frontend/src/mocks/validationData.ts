// Mock data for Screen 6 (Check the numbers): what "our number" is for each metric, and how the
// checks behave, the way the backend's validation run would answer. Shapes come from the API types.
import type { Schemas } from "../api/client";
import { METRIC_IDS } from "./modelData";

type Check = Schemas["NumberCheck"];

/** The number our model calculates per metric (the same for every month in the mock). */
export const OUR_NUMBERS: Record<string, number> = {
  [METRIC_IDS.salesValue]: 412_300_000,
  [METRIC_IDS.tertiaryVolume]: 4_210_000,
  [METRIC_IDS.activeRetailers]: 41_230,
  [METRIC_IDS.confirmedOrders]: 9_800,
};
const FALLBACK_NUMBER = 1_000;
export const TOLERANCE_PCT = 1;
export const MAX_ATTEMPTS = 3;

export const FIX_ID = "f1x00000-0001-4d00-8000-000000000001";
const FIX_REASON =
  "Your reports exclude scans marked as junk (Garbage flag = Y). These are 130,000 scans in the month.";
const FIX_TEXT = "exclude junk scans from Tertiary Volume";

export type MockCase = {
  id: string;
  metric_id: string;
  period_start: string;
  period_end: string;
  expected: number;
  /** The fix for this case was applied: its number now matches. */
  fixed: boolean;
};

export function toValidationCase(c: MockCase): Schemas["ValidationCase"] {
  return {
    id: c.id,
    tenant_id: "mock-tenant",
    metric_id: c.metric_id,
    period_start: c.period_start,
    period_end: c.period_end,
    filters: null,
    expected_value: String(c.expected),
    tolerance_pct: String(TOLERANCE_PCT),
    source: null,
  };
}

/** The finished check of one case. */
export function finishedCheck(c: MockCase): Check {
  const ours = c.fixed ? c.expected : (OUR_NUMBERS[c.metric_id] ?? FALLBACK_NUMBER);
  const variance = c.expected === 0 ? 0 : ((ours - c.expected) / c.expected) * 100;
  const matches = Math.abs(variance) <= TOLERANCE_PCT;
  const fixable = !matches && c.metric_id === METRIC_IDS.tertiaryVolume;
  return {
    case_id: c.id,
    metric_id: c.metric_id,
    period_start: c.period_start,
    period_end: c.period_end,
    expected_value: String(c.expected),
    actual_value: String(ours),
    variance_pct: Math.round(variance * 10) / 10,
    state: matches ? "matches" : "differs",
    attempts: matches ? 0 : fixable ? 1 : MAX_ATTEMPTS,
    reason: fixable ? FIX_REASON : null,
    fix: fixable
      ? { id: FIX_ID, probe: "junk_rows", explanation: FIX_TEXT, value_with_fix: String(c.expected) }
      : null,
  };
}

export function checkingCheck(c: MockCase): Check {
  return {
    ...finishedCheck(c),
    actual_value: null,
    variance_pct: null,
    state: "checking",
    attempts: 0,
    reason: null,
    fix: null,
  };
}
