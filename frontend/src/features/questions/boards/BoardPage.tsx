/** Step 16, one dashboard: the daily view, and the studio where blocks are added, moved, resized and removed. */
import type { Schemas } from "../../../api/client";
import { useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowRight, ArrowUp, ChevronLeft, Filter, House, Maximize2, Minimize2, Pin, Plus, Trash2 } from "lucide-react";
import { Alert } from "../../../components/Alert";
import { SlotBlock, type Slot } from "./BlockBody";

type Board = Schemas["Board"];
type Tile = Schemas["Tile"];

export type { Board, Tile };
export type BoardFilter = {
  label: string;
  /** A text is the value and the label. */
  options: (string | { value: string; label: string })[];
  value: string;
  set: (value: string) => void;
  note?: string;
};
type Props = {
  board: Board;
  /** The run of each block, by view_id. */
  slots?: Record<string, Slot>;
  /** Draws a block that runs by itself; instead of `slots`. */
  tileBody?: (tile: Tile) => ReactNode;
  editing: boolean;
  setEditing: (on: boolean) => void;
  back: () => void;
  togglePin: () => void;
  toggleStart: () => void;
  /** The kinds that the model offers (DSH-3). The labels of split and ranking are the dimension labels. */
  kinds: { id: string; label: string }[];
  add: (kind: string) => void;
  /** Shown instead of the add buttons when the model offers no kind. */
  noKinds?: string | undefined;
  rename?: (title: string) => void;
  remove?: () => void;
  /** Every change of the layout, to be saved with `board.revision`. */
  change: (tiles: Tile[]) => void;
  filters: BoardFilter[];
  resetFilters: () => void;
  dateText?: string;
  /** The last save was refused (409) and the board was loaded again. */
  conflict?: boolean;
  saving?: boolean;
  /** The last save failed. With `retrySave` the change is still on the screen. */
  saveFailure?: string | null;
  retrySave?: () => void;
};

/** The title as a field of the studio: 1 to 50 characters, saved on Enter or when the field is left. */
function TitleField({ title, rename }: { title: string; rename: (title: string) => void }) {
  const [text, setText] = useState(title);
  const keep = () => {
    const next = text.trim();
    setText(next || title);
    if (next && next !== title) rename(next);
  };
  return (
    <form
      className="mb-4"
      onSubmit={(e) => {
        e.preventDefault();
        keep();
      }}
    >
      <input
        className="field"
        aria-label="Dashboard title"
        maxLength={50}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
        }}
        onBlur={keep}
      />
    </form>
  );
}

