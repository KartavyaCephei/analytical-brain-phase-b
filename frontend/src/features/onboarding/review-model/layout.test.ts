import { describe, expect, it } from "vitest";
import { layoutTables, type Link } from "./layout";

const link = (from: string, to: string): Link => ({ from, to });

describe("layoutTables", () => {
  it("puts tables in columns: each table one column right of the tables that point to it", () => {
    const boxes = layoutTables(
      [
        { id: "orders", name: "Orders" },
        { id: "retailers", name: "Retailers" },
        { id: "distributors", name: "Distributors" },
        { id: "scans", name: "Scans" },
      ],
      [link("orders", "retailers"), link("scans", "retailers"), link("retailers", "distributors")],
    );
    const column = Object.fromEntries(boxes.map((b) => [b.id, b.column]));
    expect(column).toEqual({ orders: 0, scans: 0, retailers: 1, distributors: 2 });
  });

  it("gives the same positions whatever order the input comes in", () => {
    const tables = [
      { id: "a", name: "A" },
      { id: "b", name: "B" },
      { id: "c", name: "C" },
      { id: "d", name: "D" },
    ];
    const links = [link("a", "c"), link("b", "d"), link("a", "d")];
    const first = layoutTables(tables, links);
    const second = layoutTables([...tables].reverse(), [...links].reverse());
    const byId = (list: typeof first) => Object.fromEntries(list.map((b) => [b.id, [b.x, b.y]]));
    expect(byId(second)).toEqual(byId(first));
  });

  it("never overlaps two boxes", () => {
    const tables = Array.from({ length: 8 }, (_, i) => ({ id: `t${String(i)}`, name: `Table ${String(i)}` }));
    const links = tables.slice(1).map((t) => link("t0", t.id));
    const boxes = layoutTables(tables, links);
    const spots = new Set(boxes.map((b) => `${String(b.x)},${String(b.y)}`));
    expect(spots.size).toBe(boxes.length);
  });

  it("survives connections that go round in a circle", () => {
    const boxes = layoutTables(
      [
        { id: "a", name: "A" },
        { id: "b", name: "B" },
      ],
      [link("a", "b"), link("b", "a")],
    );
    expect(boxes).toHaveLength(2);
    expect(new Set(boxes.map(b => b.column)).size).toBe(2);
    expect(boxes.every((b) => Number.isFinite(b.x) && Number.isFinite(b.y))).toBe(true);
  });
});
