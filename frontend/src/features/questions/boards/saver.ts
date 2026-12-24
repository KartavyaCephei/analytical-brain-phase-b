/**
 * Saving the layout of one dashboard (DSH-2). A change shows at once. Saves go one after the other, each with the newest
 * layout and the revision of the last reply, so that the screen never gets a conflict with itself.
 */
import { useEffect, useState, useSyncExternalStore } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, ApiError, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";

type Board = Schemas["Board"];
type Tile = Schemas["Tile"];

/** `key` names a tile on the screen. It stays when the server gives a new tile its `tile_id`. */
export type ShownTile = Tile & { key: string; tile_id: string };
export type Layout = { title: string; tiles: ShownTile[] };
type State = {
  /** The layout on the screen while it is not the stored one. */
  draft: Layout | null;
  saving: boolean;
  failure: string | null;
  conflict: boolean;
};

class Saver {
  private state: State = { draft: null, saving: false, failure: null, conflict: false };
  private readonly listeners = new Set<() => void>();
  private readonly keys = new Map<string, string>();
  private revision = 0;
  private pending = false;
  private made = 0;

  constructor(
    private readonly client: QueryClient,
    private readonly id: string,
  ) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  snapshot = () => this.state;

  private set(next: Partial<State>) {
    this.state = { ...this.state, ...next };
    this.listeners.forEach((listener) => {
      listener();
    });
  }

  layout(board: Board, draft = this.state.draft): Layout {
    return draft ?? { title: board.title, tiles: board.tiles.map(({ tile_id = "", ...t }) => ({ ...t, tile_id, key: this.keys.get(tile_id) ?? tile_id })) };
  }

  newTile(view_id: string): ShownTile {
    return { key: "new-" + String(++this.made), tile_id: "", view_id, wide: false };
  }

  change(edit: (now: Layout) => Layout) {
    const board = this.client.getQueryData<Board>(["board", this.id]);
    if (!board) return;
    if (!this.state.draft) this.revision = board.revision;
    this.pending = true;
    this.set({ draft: edit(this.layout(board)), failure: null, conflict: false });
    void this.run();
  }

  /** The screen is left: a sentence that was read is not shown again. A change that is not saved stays. */
  leave() {
    this.set({ conflict: false, ...(this.state.draft ? {} : { failure: null }) });
  }

  retry() {
    this.pending = true;
    this.set({ failure: null });
    void this.run();
  }

  /** What was changed while a save ran, with the ids of that reply; null when nothing was. */
  private newer(ids: Map<string, string>): Layout | null {
    const now = this.state.draft;
    if (!this.pending || !now) return null;
    return { ...now, tiles: now.tiles.map((t) => ({ ...t, tile_id: ids.get(t.key) ?? t.tile_id })) };
  }

  private async run() {
    if (this.state.saving) return;
    this.set({ saving: true });
    const queryKey = ["board", this.id];
    while (this.pending && this.state.draft) {
      this.pending = false;
      const sent = this.state.draft;
      try {
        const reply = await api.saveBoard(this.id, {
          title: sent.title,
          tiles: sent.tiles.map((t) => ({ tile_id: t.tile_id, view_id: t.view_id, wide: t.wide ?? false, ...(t.chart_kind ? { chart_kind: t.chart_kind } : {}) })),
          revision: this.revision,
        });
        this.revision = reply.revision;
        const ids = new Map<string, string>();
        sent.tiles.forEach((t, i) => {
          const stored = reply.tiles[i]?.tile_id;
          if (!stored) return;
          ids.set(t.key, stored);
          this.keys.set(stored, t.key);
        });
        // A reading that is under way may still bring the layout from before.
        await this.client.cancelQueries({ queryKey });
        this.client.setQueryData(queryKey, reply);
        this.set({ draft: this.newer(ids) });
        void this.client.invalidateQueries({ queryKey: ["boards"] });
      } catch (error) {
        const code = error instanceof ApiError ? error.code : "";
        if (code === "conflict") {
          await this.client.refetchQueries({ queryKey });
          this.pending = false;
          this.set({ draft: null, conflict: true });
        } else if (code === "limit_reached" || code === "invalid_request") {
          // The server will never take this layout.
          this.pending = false;
          this.set({ draft: null, failure: errorText(error) });
        } else {
          this.pending = false;
          this.set({ failure: errorText(error) });
        }
      }
    }
    this.set({ saving: false });
  }
}

/** One saver for each dashboard, so that a save goes on when the screen is left and opened again. */
const savers = new WeakMap<QueryClient, Map<string, Saver>>();

export function useSaver(id: string) {
  const client = useQueryClient();
  const [saver] = useState(() => {
    const known = savers.get(client) ?? new Map<string, Saver>();
    savers.set(client, known);
    const found = known.get(id) ?? new Saver(client, id);
    known.set(id, found);
    return found;
  });
  useEffect(
    () => () => {
      saver.leave();
    },
    [saver],
  );
  return { saver, ...useSyncExternalStore(saver.subscribe, saver.snapshot) };
}
