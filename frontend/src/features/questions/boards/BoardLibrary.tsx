/** Step 16, the list of dashboards. Presentational: saving is done by the callbacks. */
import type { Schemas } from "../../../api/client";
import { useRef, useState, type ReactNode } from "react";
import { ArrowUpRight, Pin, Plus, Trash2 } from "lucide-react";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { Dialog } from "../shell/Dialog";
import { Drawn, type BlockResult } from "./BlockBody";
import { DeleteDialog } from "./DeleteDialog";

type BoardSummary = Schemas["BoardSummary"];

export type { BoardSummary };
type Props = {
  boards?: BoardSummary[] | null | undefined;
  /** The runs of the preview blocks, by view_id. A block without one shows its title only. */
  results?: Record<string, BlockResult>;
  /** The chart of a preview block that runs by itself; instead of `results`. */
  preview?: ((viewId: string) => ReactNode) | undefined;
  /** A promise that fails keeps the dialog open and shows why. */
  create: (title: string) => unknown;
  /** Only when it is given, a dashboard has a delete button. */
  remove?: ((boardId: string) => unknown) | undefined;
  open: (boardId: string) => void;
  edit: (boardId: string) => void;
  pin: (boardId: string, pinned: boolean) => void;
};

const blocks = (n: number) => String(n) + (n === 1 ? " block" : " blocks");

export function BoardLibrary({ boards, results, preview, create, open, edit, pin, remove }: Props) {
  const [name, setName] = useState<string | null>(null);
  const [doomed, setDoomed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const sending = useRef(false);
  const send = async (title: string) => {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    try {
      await create(title);
      setName(null);
    } catch (error) {
      setFailure(errorText(error));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };
  const sorted = [...(boards ?? [])].sort((a, b) => Number(b.pinned) - Number(a.pinned));
  return (
    <div className="min-w-0">
      <div className="split mb-7">
        <h1>Dashboards</h1>
        <button
          type="button"
          className="primary"
          onClick={() => {
            setFailure(null);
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
                {remove && (
                  <button
                    type="button"
                    className="icon"
                    title="Delete dashboard"
                    aria-label={"Delete dashboard: " + b.title}
                    onClick={() => {
                      setDoomed(b.board_id);
                    }}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                )}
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
                    {preview ? preview(t.view_id) : visual && <Drawn visual={visual} small />}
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
              void send(name.trim());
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
            {failure && <Alert tone="err" role="alert" title={failure} />}
            <button type="submit" className="primary" disabled={busy || !name.trim()}>
              Create dashboard
            </button>
          </form>
        </Dialog>
      )}
      {doomed !== null && remove && (
        <DeleteDialog
          remove={() => remove(doomed)}
          close={() => {
            setDoomed(null);
          }}
        />
      )}
    </div>
  );
}
