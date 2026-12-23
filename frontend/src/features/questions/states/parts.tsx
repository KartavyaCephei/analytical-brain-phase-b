import { useId, useState, type ReactNode } from "react";
import { Check, Layers, X } from "lucide-react";
import { euro, total, type Row } from "./data";

/** The question bubble and the answer under it, as in the chat transcript. */
export function Turn({ q, children }: { q: string; children: ReactNode }) {
  return (
    <div className="pb-6">
      <div className="mb-5 flex justify-end">
        <p className="max-w-[88%] rounded-2xl rounded-tr-sm bg-brand-soft px-4 py-3 text-[15px] leading-6 wrap-anywhere">
          {q}
        </p>
      </div>
      <div className="flex items-start gap-3">
        <div aria-hidden="true" className="hidden size-8 shrink-0 place-items-center rounded-xl bg-brand text-white sm:grid">
          <Layers size={17} />
        </div>
        <div className="min-w-0 flex-1 space-y-4">{children}</div>
      </div>
    </div>
  );
}

export function Headline({ scope, children }: { scope: string; children: ReactNode }) {
  return (
    <div>
      <div className="cap mb-2">{scope}</div>
      <h2>{children}</h2>
    </div>
  );
}

export function Block({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section className="box space-y-3" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      {children}
    </section>
  );
}

/** Horizontal bars. The value is always written as text beside the bar. */
export function Bars({ rows, format = euro }: { rows: Row[]; format?: (n: number) => string }) {
  const max = Math.max(...rows.map((r) => r.value));
  return (
    <ul className="space-y-2">
      {rows.map((r) => (
        <li key={r.name} className="grid grid-cols-[6.5rem_minmax(0,1fr)_auto] items-center gap-3 text-[13px]">
          <span>{r.name}</span>
          <span aria-hidden="true" className="h-2.5 rounded bg-subtle">
            <span
              className="block h-full origin-left animate-qa-fill rounded bg-brand"
              style={{ width: String((100 * r.value) / max) + "%" }}
            />
          </span>
          <b className="font-semibold">{format(r.value)}</b>
        </li>
      ))}
    </ul>
  );
}

export function Table({
  label,
  head,
  rows,
  textColumns = [],
}: {
  label: string;
  head: string[];
  rows: { key: string; cells: ReactNode[] }[];
  /** Columns after the first one that hold text: left-aligned. Numbers stay on the right. */
  textColumns?: number[];
}) {
  return (
    <div className="overflow-auto rounded-lg" role="region" aria-label={label} tabIndex={0}>
      <table className="case-table w-full text-[13px]">
        <caption className="sr-only">{label}</caption>
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={h} scope="col" data-text={textColumns.includes(i) || undefined}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              {r.cells.map((c, i) => (
                <td key={i} data-text={textColumns.includes(i) || undefined}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SalesTable({ rows, label, first = "Region" }: { rows: Row[]; label: string; first?: string }) {
  return (
    <Table
      label={label}
      head={[first, "Net sales"]}
      rows={[
        ...rows.map((r) => ({ key: r.name, cells: [r.name, euro(r.value)] })),
        { key: "total", cells: [<b key="t">Total</b>, <b key="v">{euro(total(rows))}</b>] },
      ]}
    />
  );
}

export type Verdict = "unset" | "correct" | "wrong";

/** Correct / wrong buttons under an answer. */
export function Feedback({ initial = "unset" }: { initial?: Verdict }) {
  const [verdict, set] = useState<Verdict>(initial);
  const [note, type] = useState("");
  const [sent, send] = useState(false);
  const choose = (v: Verdict) => {
    set(verdict === v ? "unset" : v);
    send(false);
  };
  const button = (v: "correct" | "wrong", label: string, Icon: typeof Check) => (
    <button
      type="button"
      className={verdict === v ? "dark" : "btn"}
      aria-pressed={verdict === v}
      onClick={() => {
        choose(v);
      }}
    >
      <Icon size={14} aria-hidden="true" />
      {label}
    </button>
  );
  return (
    <div className="space-y-3 border-t border-border pt-3">
      <div className="wrap" role="group" aria-label="Rate this answer">
        <span className="sub mr-1">Is this answer right?</span>
        {button("correct", "Correct", Check)}
        {button("wrong", "Wrong", X)}
      </div>
      <p role="status" className="sub">
        {verdict === "unset"
          ? "Not rated yet."
          : verdict === "correct"
            ? "Marked as correct. Thank you."
            : sent
              ? "Marked as wrong. Your note is saved in this preview."
              : "Marked as wrong. Thank you."}
      </p>
      {verdict === "wrong" && !sent && (
        <form
          className="flex flex-col gap-2 sm:flex-row"
          onSubmit={(e) => {
            e.preventDefault();
            send(true);
          }}
        >
          <input
            className="field"
            aria-label="What is wrong? (optional)"
            placeholder="What is wrong? (optional)"
            value={note}
            onChange={(e) => {
              type(e.target.value);
            }}
          />
          <button className="btn shrink-0" disabled={!note.trim()}>
            Send note
          </button>
        </form>
      )}
    </div>
  );
}
