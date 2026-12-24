/** Made-up dashboards (step 16). */
import type { HttpHandler } from "msw";
import type { BoardSummary } from "../features/questions/boards/BoardLibrary";
import type { Board } from "../features/questions/boards/BoardPage";
import type { BlockResult } from "../features/questions/boards/BlockBody";
import { block, kpiBlocks, mainBlock, rankingBlock, regionBars, salesTrend } from "./home";

const byRegion = block("v-regions", "Net sales by region", { chart: regionBars, period_text: "November 2026" });
const monthly = block("v-trend", "Net sales by month", { chart: salesTrend, filters_not_used: ["Product range"] });

export const boardResults: Record<string, BlockResult> = Object.fromEntries(
  [byRegion, monthly, mainBlock, rankingBlock, ...kpiBlocks].map((b) => [b.view_id, b]),
);

const summary = (board_id: string, title: string, ids: string[], more: Partial<BoardSummary> = {}): BoardSummary => ({
  board_id,
  title,
  block_count: ids.length,
  edited_text: "Edited 22 Dec",
  pinned: false,
  start_page: false,
  preview: ids.slice(0, 2).map((view_id) => ({ view_id, title: boardResults[view_id]?.title ?? "" })),
  ...more,
});

export const boards: BoardSummary[] = [
  summary("b-1", "Sales overview", ["v-regions", "v-trend", "std:sales:ranking"], { pinned: true }),
  summary("b-2", "Regional reach", ["std:sales:ranking"]),
  summary("b-3", "Quarterly plan", ["v-trend", "std:sales:orders"]),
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

export const boardHandlers: HttpHandler[] = [];
