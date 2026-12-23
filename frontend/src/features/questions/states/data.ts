/** Made-up sample data. Totals and changes are calculated from these rows. */
export type Row = { name: string; value: number };

export const num = (n: number) => n.toLocaleString("en-GB");
export const euro = (n: number) => "€" + num(n);
export const total = (rows: Row[]) => rows.reduce((s, r) => s + r.value, 0);
export const change = (now: number, before: number) => {
  const p = (100 * (now - before)) / before;
  return (p > 0 ? "+" : p < 0 ? "−" : "") + Math.abs(p).toFixed(1) + "%";
};
const rows = (o: Record<string, number>): Row[] =>
  Object.entries(o).map(([name, value]) => ({ name, value }));

export const salesNov = rows({ North: 412000, South: 318000, East: 205000, West: 265000 });
export const salesOct = rows({ North: 430000, South: 340000, East: 215000, West: 265000 });
export const salesByMonth: Row[] = [
  ...rows({ June: 1140000, July: 1180000, August: 1165000, September: 1210000 }),
  { name: "October", value: total(salesOct) },
  { name: "November", value: total(salesNov) },
];
export const ordersNov = rows({ North: 5100, South: 3900, East: 2600, West: 3400 });
export const ordersOct = 15625;
export const unitsNov = rows({ "Range A": 18000, "Range B": 12000, "Range C": 6000 });
export const salesDec = rows({ North: 268000, South: 201000, East: 132000, "No region": 9000 });
export const targets = rows({ North: 390000, South: 340000, East: 200000, West: 220000 });

/** Region, then city, then store. Every higher level is the sum of its stores. */
export const stores = (
  [
    ["North", "Harbour", 96000, 84000],
    ["North", "Hillside", 70000, 62000],
    ["North", "Riverton", 55000, 45000],
    ["South", "Lakeside", 101000, 87000],
    ["South", "Meadow", 72000, 58000],
    ["East", "Stonegate", 66000, 49000],
    ["East", "Fairview", 51000, 39000],
    ["West", "Oakfield", 88000, 71000],
    ["West", "Brookton", 60000, 46000],
  ] as const
).flatMap(([region, city, first, second]) => [
  { region, city, store: city + " store 1", value: first },
  { region, city, store: city + " store 2", value: second },
]);
export const levels = ["region", "city", "store"] as const;

export const masked = [
  { name: "A*** K***", orders: 14, value: 8420 },
  { name: "A*** K***", orders: 9, value: 6150 },
  { name: "M*** R***", orders: 11, value: 5900 },
  { name: "S*** T***", orders: 8, value: 4730 },
  { name: "J*** P***", orders: 6, value: 3310 },
];

/** A hidden group has no value here at all, so no screen can leak it. */
export const smallGroup = 5;
export const returners: { name: string; value: number | null }[] = [
  { name: "North", value: 42 },
  { name: "South", value: 31 },
  { name: "East", value: null },
  { name: "West", value: 18 },
];

/** Percent. For the return rate, lower is better. */
export const returnRate: number = 3.8;
export const returnLimit: number = 3;
