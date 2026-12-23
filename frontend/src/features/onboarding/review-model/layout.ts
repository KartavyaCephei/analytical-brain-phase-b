/**
 * A hub layout for "How tables connect" (no layout package). Tables that other tables point
 * to (the hubs: people, accounts, places) stand in the middle, one column to the right of
 * the furthest hub that points to them. Tables that only point out sit on both sides of the
 * hubs, each level with the hub it points to, so most lines stay short and flat. The same
 * model always draws the same picture.
 */

export type TableBox = { id: string; name: string };
export type Link = { from: string; to: string };
export type Side = "left" | "middle" | "right";
export type PlacedBox = TableBox & { column: number; row: number; side: Side; x: number; y: number };

export const BOX_WIDTH = 200;
export const BOX_HEIGHT = 56;
/** Room between columns for the lines. */
const COLUMN_GAP = 220;
const ROW_GAP = 28;
const ROW = BOX_HEIGHT + ROW_GAP;

function byName(a: TableBox, b: TableBox): number {
  return a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
}

export function layoutTables(tables: readonly TableBox[], links: readonly Link[]): PlacedBox[] {
  const sorted = [...tables].sort(byName);
  const ids = new Set(sorted.map((t) => t.id));
  const all = links
    .filter((l) => ids.has(l.from) && ids.has(l.to) && l.from !== l.to)
    .sort((a, b) => a.from.localeCompare(b.from) || a.to.localeCompare(b.to));
  // Links that would close a circle (two tables pointing at each other) are drawn but
  // never used to place tables; otherwise the circle pushes tables ever further right.
  const known: Link[] = [];
  const reaches = (start: string, goal: string): boolean => {
    const seen = new Set<string>();
    const stack = [start];
    while (stack.length > 0) {
      const at = stack.pop() ?? "";
      if (at === goal) return true;
      if (seen.has(at)) continue;
      seen.add(at);
      for (const l of known) if (l.from === at) stack.push(l.to);
    }
    return false;
  };
  for (const l of all) if (!reaches(l.to, l.from)) known.push(l);

  // Longest path from a table nothing points to.
  const column = new Map(sorted.map((t) => [t.id, 0]));
  for (let pass = 0; pass < sorted.length; pass += 1) {
    let changed = false;
    for (const { from, to } of known) {
      const next = (column.get(from) ?? 0) + 1;
      if (next > (column.get(to) ?? 0)) {
        column.set(to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }

  const linksOf = (id: string) => all.filter((l) => l.from === id || l.to === id).length;
  const hubColumns = new Map<number, TableBox[]>();
  const outer: TableBox[] = [];
  for (const t of sorted) {
    const c = column.get(t.id) ?? 0;
    if (c === 0) outer.push(t);
    else hubColumns.set(c, [...(hubColumns.get(c) ?? []), t]);
  }
  const lastHub = Math.max(0, ...hubColumns.keys());
  const tallest = Math.max(Math.ceil(outer.length / 2), ...[...hubColumns.values()].map((h) => h.length));
  const height = Math.max(1, tallest) * ROW;

  // Hubs: busiest first, spread evenly over the height so the side tables can line up.
  const placed: PlacedBox[] = [];
  const hubY = new Map<string, number>();
  for (const c of [...hubColumns.keys()].sort((a, b) => a - b)) {
    const hubs = [...(hubColumns.get(c) ?? [])].sort((a, b) => linksOf(b.id) - linksOf(a.id) || byName(a, b));
    const step = height / hubs.length;
    hubs.forEach((t, r) => {
      const y = Math.round(r * step + (step - ROW) / 2);
      hubY.set(t.id, y);
      placed.push({ ...t, column: c, row: r, side: "middle", x: c * (BOX_WIDTH + COLUMN_GAP), y });
    });
  }

  // Side tables: ordered by the height of the hubs they point to, then dealt left and right
  // in turn so both sides follow the hubs from top to bottom.
  const target = (id: string): number => {
    const ys = known.filter((l) => l.from === id && hubY.has(l.to)).map((l) => hubY.get(l.to) ?? 0);
    return ys.length === 0 ? Number.POSITIVE_INFINITY : ys.reduce((s, y) => s + y, 0) / ys.length;
  };
  const ordered = [...outer].sort((a, b) => {
    const ta = target(a.id);
    const tb = target(b.id);
    return ta === tb ? byName(a, b) : ta - tb;
  });
  const rightX = (lastHub + 1) * (BOX_WIDTH + COLUMN_GAP);
  ordered.forEach((t, i) => {
    const side: Side = i % 2 === 0 ? "left" : "right";
    const r = Math.floor(i / 2);
    placed.push({ ...t, column: 0, row: r, side, x: side === "left" ? 0 : rightX, y: r * ROW });
  });
  return placed;
}
