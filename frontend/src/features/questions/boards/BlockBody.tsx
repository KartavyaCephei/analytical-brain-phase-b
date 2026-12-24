import { ArrowUpRight, RotateCcw } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { Alert } from "../../../components/Alert";
import { AnswerTable } from "../answer/AnswerTable";
import { ToneText } from "../answer/tone";
import { cellText, type Kind, type Visual } from "../charts/data";
import { Bars } from "../charts/Bars";
import { Line } from "../charts/Line";
import { registry } from "../charts/registry";
import { Block } from "../saved/Block";

export type BlockResult = Schemas["BlockResult"];
/** One block as the screen knows it: still running, failed, or the reply of POST /views/{id}/run. */
export type Slot = { result?: BlockResult | undefined; failed?: boolean | undefined; retry?: (() => void) | undefined };

export function CellValue({ cell }: { cell: Schemas["Cell"] }) {
  return <ToneText tone={cell.tone}>{cell.text}</ToneText>;
}

/** The chart of a visual of the server. `small` is for a preview: a line without axes or the first bars; other kinds have none. */
export function Drawn({ visual, small = false }: { visual: Visual; small?: boolean }) {
  const { data, kind } = visual;
  if (!data) return null;
  if (kind === "kpi_card") return <div className="num wrap-anywhere">{cellText(data, 0, 0)}</div>;
  if (small) return kind === "line" ? <Line visual={visual} data={data} small /> : kind.startsWith("bar_") ? <Bars visual={visual} data={data} small /> : null;
  const { Component } = registry[kind];
  return <Component visual={visual} data={data} />;
}

type Props = {
  result: BlockResult;
  chartKind?: Kind | null | undefined;
  /** Runs the block again, after the status "error". */
  retry?: (() => void) | undefined;
  /** Only when it is given, an item has a button that asks its question. */
  ask?: ((question: string) => void) | undefined;
};

/** What the server says about the data of a block: always shown under it (6.1). */
export function BlockLines({ result }: { result: BlockResult }) {
  const lines = [
    result.fixed_period ? "Fixed dates" : null,
    ...(result.filters_not_used ?? []).map((name) => "Filter not used here: " + name),
    result.data_as_of_text,
    result.stale_text,
    ...(result.warnings ?? []),
    ...(result.notes ?? []),
  ].filter((x): x is string => Boolean(x));
  return lines.map((line) => (
    <p key={line} className="sub">
      {line}
    </p>
  ));
}

/** One `BlockResult` in all its states (6.1). Each sentence about the data comes from the server (UI-6). */
export function BlockBody({ result, chartKind, retry, ask }: Props) {
  const under = <BlockLines result={result} />;
  if (result.status !== "ok")
    return (
      <div className="min-w-0 space-y-3">
        <Alert
          tone={result.status === "error" ? "err" : "info"}
          title={result.message ?? "Nothing to show."}
          actions={
            result.status === "error" &&
            retry && (
              <button type="button" className="btn" onClick={retry}>
                <RotateCcw size={13} aria-hidden="true" />
                Try again
              </button>
            )
          }
        />
        {under}
      </div>
    );
  const { kpi, previous, change, trend, share, chart, table, row_count } = result;
  const shown = chart && ([chart, ...(chart.alternatives ?? [])].find((v) => v.kind === chartKind) ?? chart);
  const items = result.items ?? [];
  const others = result.others ?? [];
  const empty = !(kpi || previous || change || trend || share || shown?.data || table?.data || items.length || others.length);
  // A cut table says it itself (AnswerTable).
  const count = result.truncated
    ? !table?.data && shown?.data && "Only the first " + String(shown.data.rows.length) + " rows"
    : table?.data && typeof row_count === "number" && "All " + String(row_count);
  return (
    <div className="min-w-0 space-y-3">
      {(result.subtitle || result.period_text) && (
        <p className="sub">{(result.period_text && !result.subtitle.includes(result.period_text) ? [result.subtitle, result.period_text] : [result.subtitle]).filter(Boolean).join(" · ")}</p>
      )}
      {empty && <p className="copy">{result.message ?? "Nothing to show."}</p>}
      {(kpi || change) && (
        <div className="wrap">
          {kpi && <Drawn visual={kpi} />}
          {change && <CellValue cell={change} />}
        </div>
      )}
      {previous && <p className="sub">Previous period: {previous.text}</p>}
      {trend && <Drawn visual={trend} small={trend.kind === "line"} />}
      {shown && <Drawn visual={shown} />}
      {table?.data && (
        <AnswerTable
          label={table.title}
          data={table.data}
          truncated={table.truncated || result.truncated === true}
          totals={table.grand_total_text ?? null}
        />
      )}
      {count && <p className="sub">{count}</p>}
      {share && (
        <div className="split rule py-2">
          <span className="sub">Share of total</span>
          <b>
            <CellValue cell={share} />
          </b>
        </div>
      )}
      {others.map((o) => (
        <div key={o.label} className="split rule py-2">
          <span className="sub">{o.label}</span>
          <span className="wrap">
            <b>
              <CellValue cell={o.value} />
            </b>
            {o.change && <CellValue cell={o.change} />}
          </span>
        </div>
      ))}
      {items.map((item) => (
        <div key={item.title} className="rule space-y-1 py-2">
          <b className="wrap-anywhere">
            <ToneText tone={item.tone}>{item.title}</ToneText>
          </b>
          <p className="sub">{item.text}</p>
          {ask && (
            <button
              type="button"
              className="link noprint text-xs"
              aria-label={"Ask about this: " + item.title}
              onClick={() => {
                ask(item.question);
              }}
            >
              Ask about this
              <ArrowUpRight size={13} aria-hidden="true" />
            </button>
          )}
        </div>
      ))}
      {under}
    </div>
  );
}

/** A block of a page with its loading and failed state (SAV-8). */
export function SlotBlock({ title, slot, chartKind, ask }: { title: string; slot: Slot | undefined; chartKind?: Kind | null | undefined; ask?: Props["ask"] }) {
  const state = slot?.failed ? "failed" : slot?.result ? "ready" : "loading";
  return (
    <Block title={slot?.result?.title ?? title} state={state} {...(slot?.retry ? { retry: slot.retry } : {})}>
      {slot?.result && <BlockBody result={slot.result} chartKind={chartKind} retry={slot.retry} ask={ask} />}
    </Block>
  );
}
