import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const files = readdirSync("src", { recursive: true, encoding: "utf8" })
  .map((f) => f.replaceAll("\\", "/"))
  .filter((f) => /\.(ts|tsx|css)$/.test(f) && !/^(mocks|test)\//.test(f) && !/\.test\.tsx?$/.test(f) && f !== "api/schema.d.ts");
const sources = files.map((name) => ({ name, text: readFileSync(join("src", name), "utf8") }));

function found(pattern: RegExp, skip: string[] = []) {
  return sources.flatMap(({ name, text }) =>
    skip.includes(name) ? [] : text.split("\n").flatMap((line, i) => (pattern.test(line) ? [`${name}:${String(i + 1)}: ${line.trim()}`] : [])),
  );
}

it("reads the product code", () => {
  expect(files).toContain("features/questions/answer/AnswerCard.tsx");
  expect(files.length).toBeGreaterThan(30);
});

it("D-4, UI-3: has no sample name, currency sign, KPI list or number formatting", () => {
  expect(found(/toLocaleString|toLocaleDateString|Intl\.|toFixed|toPrecision/)).toEqual([]);
  expect(found(/[€₹£¥]|\bINR\b|\bEUR\b|\bUSD\b|\blakh\b|\bcrore\b/i)).toEqual([]);
  expect(found(/India|Maharashtra|Karnataka|Gujarat|Delhi|Lighting|Cables|Switches|Example Stores|Harbour|Range A/)).toEqual([]);
  expect(found(/net sales|revenue|gross profit|order value|sample data/i)).toEqual([]);
});

it("D-5: names no hidden feature on the screen", () => {
  const words = /root cause|forecast|project the next|what drove|explain change|investigate|contributors|outlook|funnel|waterfall|driver|demand shift/i;
  expect(found(words, ["features/questions/shell/features.ts"])).toEqual([]);
});

// `slate` is a name of theme.css.
it("THM-1: has literal colours only in theme.css", () => {
  expect(found(/#[0-9a-f]{3,8}\b(?!["'`]?\s*\+)|\brgba?\(|\bhsl\(/i, ["styles/theme.css", "styles/index.css"])).toEqual([]);
  expect(found(/\b(bg|text|border|from|to|fill|stroke)-(white|black|neutral|gray|red|green|blue)(-\d+)?\b(?!-)|\b(bg|text|border)-slate-\d/, ["styles/theme.css"])).toEqual([]);
});

it("BLD-9: puts no HTML from data on the page", () => {
  expect(found(/dangerouslySetInnerHTML|innerHTML|insertAdjacentHTML/)).toEqual([]);
});

it("UI-7: keeps only the style choice in localStorage", () => {
  expect(found(/localStorage\.setItem/).map((x) => x.split(":")[0])).toEqual(["styles/theme.ts"]);
});

it("THM-2, THM-4: text has a contrast of at least 4.5 in both styles", () => {
  const css = readFileSync("src/styles/theme.css", "utf8");
  const [light = "", dark = ""] = css.split('[data-theme="dark"] {');
  const read = (part: string) => new Map([...part.matchAll(/--color-([\w-]+): (#[0-9a-f]{6})/g)].map((m) => [m[1] ?? "", m[2] ?? ""]));
  const luminance = (hex: string) => {
    const [r = 0, g = 0, b = 0] = [1, 3, 5].map((i) => {
      const v = parseInt(hex.slice(i, i + 2), 16) / 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const grounds = ["page", "surface", "subtle"];
  const pairs: [string, string][] = [
    ...["text", "text-2", "muted", "brand"].flatMap((t) => grounds.map((g): [string, string] => [t, g])),
    ["on-brand", "brand"], ["on-brand", "brand-hover"], ["brand", "brand-soft"], ["text", "brand-soft"],
    ...["ok", "err"].map((t): [string, string] => [t, "surface"]),
    ...["ok", "warn", "info", "err"].flatMap((t): [string, string][] => [[t, t + "-bg"], ["text", t + "-bg"], ["text-2", t + "-bg"]]),
  ];
  const lightNames = read(light);
  const darkNames = read(dark);
  // Every colour of the light style has a dark value (the overlay is not a hex value).
  expect([...lightNames.keys()].filter((k) => !darkNames.has(k))).toEqual([]);
  for (const [style, names] of [["light", lightNames], ["dark", darkNames]] as const)
    for (const [a, b] of pairs) {
      const [x, y] = [luminance(names.get(a) ?? ""), luminance(names.get(b) ?? "")];
      const ratio = (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
      expect(ratio, `${style}: ${a} on ${b}`).toBeGreaterThanOrEqual(4.5);
    }
});
