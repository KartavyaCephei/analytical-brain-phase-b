/** Mock mode in the browser (`npm run dev:mocks`, Playwright): the API is answered by MSW. */
import { setupWorker } from "msw/browser";
import type { Schemas } from "../api/client";
import { isRole, isScenario } from "./data";
import { handlers, mockState, resetReviewCards } from "./handlers";
import { isCardsVariant } from "./reviewCards";

const STAGES: readonly Schemas["OnboardingStage"][] = [
  "company", "connection", "review_1", "understanding", "review_2", "modeling", "review_3", "validating", "published",
];

function isStage(value: string | null): value is Schemas["OnboardingStage"] {
  return value !== null && (STAGES as readonly string[]).includes(value);
}

export async function startMocks(): Promise<void> {
  const params = new URLSearchParams(window.location.search);
  // ?scenario=... includes the sign-in ones: signed-out, session-expired, auth-unavailable.
  const scenario = params.get("scenario");
  if (isScenario(scenario)) mockState.scenario = scenario;
  // ?scenario=review-2 opens Screen 4 (Check our understanding) straight away.
  if (scenario === "review-2") mockState.stage = "review_2";
  // ?stage=review_2 (any stage) starts there; it can be combined with ?scenario=save-fails.
  const stage = params.get("stage");
  if (isStage(stage)) mockState.stage = stage;
  // ?cards=empty | in-progress | answered: which Review 2 cards to start from.
  const cards = params.get("cards");
  if (isCardsVariant(cards)) resetReviewCards(cards);
  // ?role=data_owner (or business_reviewer, viewer): the signed-in user's role; default admin.
  const role = params.get("role");
  if (isRole(role)) mockState.role = role;
  await setupWorker(...handlers).start({ onUnhandledFrame: "bypass", quiet: true });
}
