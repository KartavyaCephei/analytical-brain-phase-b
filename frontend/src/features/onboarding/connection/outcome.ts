/**
 * Turning the read-only check (A1.4's ReadOnlyReport) into what Screen 2 shows: the
 * checklist, and which message and next step to give when something failed.
 */
import { ApiError, type Schemas } from "../../../api/client";
import type { ChecklistItem, CheckState } from "../../../components/Checklist";

type Report = Schemas["ReadOnlyReport"];

export type Outcome =
  | "connected"
  | "unreachable"
  | "wrong-login"
  | "login-timeout"
  | "write-access"
  | "no-tables"
  | "unavailable"
  | "forbidden"
  | "failed";

function passed(report: Report, name: Schemas["CheckName"]): boolean | null {
  const check = report.checks.find((c) => c.name === name);
  return check === undefined ? null : check.passed;
}

export function outcomeOf(report: Report): Outcome {
  if (passed(report, "reachable") === false) return "unreachable";
  if (passed(report, "login") === false) return "wrong-login";
  if (!report.read_only) return "write-access";
  if (report.tables_visible === 0) return "no-tables";
  return "connected";
}

/** A failed request: "can't connect" (422), "check could not run" (503), role refused (403), or else. */
export function outcomeOfError(error: unknown): Outcome {
  if (error instanceof ApiError && error.status === 403) return "forbidden";
  if (error instanceof ApiError && error.code === "connection_failed")
    return "unreachable";
  if (error instanceof ApiError && error.code === "login_timeout")
    return "login-timeout";
  if (error instanceof ApiError && error.code === "check_unavailable")
    return "unavailable";
  return "failed";
}

export function checklistOf(
  report: Report,
  formatCount: (n: number) => string,
): ChecklistItem[] {
  const reached = passed(report, "reachable") !== false;
  const signedIn = reached && passed(report, "login") !== false;
  const after = (ok: boolean, earlier: boolean): CheckState =>
    !earlier ? "skipped" : ok ? "ok" : "fail";
  const tables = report.tables_visible;
  return [
    {
      key: "reachable",
      label: "Reached the server",
      state: reached ? "ok" : "fail",
    },
    { key: "login", label: "Signed in", state: after(signedIn, reached) },
    {
      key: "read-only",
      label: report.read_only
        ? "Read-only access confirmed — this account cannot change data"
        : signedIn
          ? "This account can change data"
          : "Read-only access",
      state: after(report.read_only, signedIn),
    },
    {
      key: "tables",
      label: !report.read_only
        ? "Tables"
        : tables === 0
          ? "Found no tables"
          : `Found ${formatCount(tables)} ${tables === 1 ? "table" : "tables"}`,
      state: after(tables > 0, signedIn && report.read_only),
    },
  ];
}
