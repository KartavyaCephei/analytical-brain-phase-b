/** Made-up dashboards (step 16). The handlers keep what is changed until `forgetBoards()`. */
import { http, HttpResponse, type HttpHandler } from "msw";
import type { Schemas } from "../api/client";
import type { BlockResult } from "../features/questions/boards/BlockBody";
import { block, kpiBlocks, mainBlock, rankingBlock, regionBars, regions, salesTrend } from "./home";

type Board = Schemas["Board"];
type BoardList = Schemas["BoardList"];
type BoardOptions = Schemas["BoardOptions"];
type BoardSummary = Schemas["BoardSummary"];
type Tile = Schemas["Tile"];
type Values = Schemas["ValuesReply"];

const byRegion = block("v-regions", "Net sales by region", { chart: regionBars, period_text: "November 2026" });
const monthly = block("v-trend", "Net sales by month", { chart: salesTrend, filters_not_used: ["Product range"] });
/** What "Add a block" makes. */
const standard = [
  block("std:sales:metric", "Net sales metric", { kpi: mainBlock.kpi ?? null, change: mainBlock.change ?? null }),
  block("std:sales:trend", "Net sales trend", { chart: salesTrend }),
  block("std:sales:split", "Channels", { chart: mainBlock.chart ?? null }),
  block("std:sales:kpis", "Performance", { table: rankingBlock.table ?? null }),
];

export const boardResults: Record<string, BlockResult> = Object.fromEntries(
  [byRegion, monthly, mainBlock, rankingBlock, ...kpiBlocks, ...standard].map((b) => [b.view_id, b]),
);

const previewOf = (ids: string[]) => ids.slice(0, 2).map((view_id) => ({ view_id, title: boardResults[view_id]?.title ?? "" }));

const summary = (board_id: string, title: string, ids: string[], more: Partial<BoardSummary> = {}): BoardSummary => ({
  board_id,
  title,
  block_count: ids.length,
  edited_text: "Edited 22 Dec",
  pinned: false,
  start_page: false,
  preview: previewOf(ids),
  ...more,
});

const ids: Record<string, string[]> = {
  "b-1": ["v-regions", "v-trend", "std:sales:ranking"],
  "b-2": ["std:sales:ranking"],
  "b-3": ["v-trend", "std:sales:orders"],
};

export const boards: BoardSummary[] = [
  summary("b-1", "Sales overview", ids["b-1"] ?? [], { pinned: true }),
  summary("b-2", "Regional reach", ids["b-2"] ?? []),
  summary("b-3", "Quarterly plan", ids["b-3"] ?? []),
];

export const board: Board = {
  board_id: "b-1",
  title: "Sales overview",
  revision: 1,
  pinned: true,
  start_page: false,
  tiles: [
    { tile_id: "t-1", view_id: "v-regions", wide: false },
    { tile_id: "t-2", view_id: "v-trend", wide: false },
    { tile_id: "t-3", view_id: "std:sales:ranking", wide: true },
  ],
};

export const boardOptions: BoardOptions = {
  areas: [
    {
      area: "sales",
      label: "Sales",
      kinds: [
        { kind: "metric", label: "Metric" },
        { kind: "trend", label: "Trend" },
        { kind: "split", label: "Channels" },
        { kind: "kpis", label: "Performance" },
        { kind: "ranking", label: "Regions" },
      ],
      filters: [{ dimension: "d.region", label: "Region" }],
    },
  ],
};

const values: Values = { label: "Region", values: regions.map(([name]) => ({ value: name, label: name })), truncated: false };

const ranges: Values = { label: "Product range", values: ["Basics", "Outdoor"].map((name) => ({ value: name, label: name })), truncated: false };

let stored = new Map<string, Board>();
let count = 0;

export function forgetBoards() {
  count = 0;
  const first = structuredClone(board);
  const other = (id: string, title: string): Board => ({
    board_id: id,
    title,
    revision: 1,
    pinned: false,
    start_page: false,
    tiles: (ids[id] ?? []).map((view_id, i) => ({ tile_id: id + "-t" + String(i + 1), view_id, wide: false })),
  });
  stored = new Map([first, other("b-2", "Regional reach"), other("b-3", "Quarterly plan")].map((b) => [b.board_id, b]));
}
forgetBoards();

const numbered = (tiles: Tile[]) => tiles.map((t) => (t.tile_id ? t : { ...t, tile_id: "t-new-" + String(++count) }));
const refuse = (status: number, detail: string) => HttpResponse.json({ detail }, { status });
const missing = () => refuse(404, "not_found");
const list = (): BoardList => ({
  boards: [...stored.values()].map((b) =>
    summary(b.board_id, b.title, b.tiles.map((t) => t.view_id), {
      pinned: b.pinned,
      start_page: b.start_page,
      edited_text: b.revision > 1 ? "Edited today" : "Edited 22 Dec",
    }),
  ),
  options: boardOptions,
});

export const boardHandlers: HttpHandler[] = [
  http.get("/api/boards", () => HttpResponse.json(list())),
  http.post("/api/boards", async ({ request }) => {
    const { title, tiles } = (await request.json()) as { title: string; tiles?: Tile[] };
    const made: Board = { board_id: "b-new-" + String(++count), title, revision: 1, pinned: false, start_page: false, tiles: numbered(tiles ?? []) };
    stored.set(made.board_id, made);
    return HttpResponse.json(made, { status: 201 });
  }),
  http.get("/api/boards/:id", ({ params }) => {
    const found = stored.get(String(params.id));
    return found ? HttpResponse.json(found) : missing();
  }),
  http.put("/api/boards/:id", async ({ params, request }) => {
    const body = (await request.json()) as { title: string; tiles: Tile[]; revision: number };
    const found = stored.get(String(params.id));
    if (!found) return missing();
    if (body.revision !== found.revision) return refuse(409, "conflict");
    const saved = { ...found, title: body.title, tiles: numbered(body.tiles), revision: found.revision + 1 };
    stored.set(saved.board_id, saved);
    return HttpResponse.json(saved);
  }),
  http.delete("/api/boards/:id", ({ params }) =>
    stored.delete(String(params.id)) ? new HttpResponse(null, { status: 204 }) : missing(),
  ),
  http.put("/api/boards/:id/pin", async ({ params, request }) => {
    const { pinned } = (await request.json()) as { pinned: boolean };
    const found = stored.get(String(params.id));
    if (!found) return missing();
    for (const b of stored.values()) b.pinned = b === found && pinned;
    return HttpResponse.json({ pinned });
  }),
  http.put("/api/preferences/start-page", async ({ request }) => {
    const { board_id } = (await request.json()) as { board_id: string | null };
    if (board_id !== null && !stored.has(board_id)) return missing();
    for (const b of stored.values()) b.start_page = b.board_id === board_id;
    return HttpResponse.json({ board_id });
  }),
  http.get("/api/values", ({ request }) =>
    HttpResponse.json(new URL(request.url).searchParams.get("dimension") === "d.range" ? ranges : values),
  ),
];
