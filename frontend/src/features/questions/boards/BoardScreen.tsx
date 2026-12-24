/** One dashboard with the data of the server (step 16). Each block runs alone (SAV-8); the server applies the filters. */
import { useRef, useState } from "react";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import type { BoardOptions } from "../../../api/later";
import { Alert } from "../../../components/Alert";
import { go } from "../shell/route";
import { useBlock } from "../saved/useBlock";
import { SlotBlock } from "./BlockBody";
import { boardHash, emptyState, PERIODS, useBoardState, type BoardState } from "./boardHash";
import { BoardPage, type BoardFilter } from "./BoardPage";
import { DeleteDialog } from "./DeleteDialog";
import { useSaver, type ShownTile } from "./saver";

type Board = Schemas["Board"];

function LiveTile({ tile, run }: { tile: ShownTile; run: Schemas["ViewRun"] }) {
  const slot = useBlock(tile.view_id, run);
  return <SlotBlock title="Block" slot={slot} chartKind={tile.chart_kind} />;
}

type Filters = BoardOptions["areas"][number]["filters"][number] & { area: string; areaLabel: string };

/** The period and one choice for each value filter of the options (DSH-5). */
function useFilters(options: BoardOptions | null | undefined, state: BoardState, set: (next: Partial<BoardState>) => void) {
  const areas = options?.areas ?? [];
  // A run takes one value for a dimension, so a dimension of two areas has one choice.
  const offered = areas
    .flatMap((a) => a.filters.map((f): Filters => ({ ...f, area: a.area, areaLabel: a.label })))
    .filter((f, i, all) => all.findIndex((x) => x.dimension === f.dimension) === i);
  const values = useQueries({
    queries: offered.map((f) => ({
      queryKey: ["values", f.area, f.dimension],
      queryFn: () => api.values(f.area, f.dimension),
      enabled: !state.editing,
      retry: false,
    })),
  });
  const period: BoardFilter = {
    label: "Period",
    options: [{ value: "", label: "Original" }, ...PERIODS.map((d) => ({ value: String(d), label: "Last " + String(d) + " days" }))],
    value: state.days ? String(state.days) : "",
    set: (value) => {
      set({ days: PERIODS.find((d) => String(d) === value) ?? null });
    },
  };
  const choices = offered.flatMap((f, i): BoardFilter[] => {
    const found = values[i]?.data;
    if (!found) return [];
    const all = found.values ?? [];
    const value = state.filters.find((x) => x.dimension === f.dimension)?.value ?? "";
    const listed = all.some((v) => v.value === value);
    return [
      {
        label: areas.length > 1 ? f.areaLabel + ": " + f.label : f.label,
        options: [{ value: "", label: "All" }, ...all, ...(value && !listed ? [{ value, label: value }] : [])],
        value,
        ...(found.truncated ? { note: "Not all values of " + f.label + " are listed." } : {}),
        set: (next) => {
          const others = state.filters.filter((x) => x.dimension !== f.dimension);
          set({ filters: next ? [...others, { dimension: f.dimension, value: next }] : others });
        },
      },
    ];
  });
  return [period, ...choices];
}

export function BoardScreen({ id }: { id: string }) {
  return <Screen key={id} id={id} />;
}

