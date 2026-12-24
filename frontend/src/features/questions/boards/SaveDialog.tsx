/** Puts a saved view on a dashboard of the user, or on a new one (DSH-4). */
import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../../../api/client";
import { errorText } from "../../../api/errors";
import type { Board } from "../../../api/later";
import { Alert } from "../../../components/Alert";
import { Dialog } from "../shell/Dialog";

const NEW = "new";

/** The board is read first, for its blocks and revision. After a conflict: once more. */
async function append(id: string, viewId: string, again = true): Promise<Board> {
  const board = await api.board(id);
  try {
    return await api.saveBoard(id, {
      title: board.title,
      tiles: [...board.tiles, { tile_id: "", view_id: viewId, wide: false }],
      revision: board.revision,
    });
  } catch (error) {
    if (again && error instanceof ApiError && error.code === "conflict") return append(id, viewId, false);
    throw error;
  }
}

export function SaveDialog({ viewId, title, close }: { viewId: string; title: string; close: () => void }) {
  const client = useQueryClient();
  const list = useQuery({ queryKey: ["boards"], queryFn: api.boards, retry: false });
  const [chosen, setChosen] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [saved, setSaved] = useState<Board | null>(null);
  const sending = useRef(false);
  const boards = list.data?.boards ?? [];
  const target = chosen ?? boards[0]?.board_id ?? NEW;
  const ready = list.data && (target !== NEW || name.trim());

  const send = async () => {
    if (sending.current || !ready) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    try {
      const board =
        target === NEW
          ? await api.createBoard({ title: name.trim(), tiles: [{ tile_id: "", view_id: viewId, wide: false }] })
          : await append(target, viewId);
      client.setQueryData(["board", board.board_id], board);
      void client.invalidateQueries({ queryKey: ["boards"] });
      setSaved(board);
    } catch (error) {
      setFailure(errorText(error));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };

  return (
    <Dialog title="Save to dashboard" close={close}>
      {saved ? (
        <div className="space-y-3">
          <p role="status" className="copy wrap-anywhere">
            Saved to {saved.title}
          </p>
          <a className="link" href={"#board/" + saved.board_id} onClick={close}>
            Open {saved.title}
          </a>
        </div>
      ) : (
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <p className="sub wrap-anywhere">{title}</p>
          {list.isPending && <p className="sub">Loading dashboards…</p>}
          {list.error && (
            <Alert
              tone="err"
              role="alert"
              title={errorText(list.error)}
              actions={
                <button type="button" className="btn" onClick={() => void list.refetch()}>
                  Try again
                </button>
              }
            />
          )}
          {list.data && (
            <select
              aria-label="Dashboard"
              className="field"
              value={target}
              onChange={(e) => {
                setChosen(e.target.value);
              }}
            >
              {boards.map((b) => (
                <option key={b.board_id} value={b.board_id}>
                  {b.title}
                </option>
              ))}
              <option value={NEW}>New dashboard</option>
            </select>
          )}
          {list.data && target === NEW && (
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
          )}
          {failure && <Alert tone="err" role="alert" title={failure} />}
          <button type="submit" className="primary" disabled={busy || !ready}>
            Save
          </button>
        </form>
      )}
    </Dialog>
  );
}