export function BoardPage(p: Props) {
  const { board, editing } = p;
  const tiles = board.tiles;
  const dragged = useRef<number | null>(null);
  const status = p.saving ? "Saving…" : p.saveFailure ? "Not saved" : "Saves automatically";
  const move = (from: number, to: number) => {
    const list = [...tiles];
    list.splice(to, 0, ...list.splice(from, 1));
    p.change(list);
  };
  return (
    <div className="min-w-0">
      <button type="button" className="link mb-4" onClick={p.back}>
        <ChevronLeft size={14} aria-hidden="true" />
        Dashboards
      </button>
      {p.conflict && (
        <div className="mb-4">
          <Alert tone="warn" role="alert" title="This dashboard was changed elsewhere. It has been loaded again." />
        </div>
      )}
      {p.saveFailure && (
        <div className="mb-4">
          <Alert
            tone="err"
            role="alert"
            title={p.retrySave ? "Your last change is not saved." : p.saveFailure}
            actions={
              p.retrySave && (
                <button type="button" className="btn" onClick={p.retrySave}>
                  Try again
                </button>
              )
            }
          >
            {p.retrySave && <p>{p.saveFailure}</p>}
          </Alert>
        </div>
      )}
      <div className="split mb-5">
        <div className="min-w-0">
          <div className="cap mb-2">{editing ? "Studio · " + status : ["Daily view", p.dateText].filter(Boolean).join(" · ")}</div>
          <h1 className="wrap-anywhere">{board.title}</h1>
        </div>
        <div className="wrap">
          {!editing && (
            <>
              <button type="button" className="btn" onClick={p.togglePin}>
                <Pin size={14} aria-hidden="true" />
                {board.pinned ? "Unpin" : "Pin"}
              </button>
              <button type="button" className="btn" onClick={p.toggleStart}>
                <House size={14} aria-hidden="true" />
                {board.start_page ? "Reset start page" : "Set as start page"}
              </button>
              {p.remove && (
                <button type="button" className="btn" onClick={p.remove}>
                  <Trash2 size={14} aria-hidden="true" />
                  Delete dashboard
                </button>
              )}
            </>
          )}
          <button
            type="button"
            className="primary"
            onClick={() => {
              p.setEditing(!editing);
            }}
          >
            {editing ? "Done editing" : "Edit dashboard"}
            <ArrowRight size={14} aria-hidden="true" />
          </button>
        </div>
      </div>
      {editing && p.rename && <TitleField key={board.title} title={board.title} rename={p.rename} />}
      {editing ? (
        p.noKinds ? (
          <p className="sub mb-4">{p.noKinds}</p>
        ) : (
          p.kinds.length > 0 && (
            <div className="wrap mb-4" role="group" aria-label="Add a block">
              <span className="sub">Add a block</span>
              {p.kinds.map((k) => (
                <button
                  key={k.id}
                  type="button"
                  className="btn"
                  onClick={() => {
                    p.add(k.id);
                  }}
                >
                  <Plus size={12} aria-hidden="true" />
                  {k.label}
                </button>
              ))}
            </div>
          )
        )
      ) : (
        p.filters.length > 0 && (
          <div className="wrap mb-6">
            <Filter size={15} aria-hidden="true" />
            {p.filters.map((f) => (
              <select
                key={f.label}
                aria-label={f.label}
                className="max-w-full"
                value={f.value}
                onChange={(e) => {
                  f.set(e.target.value);
                }}
              >
                {f.options.map((o) => {
                  const { value, label } = typeof o === "string" ? { value: o, label: o } : o;
                  return (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  );
                })}
              </select>
            ))}
            <button type="button" className="link" onClick={p.resetFilters}>
              Reset
            </button>
            {p.filters.map(
              (f) =>
                f.note && (
                  <p key={f.label} className="sub w-full">
                    {f.note}
                  </p>
                ),
            )}
          </div>
        )
      )}
      <div className={"grid gap-5 lg:grid-cols-2 " + (editing ? "paper rounded-xl p-3" : "")}>
        {tiles.map((t, i) => (
          <div
            key={(t as Tile & { key?: string }).key ?? t.tile_id}
            className={"min-w-0 animate-rise " + (t.wide ? "lg:col-span-2" : "")}
            draggable={editing}
            onDragStart={(e) => {
              dragged.current = i;
              // Without data some browsers do not start to drag.
              e.dataTransfer.setData("text/plain", t.view_id);
            }}
            onDragOver={(e) => {
              if (editing && dragged.current !== null) e.preventDefault();
            }}
            onDrop={(e) => {
              e.preventDefault();
              if (editing && dragged.current !== null && dragged.current !== i) move(dragged.current, i);
              dragged.current = null;
            }}
            onDragEnd={() => {
              dragged.current = null;
            }}
          >
            {editing && (
              <div className="row mb-1 justify-end gap-0">
                <button
                  type="button"
                  className="icon"
                  title="Move earlier"
                  aria-label="Move earlier"
                  disabled={i === 0}
                  onClick={() => {
                    move(i, i - 1);
                  }}
                >
                  <ArrowUp size={15} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="icon"
                  title="Move later"
                  aria-label="Move later"
                  disabled={i === tiles.length - 1}
                  onClick={() => {
                    move(i, i + 1);
                  }}
                >
                  <ArrowDown size={15} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="icon"
                  title="Resize block"
                  aria-label="Resize block"
                  aria-pressed={t.wide}
                  onClick={() => {
                    p.change(tiles.map((x) => (x === t ? { ...x, wide: !x.wide } : x)));
                  }}
                >
                  {t.wide ? <Minimize2 size={14} aria-hidden="true" /> : <Maximize2 size={14} aria-hidden="true" />}
                </button>
                <button
                  type="button"
                  className="icon"
                  title="Remove block"
                  aria-label="Remove block"
                  onClick={() => {
                    p.change(tiles.filter((x) => x !== t));
                  }}
                >
                  <Trash2 size={14} aria-hidden="true" />
                </button>
              </div>
            )}
            {p.tileBody ? p.tileBody(t) : <SlotBlock title="Block" slot={p.slots?.[t.view_id]} chartKind={t.chart_kind} />}
          </div>
        ))}
        {tiles.length === 0 &&
          (editing ? (
            <p className="sub py-9 text-center lg:col-span-2">No blocks yet. Add one above.</p>
          ) : (
            <button
              type="button"
              className="box"
              onClick={() => {
                p.setEditing(true);
              }}
            >
              Add your first block
            </button>
          ))}
      </div>
    </div>
  );
}