function Screen({ id }: { id: string }) {
  const client = useQueryClient();
  const state = useBoardState();
  const board = useQuery({ queryKey: ["board", id], queryFn: () => api.board(id), retry: false });
  const list = useQuery({ queryKey: ["boards"], queryFn: api.boards, retry: false });
  const { saver, draft, saving, failure, conflict } = useSaver(id);
  const [asking, setAsking] = useState(false);
  const adding = useRef(false);
  const set = (next: Partial<BoardState>) => {
    location.hash = boardHash(id, { ...state, ...next });
  };
  const filters = useFilters(list.data?.options, state, set);

  const update = (change: Partial<Board>) => {
    client.setQueryData<Board>(["board", id], (now) => now && { ...now, ...change });
    void client.invalidateQueries({ queryKey: ["boards"] });
  };
  const pin = useMutation({
    mutationFn: (pinned: boolean) => api.pinBoard(id, pinned),
    onSuccess: ({ pinned }) => {
      update({ pinned });
    },
  });
  const start = useMutation({
    mutationFn: (on: boolean) => api.startPage(on ? id : null),
    onSuccess: ({ board_id }) => {
      update({ start_page: board_id === id });
    },
  });
  const view = useMutation({
    mutationFn: (body: Schemas["ViewCreate"]) => api.createView(body),
    onSuccess: ({ view_id }) => {
      saver.change((now) => ({ ...now, tiles: [...now.tiles, saver.newTile(view_id)] }));
    },
    onSettled: () => {
      adding.current = false;
    },
  });

  if (!board.data || (board.error instanceof ApiError && board.error.code === "not_found"))
    return board.error ? (
      <Alert
        tone="err"
        role="alert"
        title="The dashboard could not be loaded"
        actions={
          <>
            <button type="button" className="btn" onClick={() => void board.refetch()}>
              Try again
            </button>
            <button
              type="button"
              className="link"
              onClick={() => {
                go("boards");
              }}
            >
              Dashboards
            </button>
          </>
        }
      >
        <p>{errorText(board.error)}</p>
      </Alert>
    ) : (
      <p role="status" className="sub">
        Loading…
      </p>
    );

  const layout = saver.layout(board.data, draft);
  const areas = list.data?.options?.areas ?? [];
  const kinds = areas.flatMap((a) =>
    a.kinds.map((k) => ({ id: a.area + " " + k.kind, label: areas.length > 1 ? a.label + ": " + k.label : k.label, area: a.area, kind: k.kind })),
  );
  const run: Schemas["ViewRun"] = {
    ...(state.days ? { period_days: state.days } : {}),
    ...(state.filters.length ? { filters: state.filters } : {}),
  };
  const error = pin.error ?? start.error ?? view.error;

  return (
    <>
      {error && <Alert tone="err" role="alert" title={errorText(error)} />}
      <BoardPage
        board={{ ...board.data, title: layout.title, tiles: layout.tiles }}
        tileBody={(tile) => <LiveTile tile={tile as ShownTile} run={run} />}
        editing={state.editing}
        setEditing={(editing) => {
          set({ editing });
        }}
        back={() => {
          go("boards");
        }}
        togglePin={() => {
          if (!pin.isPending) pin.mutate(!board.data.pinned);
        }}
        toggleStart={() => {
          if (!start.isPending) start.mutate(!board.data.start_page);
        }}
        kinds={kinds}
        noKinds={list.data && kinds.length === 0 ? "You can add a block by saving one from an answer." : undefined}
        add={(chosen) => {
          const kind = kinds.find((k) => k.id === chosen);
          if (!kind || adding.current) return;
          adding.current = true;
          view.mutate({ standard: kind.kind, area: kind.area });
        }}
        change={(tiles) => {
          saver.change((now) => ({ ...now, tiles: tiles as ShownTile[] }));
        }}
        rename={(title) => {
          saver.change((now) => ({ ...now, title }));
        }}
        remove={() => {
          setAsking(true);
        }}
        filters={filters}
        resetFilters={() => {
          set({ ...emptyState, editing: state.editing });
        }}
        saving={saving}
        saveFailure={failure}
        {...(draft ? { retrySave: () => { saver.retry(); } } : {})}
        conflict={conflict}
      />
      {asking && (
        <DeleteDialog
          close={() => {
            setAsking(false);
          }}
          remove={async () => {
            await api.deleteBoard(id).catch((e: unknown) => {
              if (!(e instanceof ApiError && e.code === "not_found")) throw e;
            });
            client.removeQueries({ queryKey: ["board", id] });
            void client.invalidateQueries({ queryKey: ["boards"] });
            go("boards");
          }}
        />
      )}
    </>
  );
}
