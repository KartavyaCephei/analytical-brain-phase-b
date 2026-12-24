/**
 * True only in `npm run dev` and in mock mode, never in a normal build (ASK-116). It opens, in "Explore", the case
 * screens.
 *
 * Nowhere in this code, because no step builds them (D-5): root cause, forecast, demand slider, funnel, waterfall,
 * driver bars, "Contributors", "Outlook", "What drove this change?", "Project the next 90 days", "Explain change",
 * "Investigate".
 */
export const preview: boolean = import.meta.env.DEV || import.meta.env.MODE === "mocks";

/** Parts that need a server part. */
export const features: Record<"evidence" | "history" | "charts" | "views" | "boards" | "watch" | "home", boolean> = {
  /** Step 12. */
  evidence: true,
  /** Step 14: rail, drawer, all conversations, save, old chats. */
  history: true,
  /** Step 18: treemap, heatmap, scatter, stacked columns. */
  charts: true,
  /** Step 15: pin button, extra blocks under an answer, sorted lists. */
  views: true,
  /** Step 16. */
  boards: true,
  watch: true,
  /** Step 17. */
  home: true,
};
