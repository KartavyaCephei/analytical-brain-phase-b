import { describe, expect, it } from "vitest";

import { type Card, applyOptimistic, columnsOf, isColumn, isTable, looseColumns } from "./cards";

function card(object_type: string, technical_name: string): Card {
  return { section: "tables", object_type, technical_name, object_id: technical_name, evidence: { details: {} } } as unknown as Card;
}

describe("table and column cards", () => {
  // The backend names review cards after the model: dataset (a table) and field (a column).
  const table = card("dataset", "public.orders");
  const column = card("field", "public.orders.amount");
  const mapping = card("value_mapping", "public.orders.status");

  it("treats dataset cards as tables and field cards as columns", () => {
    expect(isTable(table)).toBe(true);
    expect(isColumn(column)).toBe(true);
    expect(isColumn(mapping)).toBe(true);
  });

  it("puts a table's field cards under it", () => {
    const all = [table, column, mapping];
    expect(columnsOf(table, all)).toEqual([column, mapping]);
    expect(looseColumns(all)).toEqual([]);
  });

  it("still accepts the table and column names", () => {
    expect(isTable(card("table", "public.t"))).toBe(true);
    expect(isColumn(card("column", "public.t.c"))).toBe(true);
  });
});

describe("applyOptimistic", () => {
  it("adding or removing a word keeps an open card open; a real edit confirms it", () => {
    const open: Card = { ...card("glossary_term", "t"), status: "needs_you" };
    const words = applyOptimistic(open, { action: "edit", synonyms: ["sell-in"] });
    expect(words.status).toBe("needs_you");
    expect(words.evidence.details.synonyms).toEqual(["sell-in"]);
    expect(applyOptimistic(open, { action: "edit", title: "New" }).status).toBe("confirmed");
  });
});
