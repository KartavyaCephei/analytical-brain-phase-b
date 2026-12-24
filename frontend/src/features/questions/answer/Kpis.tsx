import type { ReactNode } from "react";
import type { Visual } from "../charts/data";
import { cellText } from "../charts/data";
import { ToneText } from "./tone";

/** `action` gets the place of the card in the list of the server. */
export function Kpis({ cards, action }: { cards: Visual[]; action?: (card: Visual, index: number) => ReactNode }) {
  const shown = cards.filter((c) => c.data && c.data.rows.length > 0 && c.data.columns.length > 0);
  if (shown.length === 0) return null;
  return (
    <ul className="my-5 grid grid-cols-[repeat(auto-fit,minmax(min(100%,11rem),1fr))] gap-4">
      {shown.map((c, i) => (
        <li key={i} className="border-t border-border-strong pt-3">
          <div className="flex items-start justify-between gap-2">
            <span className="sub font-medium">{c.title}</span>
            {action?.(c, cards.indexOf(c))}
          </div>
          <div className="num mt-1 wrap-anywhere">
            <ToneText tone={c.data?.tone?.[0]?.[0]}>{c.data && cellText(c.data, 0, 0)}</ToneText>
          </div>
          {c.subtitle && <p className="sub mt-1">{c.subtitle}</p>}
          {c.note && <p className="sub mt-1">{c.note}</p>}
        </li>
      ))}
    </ul>
  );
}
