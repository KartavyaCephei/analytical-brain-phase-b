/**
 * True only in `npm run dev` and in mock mode, never in a normal build (ASK-116). It opens, in "Explore", the case
 * screens and the pages that wait for their step: Dashboards and watchlist (16), Home (17). It also shows the
 * light/dark switch, which everybody gets in the round of step 16 (THM-3).
 *
 * Nowhere in this code, because no step builds them (D-5): root cause, forecast, demand slider, funnel, waterfall,
 * driver bars, "Contributors", "Outlook", "What drove this change?", "Project the next 90 days", "Explain change",
 * "Investigate".
 */
export const preview: boolean = import.meta.env.DEV || import.meta.env.MODE === "mocks";

/** Parts that need a server part. `preview`: only in development, until that server part is on GitHub. */
export const features: Record<"evidence" | "history" | "charts" | "views" | "boards" | "watch", boolean> = {
  /** Step 12. */
  evidence: true,
  /** Step 14: rail, drawer, all conversations, save, old chats. */
  history: true,
  /** Step 18: treemap, heatmap, scatter, stacked columns. Closed: their data as a table. */
  charts: preview,
  /** Step 15: pin button, extra blocks under an answer, sorted lists. */
  views: preview,
  /** Step 16. */
  boards: preview,
  watch: preview,
};
