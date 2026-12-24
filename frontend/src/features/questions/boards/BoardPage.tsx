/** Step 16, one dashboard: the daily view, and the studio where blocks are added, moved, resized and removed. */
import { ArrowDown, ArrowRight, ArrowUp, ChevronLeft, Filter, House, Maximize2, Minimize2, Pin, Plus, Trash2 } from "lucide-react";
import { Alert } from "../../../components/Alert";
import type { Kind } from "../charts/data";
import { Select } from "../shell/controls";
import { SlotBlock, type Slot } from "./BlockBody";

/** No server type yet, step 16: GET /boards/{id} and its tiles. */
export type Tile = { tile_id: string; view_id: string; chart_kind?: Kind | null; wide: boolean };
export type Board = { board_id: string; title: string; revision: number; pinned: boolean; start_page: boolean; tiles: Tile[] };
export type BoardFilter = { label: string; options: string[]; value: string; set: (value: string) => void };
type Props = {
  board: Board;
  /** The run of each block, by view_id. */
  slots: Record<string, Slot>;
  editing: boolean;
  setEditing: (on: boolean) => void;
  back: () => void;
  togglePin: () => void;
  toggleStart: () => void;
  /** The kinds that the model offers (DSH-3). The labels of split and ranking are the dimension labels. */
  kinds: { id: string; label: string }[];
  add: (kind: string) => void;
  /** Every change of the layout, to be saved with `board.revision`. */
  change: (tiles: Tile[]) => void;
  filters: BoardFilter[];
  resetFilters: () => void;
  dateText?: string;
  /** The last save was refused (409) and the board was loaded again. */
  conflict?: boolean;
};

export function BoardPage(p: Props) {
  const { board, editing } = p;
  const tiles = board.tiles;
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
      <div className="split mb-5">
        <div className="min-w-0">
          <div className="cap mb-2">{editing ? "Studio · Saves automatically" : ["Daily view", p.dateText].filter(Boolean).join(" · ")}</div>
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
      {editing ? (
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
      ) : (
        p.filters.length > 0 && (
          <div className="wrap mb-6">
            <Filter size={15} aria-hidden="true" />
            {p.filters.map((f) => (
              <Select key={f.label} label={f.label} options={f.options} value={f.value} set={f.set} />
            ))}
            <button type="button" className="link" onClick={p.resetFilters}>
              Reset
            </button>
          </div>
        )
      )}
      <div className={"grid gap-5 lg:grid-cols-2 " + (editing ? "paper rounded-xl p-3" : "")}>
        {tiles.map((t, i) => (
          <div key={t.tile_id} className={"min-w-0 animate-rise " + (t.wide ? "lg:col-span-2" : "")}>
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
            <SlotBlock title="Block" slot={p.slots[t.view_id]} chartKind={t.chart_kind} />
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
