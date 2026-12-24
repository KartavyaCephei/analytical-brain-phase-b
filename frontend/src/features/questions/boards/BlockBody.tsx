import type { Schemas } from "../../../api/client";
import { Alert } from "../../../components/Alert";
import { AnswerTable } from "../answer/AnswerTable";
import { ToneText } from "../answer/tone";
import { cellText, type Kind, type Visual } from "../charts/data";
import { Line } from "../charts/Line";
import { registry } from "../charts/registry";
import { Block } from "../saved/Block";

export type BlockResult = Schemas["BlockResult"];
/** One block as the screen knows it: still running, failed, or the reply of POST /views/{id}/run. */
export type Slot = { result?: BlockResult | undefined; failed?: boolean | undefined; retry?: (() => void) | undefined };

export function CellValue({ cell }: { cell: Schemas["Cell"] }) {
  return <ToneText tone={cell.tone}>{cell.text}</ToneText>;
}

/** The chart of a visual of the server. `small` is the line without axes. */
export function Drawn({ visual, small = false }: { visual: Visual; small?: boolean }) {
  const { data, kind } = visual;
  if (!data) return null;
  if (kind === "kpi_card") return <div className="num wrap-anywhere">{cellText(data, 0, 0)}</div>;
  if (small && kind === "line") return <Line visual={visual} data={data} small />;
  const { Component } = registry[kind];
  return <Component visual={visual} data={data} />;
}

export function BlockBody({ result, chartKind }: { result: BlockResult; chartKind?: Kind | null | undefined }) {
  if (result.status !== "ok")
    return <Alert tone={result.status === "error" ? "err" : "info"} title={result.message ?? "Nothing to show."} />;
  const { kpi, previous, change, trend, share, chart, table } = result;
  const shown = chart && ([chart, ...(chart.alternatives ?? [])].find((v) => v.kind === chartKind) ?? chart);
  const lines = [
    result.fixed_period ? "Fixed dates" : null,
    ...(result.filters_not_used ?? []).map((name) => "Filter not used here: " + name),
    result.data_as_of_text,
    result.stale_text,
    ...(result.warnings ?? []),
    ...(result.notes ?? []),
  ].filter((x): x is string => Boolean(x));
  return (
    <div className="min-w-0 space-y-3">
      {(result.subtitle || result.period_text) && (
        <p className="sub">{[result.subtitle, result.period_text].filter(Boolean).join(" · ")}</p>
      )}
      {kpi && (
        <div className="wrap">
          <Drawn visual={kpi} />
          {change && <CellValue cell={change} />}
        </div>
      )}
      {previous && <p className="sub">Previous period: {previous.text}</p>}
      {trend && <Drawn visual={trend} small />}
      {shown && <Drawn visual={shown} />}
      {table?.data && (
        <AnswerTable
          label={table.title}
          data={table.data}
          truncated={table.truncated || result.truncated === true}
          totals={table.grand_total_text ?? null}
        />
      )}
      {share && (
        <div className="split rule py-2">
          <span className="sub">Share of total</span>
          <b>
            <CellValue cell={share} />
          </b>
        </div>
      )}
      {(result.others ?? []).map((o) => (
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
      {lines.map((line) => (
        <p key={line} className="sub">
          {line}
        </p>
      ))}
    </div>
  );
}

/** A block of a page with its loading and failed state (SAV-8). */
export function SlotBlock({ title, slot, chartKind }: { title: string; slot: Slot | undefined; chartKind?: Kind | null | undefined }) {
  const state = slot?.failed ? "failed" : slot?.result ? "ready" : "loading";
  return (
    <Block title={slot?.result?.title ?? title} state={state} {...(slot?.retry ? { retry: slot.retry } : {})}>
      {slot?.result && <BlockBody result={slot.result} chartKind={chartKind} />}
    </Block>
  );
}
