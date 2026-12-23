import { describe, expect, it } from "vitest";
import { formatCount, formatDay, formatRelative } from "./format";

const NOW = Date.parse("2026-12-17T10:00:00Z");
const daysAgo = (days: number) => new Date(NOW - days * 86_400_000).toISOString();

describe("Screen 3 formatting", () => {
  it("formats row counts with the locale's separators, and a dash when unknown", () => {
    expect(formatCount(967_030, "en-US")).toBe("967,030");
    expect(formatCount(4_072_398, "en-IN")).toBe("40,72,398");
    expect(formatCount(0, "en-US")).toBe("0");
    expect(formatCount(null, "en-US")).toBe("—");
  });

  it("says how long ago a table changed, and a dash when unknown", () => {
    expect(formatRelative(daysAgo(2), NOW, "en-US")).toBe("2 days ago");
    expect(formatRelative(daysAgo(1), NOW, "en-US")).toBe("1 day ago");
    expect(formatRelative(daysAgo(95), NOW, "en-US")).toBe("3 months ago");
    expect(formatRelative(daysAgo(800), NOW, "en-US")).toBe("2 years ago");
    expect(formatRelative(new Date(NOW - 3 * 3_600_000).toISOString(), NOW, "en-US")).toBe("3 hours ago");
    expect(formatRelative(new Date(NOW - 30_000).toISOString(), NOW, "en-US")).toBe("Just now");
    expect(formatRelative(null, NOW, "en-US")).toBe("—");
  });

  it("writes a full day for the tooltip", () => {
    expect(formatDay("2026-12-16T08:00:00Z", "en-GB")).toBe("16 Dec 2026");
    expect(formatDay(null, "en-GB")).toBe("Not known");
  });
});
