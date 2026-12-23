/**
 * Screen 6 (Check the numbers): numbers we calculate ourselves for the user to confirm.
 * GET/POST /validation/computed, POST /validation/computed/add, PATCH /validation/computed/{id}.
 *
 * The types are local until the contract (openapi.yaml / schema.d.ts) is regenerated;
 * the calls go through the same client (token, sign-in again) as every other call.
 */
import { useQuery } from "@tanstack/react-query";
import type { Client } from "openapi-fetch";
import { api, unwrap } from "./client";

export type CheckDecision = "pending" | "confirmed" | "flagged";
export type TrendPoint = { period: string; value: string | null };

export type ComputedCheck = {
  case_id: string;
  metric_id: string;
  metric_name: string;
  period_start: string;
  period_end: string;
  value: string | null;
  unit: string | null;
  trend: TrendPoint[];
  decision: CheckDecision;
  reason: string | null;
  user_value: string | null;
};

export type ComputedCheckPage = {
  items: ComputedCheck[];
  confirmed: number;
  flagged: number;
  needed: number;
  can_publish: boolean;
};

export type CalculateBody = { metric_ids?: string[] | null };
export type AddNumberBody = { metric_id: string; period_start: string };
export type DecisionBody = {
  decision: "confirm" | "flag";
  reason?: string | null;
  user_value?: number | null;
};

type NoParams = { query?: never; header?: never; path?: never; cookie?: never };
type IdParams = { query?: never; header?: never; path: { id: string }; cookie?: never };
type Json<T> = { content: { "application/json": T } };
type Ok = { 200: Json<ComputedCheckPage> };

type CheckPaths = {
  "/validation/computed": {
    parameters: NoParams;
    get: { parameters: NoParams; responses: Ok };
    post: { parameters: NoParams; requestBody: Json<CalculateBody | null>; responses: Ok };
  };
  "/validation/computed/add": {
    parameters: NoParams;
    post: { parameters: NoParams; requestBody: Json<AddNumberBody>; responses: Ok };
  };
  "/validation/computed/{id}": {
    parameters: IdParams;
    patch: { parameters: IdParams; requestBody: Json<DecisionBody>; responses: Ok };
  };
};

const checks = api as unknown as Client<CheckPaths>;

export const computedChecksKey = ["validation", "computed"] as const;

export function fetchComputedChecks(): Promise<ComputedCheckPage> {
  return unwrap(checks.GET("/validation/computed"));
}

export function useComputedChecks() {
  return useQuery({ queryKey: computedChecksKey, queryFn: fetchComputedChecks });
}

/** Choose 3–5 metrics and calculate the latest complete month (replaces earlier checks). */
export function calculateNumbers(metricIds?: string[]): Promise<ComputedCheckPage> {
  return unwrap(
    checks.POST("/validation/computed", { body: metricIds === undefined ? null : { metric_ids: metricIds } }),
  );
}

/** Calculate one more metric for a month the user chooses. */
export function addComputedNumber(body: AddNumberBody): Promise<ComputedCheckPage> {
  return unwrap(checks.POST("/validation/computed/add", { body }));
}

/** "Looks right" (confirm) or "Not right" (flag); either can be changed later. */
export function answerComputedNumber(caseId: string, body: DecisionBody): Promise<ComputedCheckPage> {
  return unwrap(checks.PATCH("/validation/computed/{id}", { params: { path: { id: caseId } }, body }));
}
