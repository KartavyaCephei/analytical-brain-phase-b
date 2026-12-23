/** Words for what moves a number (spec section 19: every chart has a text summary). */
import type { Schemas } from "../../../../api/client";
import { formatPct } from "../format";

type Dimension = Schemas["DriverDimension"];

/** Share (0 to 1) as a percentage with at most one decimal: 0.463 → 46.3. */
export function percent(share: number): number {
  return Math.round(share * 1000) / 10;
}

/** "Zone accounts for 52% of the ups and downs in Tertiary Volume, Product group 21% and Area sales manager 17%." */
export function driverSummary(metricName: string, dimensions: readonly Dimension[]): string {
  const [first, ...rest] = dimensions;
  if (first === undefined) return "";
  const head = `${first.name} accounts for ${formatPct(percent(first.share))} of the ups and downs in ${metricName}`;
  const others = rest.map((d) => `${d.name} ${formatPct(percent(d.share))}`);
  const last = others.pop();
  if (last === undefined) return `${head}.`;
  return `${[head, ...others].join(", ")} and ${last}.`;
}

const FRACTIONS: readonly [number, string][] = [
  [1 / 4, "about a quarter"],
  [1 / 3, "about a third"],
  [1 / 2, "about half"],
  [2 / 3, "about two thirds"],
  [3 / 4, "about three quarters"],
];

/** A share in everyday words when it is close to a simple fraction ("about half"), else "21%". */
export function shareWords(share: number): string {
  const near = FRACTIONS.find(([f]) => Math.abs(share - f) <= 0.04);
  return near === undefined ? formatPct(percent(share)) : near[1];
}
