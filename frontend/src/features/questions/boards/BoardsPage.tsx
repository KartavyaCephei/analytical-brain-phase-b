/** The dashboards of the user with the data of the server (step 16, DSH-1). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { go } from "../shell/route";
import { useBlock } from "../saved/useBlock";
import { Drawn } from "./BlockBody";
import { BoardLibrary } from "./BoardLibrary";
import { boardHash, emptyState } from "./boardHash";

/** The chart of one preview block. It runs alone; without a reply only the title of the block is there. */
function Preview({ viewId }: { viewId: string }) {
  const { result } = useBlock(viewId);
  const visual = result?.status === "ok" ? (result.trend ?? result.chart) : undefined;
  return visual ? <Drawn visual={visual} small /> : null;
}

export function BoardsPage() {
  const client = useQueryClient();
  const list = useQuery({ queryKey: ["boards"], queryFn: api.boards, retry: false });
  const reread = () => client.invalidateQueries({ queryKey: ["boards"] });
  const pin = useMutation({
    mutationFn: (to: { id: string; pinned: boolean }) => api.pinBoard(to.id, to.pinned),
    onSuccess: (_, { id }) => {
      // The pin of the board that was read before is old now.
      client.removeQueries({ queryKey: ["board", id] });
      return reread();
    },
  });
  if (list.error && !list.data)
    return (
      <Alert
        tone="err"
        role="alert"
        title="The dashboards could not be loaded"
        actions={
          <button type="button" className="btn" onClick={() => void list.refetch()}>
            Try again
          </button>
        }
      >
        <p>{errorText(list.error)}</p>
      </Alert>
    );
  return (
    <>
      {pin.error && <Alert tone="err" role="alert" title={errorText(pin.error)} />}
      <BoardLibrary
        boards={list.data?.boards}
        preview={(viewId) => <Preview viewId={viewId} />}
        create={async (title) => {
          const made = await api.createBoard({ title });
          client.setQueryData(["board", made.board_id], made);
          void reread();
          location.hash = boardHash(made.board_id, { ...emptyState, editing: true });
        }}
        open={(id) => {
          go("board", id);
        }}
        edit={(id) => {
          location.hash = boardHash(id, { ...emptyState, editing: true });
        }}
        pin={(id, pinned) => {
          if (!pin.isPending) pin.mutate({ id, pinned });
        }}
        remove={async (id) => {
          await api.deleteBoard(id).catch((e: unknown) => {
            if (!(e instanceof ApiError && e.code === "not_found")) throw e;
          });
          client.removeQueries({ queryKey: ["board", id] });
          await reread();
        }}
      />
    </>
  );
}
