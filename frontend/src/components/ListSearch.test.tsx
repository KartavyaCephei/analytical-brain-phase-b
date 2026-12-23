import { describe, expect, it } from "vitest";
import { matches } from "./matches";

describe("matches", () => {
  it("wants every typed word somewhere in the item, in any order and case", () => {
    expect(matches("", "Orders")).toBe(true);
    expect(matches("cust ORD", "Orders → Customers", null)).toBe(true);
    expect(matches("orders returns", "Orders → Customers")).toBe(false);
  });
});
