/**
 * True only in `npm run dev` and in mock mode, never in a normal build (ASK-116). It opens, in "Explore", the case
 * screens and the pages that wait for their step: Dashboards and watchlist (16), Home (17). It also
 * shows the light/dark switch, which everybody gets in the round of step 16 (THM-3).
 *
 * Nowhere in this code, because no step builds them (D-5): root cause, forecast, demand slider, funnel, waterfall,
 * driver bars, "Contributors", "Outlook", "What drove this change?", "Project the next 90 days", "Explain change",
 * "Investigate".
 */
export const preview: boolean = import.meta.env.DEV || import.meta.env.MODE === "mocks";

/**
 * Parts that need a server part. `true`: open for everybody. `preview`: only in development, until the server part is
 * in the main version. Progress (step 13) is open.
 */
export const features = {
  /** Step 12. Its data is stored by step 14. */
  evidence: preview,
  /** Step 14: rail, drawer, all conversations, save, old chats. */
  history: preview,
};
