/**
 * Reading a question card's evidence chart: the distribution behind the question and which
 * bars each option's cut-off stands for. The rules agent labels its bars with the option's
 * own words ("20 or more" for the option "20 or more a month"; "Y" for "Leave out rows
 * marked Y"), so an option matches a bar when the bar's label appears in it as whole words.
 */
import type { Schemas } from "../../../../api/client";
import { chartSpec, type ChartSpec } from "../../review-understanding/cards";

type Card = Schemas["ReviewCard"];

export type QuestionChartData = {
  chart: ChartSpec;
  /** Labels of the bars that an option's cut-off matches, in chart order. */
  marks: string[];
  /** Bars of the selected option (indexes into chart.labels); empty when none match. */
  selected: number[];
  /** The selected option's words, when its bars are highlighted. */
  selectedLabel: string | null;
};

function escape(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Indexes of the labels that appear in `words` as whole words (not inside other words). */
export function matchingLabels(words: string, labels: readonly string[]): number[] {
  const found: number[] = [];
  labels.forEach((label, i) => {
    const text = label.trim();
    if (text === "") return;
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}])${escape(text)}(?![\\p{L}\\p{N}])`, "u");
    if (pattern.test(words)) found.push(i);
  });
  return found;
}

export function questionChartData(card: Card, selectedOptionId?: string | null): QuestionChartData | null {
  const chart = chartSpec(card);
  if (chart === null) return null;
  const valueOptions = card.options.filter((o) => o.kind === "value");
  const marked = new Set<number>();
  for (const option of valueOptions) {
    for (const i of matchingLabels(option.label, chart.labels)) marked.add(i);
  }
  const chosen = valueOptions.find((o) => o.id === selectedOptionId);
  const selected = chosen === undefined ? [] : matchingLabels(chosen.label, chart.labels);
  return {
    chart,
    marks: chart.labels.filter((_, i) => marked.has(i)),
    selected,
    selectedLabel: chosen !== undefined && selected.length > 0 ? chosen.label : null,
  };
}
