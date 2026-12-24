/** Step 16, the list of dashboards. Presentational: saving is done by the callbacks. */
import { useState } from "react";
import { ArrowUpRight, Pin, Plus } from "lucide-react";
import { Dialog } from "../shell/Dialog";
import { Drawn, type BlockResult } from "./BlockBody";

/** No server type yet, step 16: one entry of GET /boards. */
export type BoardSummary = {
  board_id: string;
  title: string;
  block_count: number;
  edited_text: string;
  pinned: boolean;
  start_page: boolean;
  preview: { view_id: string; title: string }[];
};
type Props = {
  boards?: BoardSummary[] | null | undefined;
  /** The runs of the preview blocks, by view_id. A block without one shows its title only. */
  results?: Record<string, BlockResult>;
  create: (title: string) => void;
  open: (boardId: string) => void;
  edit: (boardId: string) => void;
  pin: (boardId: string, pinned: boolean) => void;
};

const blocks = (n: number) => String(n) + (n === 1 ? " block" : " blocks");

export function BoardLibrary({ boards, results, create, open, edit, pin }: Props) {
  const [name, setName] = useState<string | null>(null);
  const sorted = [...(boards ?? [])].sort((a, b) => Number(b.pinned) - Number(a.pinned));
  return (
    <div className="min-w-0">
      <div className="split mb-7">
        <h1>Dashboards</h1>
        <button
          type="button"
          className="primary"
          onClick={() => {
            setName("");
          }}
        >
          <Plus size={16} aria-hidden="true" />
          Create dashboard
        </button>
      </div>
      {!boards && (
        <p role="status" className="sub">
          Loading dashboards…
        </p>
      )}
      {boards?.length === 0 && <p className="sub">No dashboards yet.</p>}
      <div className="grid gap-6 md:grid-cols-2">
        {sorted.map((b, i) => (
          <div
            key={b.board_id}
            className={
              i === 0
                ? "grid min-w-0 items-center gap-6 rounded-2xl bg-subtle p-6 md:col-span-2 md:grid-cols-[1fr_1.6fr]"
                : "min-w-0 border-t border-border pt-5"
            }
          >
            <div className="min-w-0">
              <div className="split">
                <div className="cap">{b.pinned ? "Pinned dashboard" : blocks(b.block_count)}</div>
                <button
                  type="button"
                  className="icon"
                  title="Pin dashboard"
                  aria-label={"Pin dashboard: " + b.title}
                  aria-pressed={b.pinned}
                  onClick={() => {
                    pin(b.board_id, !b.pinned);
                  }}
                >
                  <Pin size={16} aria-hidden="true" fill={b.pinned ? "currentColor" : "none"} />
                </button>
              </div>
              <button
                type="button"
                className="display my-2 text-left text-[32px] wrap-anywhere"
                onClick={() => {
                  open(b.board_id);
                }}
              >
                {b.title}
              </button>
              <p className="sub">
                {blocks(b.block_count)} · {b.edited_text}
              </p>
              <div className="row my-4">
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    open(b.board_id);
                  }}
                >
                  Open <ArrowUpRight size={14} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="link px-2"
                  onClick={() => {
                    edit(b.board_id);
                  }}
                >
                  Edit layout
                </button>
              </div>
            </div>
            <button
              type="button"
              className="paper grid w-full min-w-0 grid-cols-2 gap-3 rounded-xl p-3"
              aria-label={"Preview " + b.title}
              onClick={() => {
                open(b.board_id);
              }}
            >
              {b.preview.slice(0, 2).map((t) => {
                const r = results?.[t.view_id];
                const visual = r?.trend ?? r?.chart;
                return (
                  <span key={t.view_id} className="pointer-events-none block min-w-0 rounded-lg border border-border bg-surface p-2">
                    <span className="cap block text-left wrap-anywhere">{t.title}</span>
                    {visual && <Drawn visual={visual} small />}
                  </span>
                );
              })}
              {b.preview.length === 0 && <span className="btn">Add blocks</span>}
            </button>
          </div>
        ))}
      </div>
      {name !== null && (
        <Dialog
          title="Create dashboard"
          close={() => {
            setName(null);
          }}
        >
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              create(name.trim());
              setName(null);
            }}
          >
            <input
              className="field"
              placeholder="Dashboard name"
              aria-label="Dashboard name"
              maxLength={50}
              value={name}
              onChange={(e) => {
                setName(e.target.value);
              }}
            />
            <button type="submit" className="primary" disabled={!name.trim()}>
              Create dashboard
            </button>
          </form>
        </Dialog>
      )}
    </div>
  );
}
