import { useState } from "react";
import { Legend } from "./Line";
import { cellText, rawNumber, seriesOf, type Visual, type VisualData } from "./data";

const FIRST = 12;

/** Bars of one or more values for each name; a value below zero goes to the left. The value is always written. */
export function Bars({ visual, data }: { visual: Visual; data: VisualData }) {
  const [all, showAll] = useState(false);
  const series = seriesOf(visual, data);
  const values = data.rows.flatMap((_, row) => series.map((s) => rawNumber(data, row, s.column) ?? 0));
  const high = Math.max(0, ...values);
  const low = Math.min(0, ...values);
  const width = high - low || 1;
  const zero = (100 * -low) / width;
  const rows = all ? data.rows : data.rows.slice(0, FIRST);
  return (
    <div role="group" aria-label={visual.title}>
      <ul className={series.length > 1 ? "space-y-4" : "space-y-2"}>
        {rows.map((_, row) => (
          <li
            key={row}
            className="grid grid-cols-[minmax(5rem,9rem)_minmax(0,1fr)] items-center gap-3 text-[13px] sm:grid-cols-[minmax(6.5rem,12rem)_minmax(0,1fr)]"
          >
            <span className="wrap-anywhere">{cellText(data, row, 0)}</span>
            <span className="space-y-1">
              {series.map((s, i) => {
                const value = rawNumber(data, row, s.column);
                const tone = data.tone?.[row]?.[s.column];
                return (
                  <span key={s.column} className="flex items-center gap-3">
                    <span aria-hidden="true" className="relative h-2.5 min-w-0 flex-1 rounded bg-subtle">
                      {value !== null && (
                        <span
                          className="absolute h-full origin-left animate-qa-fill rounded"
                          style={{
                            background: `var(--color-${tone === "worse" ? "err" : "series-" + String((i % 6) + 1)})`,
                            left: String(value < 0 ? zero - (100 * -value) / width : zero) + "%",
                            width: String((100 * Math.abs(value)) / width) + "%",
                          }}
                        />
                      )}
                    </span>
                    <b className="min-w-16 text-right font-semibold">{cellText(data, row, s.column)}</b>
                  </span>
                );
              })}
            </span>
          </li>
        ))}
      </ul>
      {series.length > 1 && <Legend items={series.map((s) => ({ name: s.name }))} />}
      {data.rows.length > FIRST && (
        <button
          className="link mt-3"
          onClick={() => {
            showAll(!all);
          }}
        >
          {all ? "Show fewer" : "Show all " + String(data.rows.length)}
        </button>
      )}
    </div>
  );
}
