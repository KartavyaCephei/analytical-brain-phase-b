import { useState } from "react";
import { ArrowDown, ArrowUp, ChevronDown, Download } from "lucide-react";
import { cellText, columnLabel, isNumeric, type VisualData } from "../charts/data";
import { SortedTable } from "../saved/SortedTable";
import { saveCsv } from "./csv";
import { ToneText } from "./tone";

type Props = {
  label: string;
  data: VisualData;
  truncated?: boolean;
  /** The total of the server for each column. It is never added up here (D-2). */
  totals?: Record<string, string> | null;
};
const FIRST = 10;

/** A cut table is not sorted in the browser: its first rows are not the first rows of another order (ASK-109). */
export function AnswerTable({ label, data, truncated = false, totals }: Props) {
  const cut = truncated || data.truncated === true;
  const [sort, setSort] = useState<{ column: number; up: boolean }>();
  const [all, showAll] = useState(false);
  const order = data.rows.map((_, i) => i);
  if (sort && !cut)
    order.sort((a, b) => {
      const x = data.rows[a]?.[sort.column] ?? null;
      const y = data.rows[b]?.[sort.column] ?? null;
      if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1; // an unknown value is always last
      const n = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return sort.up ? n : -n;
    });
  const text = (c: number) => (c > 0 && !isNumeric(data, c) ? true : undefined);
  const hasTotal = data.columns.some((id) => totals?.[id] !== undefined);
  return (
    <div className="min-w-0">
      <div className="max-h-[400px] overflow-auto rounded-t-lg" role="region" aria-label={label} tabIndex={0}>
        <table className="data-table w-full text-[13px]">
          <caption className="sr-only">{label}</caption>
          <thead>
            <tr>
              {data.columns.map((id, c) => {
                const on = sort?.column === c;
                const Icon = on ? (sort.up ? ArrowUp : ArrowDown) : ChevronDown;
                return (
                  <th
                    key={id}
                    scope="col"
                    data-text={text(c)}
                    aria-sort={cut ? undefined : on ? (sort.up ? "ascending" : "descending") : "none"}
                  >
                    {cut ? (
                      columnLabel(data, c)
                    ) : (
                      <button
                        type="button"
                        className="inline-flex items-center gap-1"
                        onClick={() => {
                          setSort({ column: c, up: on ? !sort.up : !isNumeric(data, c) });
                        }}
                      >
                        {columnLabel(data, c)}
                        <Icon size={12} aria-hidden="true" />
                      </button>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {order.slice(0, all ? undefined : FIRST).map((r) => (
              <tr key={r}>
                {data.columns.map((id, c) => (
                  <td key={id} data-text={text(c)}>
                    <ToneText tone={data.tone?.[r]?.[c]}>{cellText(data, r, c)}</ToneText>
                  </td>
                ))}
              </tr>
            ))}
            {hasTotal && (
              <tr className="font-semibold">
                {data.columns.map((id, c) => (
                  <td key={id} data-text={text(c)}>
                    {totals?.[id] ?? (c === 0 ? "Total" : "")}
                  </td>
                ))}
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="split pt-2 text-xs text-muted">
        <span className="wrap">
          {cut && <span>Only the first {data.rows.length} rows</span>}
          {data.rows.length > FIRST && (
            <button
              type="button"
              className="link text-xs"
              onClick={() => {
                showAll(!all);
              }}
            >
              {all ? "Show fewer" : "Show all " + String(data.rows.length) + " rows"}
            </button>
          )}
          {cut && <SortedTable />}
        </span>
        <button
          type="button"
          className="link noprint text-xs"
          onClick={() => {
            saveCsv(label, data, cut);
          }}
        >
          <Download size={13} aria-hidden="true" />
          CSV
        </button>
      </div>
    </div>
  );
}
