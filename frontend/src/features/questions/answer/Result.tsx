/** The parts of a result that the onboarding items add (cases 10, 14 to 17, 20, 21), and the notes (case 9). */
import { ArrowDown, CalendarDays, Info } from "lucide-react";
import { Alert } from "../../../components/Alert";
import type { Tone } from "../charts/data";
import { ToneText } from "./tone";
import type { AnswerActions, Card } from "./types";

export function Warnings({ card }: { card: Card }) {
  return (
    <>
      {card.stale_text && (
        <Alert tone="warn" title="This data is old">
          <p>{card.stale_text}</p>
        </Alert>
      )}
      {(card.warnings ?? []).map((w, i) => (
        <Alert key={i} tone={w.severity === "info" ? "info" : "warn"} title={w.title}>
          <p>{w.text}</p>
        </Alert>
      ))}
      {(card.data_problems ?? []).map((p, i) => (
        <Alert
          key={i}
          tone={p.severity === "info" ? "info" : "warn"}
          title={p.severity === "critical" ? "Data problem (serious)" : "Data problem"}
        >
          <p>{p.text}</p>
        </Alert>
      ))}
    </>
  );
}

export function Notices({ card }: { card: Card }) {
  return (card.notices ?? []).map((n, i) => (
    <section key={i} className="rounded-card border border-info-border bg-info-bg p-4" aria-label="Notice">
      <div className="row">
        <CalendarDays size={18} aria-hidden="true" className="text-info" />
        <h3>
          {n.title} · {n.period_text}
        </h3>
      </div>
      <p className="copy">{n.text}</p>
      <p className="sub">It is shown for information. It does not say that the event changed the numbers.</p>
    </section>
  ));
}

const asTone = (t: string | null | undefined): Tone | null => (t === "better" || t === "worse" ? t : null);

export function Benchmark({ card }: { card: Card }) {
  const b = card.benchmark;
  if (!b) return null;
  if (b.status === "no_match")
    return (
      <Alert tone="info" title="No matching target exists">
        <p>{b.words ?? "No better or worse is shown."}</p>
      </Alert>
    );
  const rows = b.rows ?? [];
  const columns = Object.keys(rows[0] ?? {}).filter((k) => k !== "tone");
  return (
    <section className="box space-y-3" aria-label="Target">
      <h3>{b.name ? "Against “" + b.name + "”" : "Against the target"}</h3>
      {b.words && (
        <p>
          <ToneText tone={asTone(b.tone)}>{b.words}</ToneText>
        </p>
      )}
      <dl className="wrap gap-x-8 gap-y-3">
        {(
          [
            ["Target", b.target_text],
            ["Difference", b.difference_text],
            ["Change", b.change_text],
          ] as const
        ).map(
          ([label, text]) =>
            text && (
              <div key={label}>
                <dt className="sub">{label}</dt>
                <dd className="text-base font-semibold">{text}</dd>
              </div>
            ),
        )}
      </dl>
      {rows.length > 0 && (
        <div className="overflow-auto rounded-lg" role="region" aria-label="Each part against its target" tabIndex={0}>
          <table className="data-table w-full text-[13px]">
            <caption className="sr-only">Each part against its target</caption>
            <thead>
              <tr>
                {columns.map((c) => (
                  <th key={c} scope="col">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  {columns.map((c, j) => (
                    <td key={c}>
                      <ToneText tone={j === columns.length - 1 ? asTone(r.tone) : null}>{r[c]}</ToneText>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function LevelDown({ card, ask }: { card: Card; ask: AnswerActions["ask"] }) {
  const { level } = card;
  if (!level) return null;
  const values = level.values ?? [];
  const button = (v: { label: string; question: string }, className: string, icon = false) => (
    <button
      key={v.question}
      type="button"
      className={className}
      onClick={() => {
        ask(v.question);
      }}
    >
      {icon && <ArrowDown size={14} aria-hidden="true" />}
      {v.label}
    </button>
  );
  return (
    <section className="noprint space-y-3" aria-label="One level down">
      <div className="wrap">
        {level.down && button(level.down, "primary", true)}
        <span className="sub">{level.label}</span>
      </div>
      {values.length > 0 && (
        <div className="wrap" role="group" aria-label="Look inside">
          <span className="sub">Look inside:</span>
          {values.map((v) => button(v, "btn"))}
        </div>
      )}
    </section>
  );
}

export function Notes({ card }: { card: Card }) {
  const notes = card.notes ?? [];
  if (notes.length === 0) return null;
  return (
    <section className="box space-y-2" aria-label="Notes on this answer">
      <div className="row">
        <Info size={16} aria-hidden="true" />
        <h3>Notes on this answer</h3>
      </div>
      <ul className="sub list-disc space-y-1 pl-5">
        {notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </section>
  );
}
