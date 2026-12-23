/** The 7 user-facing steps in 4 groups (Onboarding_Screens_Spec.md section 4). */
import type { Schemas } from "../api/client";

type Stage = Schemas["OnboardingStage"];

export type Step = { key: string; label: string; route: string | null };
export type StepGroup = { label: string; steps: readonly Step[] };

export const STEP_GROUPS: readonly StepGroup[] = [
  {
    label: "Setup",
    steps: [
      { key: "company", label: "Company", route: "/onboarding/company" },
      { key: "connect", label: "Connect", route: "/onboarding/connect" },
      { key: "choose", label: "Choose data", route: "/onboarding/choose-data" },
    ],
  },
  { label: "Understand", steps: [{ key: "understand", label: "Check our understanding", route: "/onboarding/check-understanding" }] },
  { label: "Model", steps: [{ key: "logic", label: "Confirm business logic", route: "/onboarding/confirm-logic" }] },
  {
    label: "Go live",
    steps: [
      { key: "numbers", label: "Check numbers", route: "/onboarding/check-numbers" },
      { key: "ready", label: "Ready", route: "/onboarding/ready" },
    ],
  },
];

export const STEPS: readonly Step[] = STEP_GROUPS.flatMap((g) => g.steps);

/** Which step the user is on for each stage (the Working screen belongs to the next review). */
const CURRENT: Record<Stage, number> = {
  company: 0,
  connection: 1,
  review_1: 2,
  understanding: 3,
  review_2: 3,
  modeling: 4,
  review_3: 4,
  validating: 5,
  published: 6,
};

export function currentStepIndex(stage: Stage): number {
  return CURRENT[stage];
}

/** Where "/" sends the user for each stage. Later reviews come with their own cards. */
export function routeForStage(stage: Stage): string {
  if (stage === "company") return "/onboarding/company";
  if (stage === "connection") return "/onboarding/connect";
  if (stage === "review_1") return "/onboarding/choose-data";
  if (stage === "review_2") return "/onboarding/check-understanding";
  if (stage === "review_3") return "/onboarding/confirm-logic";
  if (stage === "published") return "/onboarding/ready";
  if (stage === "validating") return "/onboarding/check-numbers";
  // While we analyse (and while the model is built): the Working screen.
  return "/onboarding/working";
}
