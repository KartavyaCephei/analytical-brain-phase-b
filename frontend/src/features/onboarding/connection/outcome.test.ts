import { describe, expect, it } from "vitest";
import { ApiError } from "../../../api/client";
import { mockReport } from "../../../mocks/data";
import { checklistOf, outcomeOf, outcomeOfError } from "./outcome";
import { postgresReadOnlyScript } from "./readOnlyScript";

const count = (n: number) => n.toLocaleString("en-US");

describe("read-only check outcome", () => {
  it.each([
    ["ok", "connected"],
    ["write-access", "write-access"],
    ["unreachable", "unreachable"],
    ["wrong-login", "wrong-login"],
    ["no-tables", "no-tables"],
  ] as const)("%s report -> %s", (scenario, outcome) => {
    expect(outcomeOf(mockReport(scenario))).toBe(outcome);
  });

  it("maps API errors to what the user can do", () => {
    expect(
      outcomeOfError(new ApiError(422, "connection_failed", "x", null)),
    ).toBe("unreachable");
    expect(
      outcomeOfError(new ApiError(503, "check_unavailable", "x", null)),
    ).toBe("unavailable");
    expect(outcomeOfError(new ApiError(403, "forbidden", "x", null))).toBe(
      "forbidden",
    );
    expect(outcomeOfError(new ApiError(0, "network", "x", null))).toBe(
      "failed",
    );
    expect(outcomeOfError(new Error("boom"))).toBe("failed");
  });

  it("checklist: every check passed", () => {
    expect(
      checklistOf(mockReport("ok"), count).map((i) => [i.label, i.state]),
    ).toEqual([
      ["Reached the server", "ok"],
      ["Signed in", "ok"],
      ["Read-only access confirmed — this account cannot change data", "ok"],
      ["Found 146 tables", "ok"],
    ]);
  });

  it("checklist: later checks are not run after the server cannot be reached", () => {
    expect(
      checklistOf(mockReport("unreachable"), count).map((i) => i.state),
    ).toEqual(["fail", "skipped", "skipped", "skipped"]);
  });

  it("checklist: write access fails the read-only line", () => {
    const items = checklistOf(mockReport("write-access"), count);
    expect(items[2]).toMatchObject({
      label: "This account can change data",
      state: "fail",
    });
    expect(items[3]?.state).toBe("skipped");
  });

  it("checklist: no tables visible", () => {
    expect(checklistOf(mockReport("no-tables"), count)[3]).toMatchObject({
      label: "Found no tables",
      state: "fail",
    });
  });
});

describe("read-only script", () => {
  it("uses the database name from the form when it is a plain name", () => {
    expect(postgresReadOnlyScript(" analytics ")).toContain(
      "GRANT CONNECT ON DATABASE analytics TO",
    );
  });

  it("never puts anything but a plain name into the script", () => {
    expect(postgresReadOnlyScript("x; DROP TABLE y")).toContain(
      "ON DATABASE your_database TO",
    );
    expect(postgresReadOnlyScript("")).toContain(
      "ON DATABASE your_database TO",
    );
  });
});
