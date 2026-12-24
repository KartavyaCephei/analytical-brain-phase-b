/** The mock server of saved views and extra blocks (step 15). */
import { http, HttpResponse, type HttpHandler } from "msw";
import type { Schemas } from "../api/client";
import type { BlockResult } from "../features/questions/boards/BlockBody";
import { boardResults } from "./boards";
import { block, detailBlock, focusBlock, mainBlock, rankingBlock, regions } from "./home";
import { euro, rowsData, table } from "./make";

const comparison = table("Period comparison", {
  columns: ["d.name", "m.before", "m.value"],
  column_labels: { "d.name": "Measure", "m.before": "October", "m.value": "November" },
  rows: [["Net sales", 395000, 412000]],
  text: [["Net sales", euro(395000), euro(412000)]],
});

/** The kinds of the standard views and of the extra blocks. */
const kinds: Record<string, Partial<BlockResult>> = {
  main: mainBlock,
  focus: focusBlock,
  ranking_detail: detailBlock,
  kpis: { title: "Period comparison", table: comparison },
  ranking: { ...rankingBlock, title: "Top values", row_count: regions.length },
  split_over_time: { title: "By split over time", chart: mainBlock.chart ?? null },
};

/** Views made in this page. */
const made = new Map<string, string>();
let count = 0;

function find(id: string): BlockResult | undefined {
  const known = boardResults[id];
  if (known) return known;
  const pinned = made.get(id);
  if (pinned !== undefined) return { ...rankingBlock, view_id: id, title: pinned };
  const kind = /^(?:std:[^:]+|x:[^:]+:[^:]+):([a-z_]+)$/.exec(id)?.[1];
  const part = kind === undefined ? undefined : kinds[kind];
  return part && block(id, part.title ?? "", { ...part, view_id: id });
}

/** A cut list sorted as asked: only the mock sorts, the screen never does. */
function sorted(found: BlockResult, { column, direction }: Schemas["SortChoice"]): BlockResult {
  const at = column === "m.value" ? 1 : 0;
  const rows = [...regions].sort((a, b) => (at === 1 ? (a[1] ?? 0) - (b[1] ?? 0) : a[0].localeCompare(b[0])));
  if (direction === "desc") rows.reverse();
  const data = rowsData(["Region", "Net sales"], rows);
  return { ...found, truncated: true, table: table(found.title, data, { truncated: true }) };
}

const missing = () => HttpResponse.json({ detail: "not_found" }, { status: 404 });

export const viewHandlers: HttpHandler[] = [
  http.post("/api/views", async ({ request }) => {
    const body = (await request.json()) as Schemas["ViewCreate"];
    const id = body.standard ? `std:${body.area ?? ""}:${body.standard}` : "v-pin-" + String(++count);
    const title = body.standard ?? "Saved view " + String(count);
    if (!body.standard) made.set(id, title);
    return HttpResponse.json({ view_id: id, title, fixed_period: false }, { status: 201 });
  }),
  http.post("/api/views/:id/run", async ({ params, request }) => {
    const found = find(String(params.id));
    if (!found) return missing();
    const { sort, filters } = (await request.json()) as Schemas["ViewRun"];
    // The detail of a ranking has the name of the chosen value.
    if (String(params.id).endsWith(":ranking_detail")) return HttpResponse.json({ ...found, title: "Region: " + (filters?.[0]?.value ?? "") });
    return HttpResponse.json(sort ? sorted(found, sort) : found);
  }),
  http.get("/api/turns/:turn/cards/:card/extras", ({ params }) => {
    const turn = String(params.turn);
    if (!turn.startsWith("T-")) return missing();
    const id = `x:${turn}:${String(params.card)}:`;
    const item = (kind: string, load: "now" | "on_open") => ({ view_id: id + kind, title: kinds[kind]?.title ?? "", load });
    return HttpResponse.json({ blocks: [item("kpis", "now"), item("ranking", "now"), item("split_over_time", "on_open")] });
  }),
];
