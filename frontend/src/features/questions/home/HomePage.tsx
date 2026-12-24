/** Step 17, "Daily brief". Presentational: every block is a reply of the server, every section without one is absent. */
import type { ReactNode } from "react";
import { ArrowRight, ArrowUpRight, Bell, House, PanelsTopLeft, Pin, SquarePen, Store } from "lucide-react";
import { EmptyState } from "../../../components/EmptyState";
import { BlockBody, BlockLines, CellValue, Drawn, SlotBlock, type Slot } from "../boards/BlockBody";
import { Block } from "../saved/Block";
import { Select } from "../shell/controls";
import { SplitChart } from "./SplitChart";

export type Choice = { label: string; options: { value: string; label: string }[]; value: string; set: (value: string) => void };
export type HomeProps = {
  dateText: string;
  clientName?: string;
  areaLabel: string;
  area?: Choice;
  periods: number[];
  period: number;
  setPeriod: (days: number) => void;
  main?: Slot & { splitLabel: string };
  kpis?: Slot[];
  focus?: Slot;
  ranking?: { label: string; list: Slot; detail?: Slot; choices: Choice[] };
  boards?: { board_id: string; title: string; pinned: boolean }[];
  watch?: ReactNode;
  ask: (question: string) => void;
  openAsk: () => void;
  openBoard: (boardId: string) => void;
  openBoards: () => void;
};

const jump = (id: string) => () => {
  document.getElementById(id)?.scrollIntoView();
};

