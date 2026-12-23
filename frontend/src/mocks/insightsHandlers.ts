// Mock handler for GET /insights/day1 (Screen 7, B5.4). Spread into `handlers` in handlers.ts.
// Content: `?insights=preparing|empty|error` in the page address when the mocks start, or
// setInsightsVariant() in tests.
import { delay, http, HttpResponse, type RequestHandler } from "msw";
import { errorBody } from "./data";
import { insightsContent, isInsightsVariant, type InsightsVariant } from "./insightsData";

function variantFromAddress(): InsightsVariant {
  const search = typeof window === "undefined" ? "" : window.location.search;
  const value = new URLSearchParams(search).get("insights");
  return isInsightsVariant(value) ? value : "default";
}

let variant: InsightsVariant = variantFromAddress();

/** Answer with this content until the next call (tests reset to "default"). */
export function setInsightsVariant(next: InsightsVariant): void {
  variant = next;
}

export const insightsHandlers: RequestHandler[] = [
  http.get("*/api/insights/day1", async () => {
    await delay();
    if (variant === "error") {
      return HttpResponse.json(errorBody("unavailable", "Insights are not available right now."), { status: 503 });
    }
    return HttpResponse.json(insightsContent(variant));
  }),
];
