import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { TREND_COLOURS } from "../review-model/charts/chartTheme";
import { changeDirection, changeText, headlineValue, trendSummary } from "./format";
import { TrendSparkline } from "./TrendSparkline";

const ICON = { up: ArrowUpRight, down: ArrowDownRight, flat: Minus } as const;
/** Neutral on purpose: a fall is not always bad (costs, returns), so no green/red here. */
const CHANGE_TONE = { up: "text-text-2", down: "text-text-2", flat: "text-muted" } as const;

/** One day-1 insight: value, change, a small trend and one plain observation. */
export function InsightCard({ card, index = 0 }: { card: Schemas["InsightCard"]; index?: number }) {
  const change = changeText(card);
  const direction = changeDirection(card);
  const Icon = ICON[direction];
  const colour = TREND_COLOURS[index % TREND_COLOURS.length] ?? TREND_COLOURS[0];
  return (
    <article className="flex min-w-0 flex-col gap-2 border-t border-border-strong px-3 py-5 wrap-anywhere">
      <h3 className="text-base font-medium text-text-2">{card.title}</h3>
      <span className="mt-1 text-[34px] xl:text-[40px] leading-none font-semibold tracking-[-0.03em] text-text tabular-nums">
        {headlineValue(card.latest.value, card.unit)}
      </span>
      {change !== null && (
        <span className={`inline-flex items-center gap-1 text-base font-semibold ${CHANGE_TONE[direction]}`}>
          <Icon aria-hidden="true" className="size-4" strokeWidth={2} />
          {change}
        </span>
      )}
      <TrendSparkline trend={card.trend} colour={colour} />
      <p className="sr-only">{trendSummary(card)}</p>
      {card.observation !== null && <p className="border-t border-border pt-3 text-sm text-text-2">{card.observation}</p>}
    </article>
  );
}