function ChoiceSelect({ choice }: { choice: Choice }) {
  return (
    <select
      aria-label={choice.label}
      className="max-w-full"
      value={choice.value}
      onChange={(e) => {
        choice.set(e.target.value);
      }}
    >
      {choice.options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

export function HomePage(p: HomeProps) {
  const main = p.main?.result;
  const focus = p.focus?.result;
  const empty = !p.main && !p.kpis?.length && !p.focus && !p.ranking;
  const boards = [...(p.boards ?? [])].sort((a, b) => Number(b.pinned) - Number(a.pinned));
  return (
    <div className="min-w-0">
      <div className="split mb-6">
        <div className="min-w-0">
          <div className="cap mb-2">{[p.dateText, p.clientName, p.areaLabel].filter(Boolean).join(" · ")}</div>
          <h1>Daily brief</h1>
        </div>
        <div className="wrap">
          {p.area && p.area.options.length > 1 && <ChoiceSelect choice={p.area} />}
          {p.ranking && (
            <button type="button" className="btn" onClick={jump("ranking")}>
              <Store size={15} aria-hidden="true" />
              {p.ranking.label}
            </button>
          )}
          {p.watch && (
            <button type="button" className="btn" onClick={jump("watchlist")}>
              <Bell size={15} aria-hidden="true" />
              Watchlist
            </button>
          )}
          {!empty && (
            <Select
              label="Period"
              options={p.periods.map((n) => String(n) + " days")}
              value={String(p.period) + " days"}
              set={(s) => {
                p.setPeriod(parseInt(s, 10));
              }}
            />
          )}
          <button type="button" className="primary" onClick={p.openAsk}>
            <SquarePen size={15} aria-hidden="true" />
            Ask Cephei
          </button>
        </div>
      </div>
      {empty && (
        <EmptyState
          icon={House}
          message="This page is not set up yet"
          action={
            <button type="button" className="link" onClick={p.openAsk}>
              Ask a question <ArrowRight size={14} aria-hidden="true" />
            </button>
          }
        />
      )}
      {(p.main ?? p.focus) && (
        <div className="grid gap-6 lg:gap-10 xl:grid-cols-[1.85fr_1fr]">
          {p.main && (
            <div className="min-w-0 border-t-2 border-text pt-4">
              <Block
                title={main?.title ?? "Main number"}
                state={p.main.failed ? "failed" : main ? "ready" : "loading"}
                {...(p.main.retry ? { retry: p.main.retry } : {})}
              >
                {main?.status === "ok" ? (
                  <>
                    {main.kpi && (
                      <div className="wrap">
                        <Drawn visual={main.kpi} />
                        {main.change && <CellValue cell={main.change} />}
                      </div>
                    )}
                    {(main.period_text ?? p.main.splitLabel) && (
                      <p className="sub">{[main.period_text, p.main.splitLabel].filter(Boolean).join(" · ")}</p>
                    )}
                    {!main.kpi && !main.chart && <p className="copy">{main.message ?? "Nothing to show."}</p>}
                    {main.chart && <SplitChart chart={main.chart} />}
                    <BlockLines result={main} />
                  </>
                ) : (
                  main && <BlockBody result={main} />
                )}
              </Block>
            </div>
          )}
          {p.focus && (
            <section className="min-w-0 border-t-2 border-text pt-4" aria-label="In focus">
              <div className="split">
                <h2>In focus</h2>
                <span className="sub">{focus?.period_text}</span>
              </div>
              {focus?.status !== "ok" ? (
                <SlotBlock title="In focus" slot={p.focus} />
              ) : (
                <>
                  {(focus.items ?? []).map((item) => (
                    <button
                      key={item.kind + item.title}
                      type="button"
                      className="group rule w-full py-5 text-left hover:bg-subtle"
                      onClick={() => {
                        p.ask(item.question);
                      }}
                    >
                      <span className="row cap mb-2">
                        <span
                          aria-hidden="true"
                          className={
                            "size-2 rounded-full " + (item.tone === "worse" ? "bg-err" : item.tone === "better" ? "bg-ok" : "bg-slate")
                          }
                        />
                        {item.kind === "fall" ? "Decline" : "Growth"}
                        <ArrowUpRight size={16} aria-hidden="true" className="ml-auto transition group-hover:translate-x-1" />
                      </span>
                      <span className="display block text-[24px] wrap-anywhere">{item.title}</span>
                      <span className="sub mt-2 block">{item.text}</span>
                    </button>
                  ))}
                  {!focus.items?.length && <p className="copy py-5">{focus.message ?? "Nothing to show."}</p>}
                  <BlockLines result={focus} />
                </>
              )}
            </section>
          )}
        </div>
      )}
      {p.kpis && p.kpis.length > 0 && (
        <div className="mt-8 grid gap-6 md:grid-cols-3">
          {p.kpis.map((slot, i) => (
            <SlotBlock key={slot.result?.view_id ?? i} title="Measure" slot={slot} />
          ))}
        </div>
      )}
      {p.watch && (
        <section id="watchlist" className="mt-8 scroll-mt-20 border-t border-border pt-6 lg:scroll-mt-32">
          {p.watch}
        </section>
      )}
      {p.ranking && (
        <section id="ranking" className="mt-8 scroll-mt-20 border-t border-border pt-6 lg:scroll-mt-32">
          <div className="split">
            <h2>{p.ranking.label}</h2>
            <div className="wrap">
              {p.ranking.choices.map((c) => (
                <ChoiceSelect key={c.label} choice={c} />
              ))}
            </div>
          </div>
          <div className="my-6 grid gap-6 lg:grid-cols-[1.7fr_1fr]">
            {p.ranking.detail && (
              <div className="min-w-0 lg:order-last">
                <SlotBlock title={p.ranking.label} slot={p.ranking.detail} />
              </div>
            )}
            <div className="min-w-0">
              <SlotBlock title={p.ranking.label} slot={p.ranking.list} />
            </div>
          </div>
        </section>
      )}
      {p.boards && (
        <section aria-label="On your desk">
          <div className="split rule mt-8 pb-3">
            <h2>On your desk</h2>
            <button type="button" className="link" onClick={p.openBoards}>
              All dashboards <ArrowRight size={14} aria-hidden="true" />
            </button>
          </div>
          <div className="wrap mt-4 gap-6">
            {boards.map((b) => {
              const Icon = b.pinned ? Pin : PanelsTopLeft;
              return (
                <button
                  key={b.board_id}
                  type="button"
                  className="link"
                  onClick={() => {
                    p.openBoard(b.board_id);
                  }}
                >
                  <Icon size={15} aria-hidden="true" />
                  {b.title}
                </button>
              );
            })}
            {boards.length === 0 && <p className="sub">No dashboards yet.</p>}
          </div>
        </section>
      )}
    </div>
  );
}
