/**
 * Who may do what: a copy of the backend's role map (api/permissions.py, playbook 12b
 * decision #2; Onboarding_Screens_Spec.md section 16). The backend still checks every
 * request (403 "forbidden"); the screens use this only to show what a role can't change.
 */
import { ApiError, type Schemas } from "../../api/client";

export type Role = Schemas["UserRole"];

export type Permission =
  | "view"
  | "invite_users"
  | "publish"
  | "edit_company"
  | "manage_connection"
  | "select_tables"
  | "review_tables"
  | "review_privacy"
  | "show_personal_data"
  | "review_data_problems"
  | "check_numbers"
  | "review_meanings"
  | "edit_rules"
  | "edit_metrics"
  | "review_model";

const DATA_OWNER: readonly Permission[] = [
  "view",
  "manage_connection",
  "select_tables",
  "review_tables",
  "review_privacy",
  "show_personal_data",
  "review_data_problems",
  "check_numbers",
];

const BUSINESS_REVIEWER: readonly Permission[] = [
  "view",
  "edit_company",
  "review_meanings",
  "edit_rules",
  "edit_metrics",
  "review_model",
];

const ROLE_PERMISSIONS: Record<Exclude<Role, "admin">, ReadonlySet<Permission>> = {
  data_owner: new Set(DATA_OWNER),
  business_reviewer: new Set(BUSINESS_REVIEWER),
  viewer: new Set<Permission>(["view"]),
};

export function can(role: Role, permission: Permission): boolean {
  return role === "admin" || ROLE_PERMISSIONS[role].has(permission);
}

export const ROLE_LABEL: Record<Role, string> = {
  admin: "Admin",
  data_owner: "Data owner",
  business_reviewer: "Business reviewer",
  viewer: "Viewer",
};

/** What a save shows when the backend answers 403 "forbidden". */
export const FORBIDDEN_MESSAGE = "Your role can't do this. Ask your admin.";

export function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}
