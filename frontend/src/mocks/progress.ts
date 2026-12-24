/** Made-up lines of the progress stream (step 13). */
import type { ProgressLine } from "../features/questions/progress/Progress";
import { euro, trend, type Row } from "./make";

const months: Row[] = [
  ["August", 362000],
  ["September", 381000],
  ["October", 395000],
  ["November", 412000],
];

export const progressLines: ProgressLine[] = [
  { type: "accepted", turn_id: "T-1", conversation_id: "c-1" },
  { type: "interpreted", card: "sq_1", chips: ["Net sales", "Region", "1–30 November 2026"] },
  { type: "records", card: "sq_1", rows: months.map(([label, v]) => ({ label, value_text: euro(v ?? 0) })) },
  { type: "chart", card: "sq_1", visual: trend("Net sales", months, [350000, 400000, 450000]) },
  { type: "checking", card: "sq_1" },
  { type: "checked", card: "sq_1", passed: true, text: "Net sales €412,000 matches the rows" },
];
