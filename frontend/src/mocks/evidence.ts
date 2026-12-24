/** Made-up evidence of one answer (step 12). */
import type { Schemas } from "../api/client";

type Step = Schemas["EvidenceStep"];
const step = (kind: Step["kind"], title: string, time_text: string, more: Partial<Step> = {}): Step => ({
  kind,
  title,
  time_text,
  ai: false,
  cost_text: "€0.0000",
  why: "Made by code from what happened in this turn.",
  ...more,
});
const ai = { ai: true, model: "model-small" };

export const evidence: Schemas["EvidenceReply"] = {
  turn_id: "T-1",
  question: "What were net sales by region in November?",
  state: "shown",
  total_time_text: "3.10 s",
  total_cost_text: "€0.0031",
  groups: [
    {
      sub_question_id: "sq_1",
      title: "Net sales by region",
      steps: [
        step("interpret", "Interpret the question", "0.62 s", { ...ai, cost_text: "€0.0011", selection: "Result" }),
        step("scope", "Set the data scope", "0.05 s", {
          selection: "Range A · 1–30 November 2026",
          facts: [{ label: "Filters", text: "Range A\n1–30 November 2026" }],
        }),
        step("calculate", "Calculate the result", "1.48 s", {
          selection: "Net sales",
          facts: [
            { label: "Metric expression", text: "SUM(s.net_amount)", code: true },
            { label: "SQL", text: "SELECT r.name, SUM(s.net_amount)\nFROM sales.lines s\nJOIN sales.regions r ON r.id = s.region_id\nWHERE s.sold_on >= :start_date\nGROUP BY r.name", code: true },
          ],
        }),
        step("chart", "Choose the chart", "0.01 s", { selection: "Bars" }),
        step("write", "Write the text", "0.89 s", { ...ai, cost_text: "€0.0020" }),
        step("check", "Check the numbers", "0.05 s"),
      ],
    },
  ],
};
