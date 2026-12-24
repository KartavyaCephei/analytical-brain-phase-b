import { useState } from "react";
import { Alert } from "../../../components/Alert";
import { errorText } from "../../../api/errors";
import { go } from "../shell/route";
import { Conversations } from "./Conversations";
import { useConversations, useSave, useSettled } from "./data";

/** All conversations: the page, or `compact` in the drawer. `leave` closes the drawer. */
export function HistoryPage({ compact = false, leave }: { compact?: boolean; leave?: () => void }) {
  const [search, setSearch] = useState("");
  const [savedOnly, setSavedOnly] = useState(false);
  const { list, error, again, more } = useConversations({ q: useSettled(search.trim()), saved: savedOnly });
  const save = useSave();
  const to = (page: string, id?: string) => {
    leave?.();
    go(page, id);
  };
  return (
    <>
      {save.error && <Alert tone="err" role="alert" title={errorText(save.error)} />}
      {error && (
        <Alert
          tone="err"
          role="alert"
          title="The conversations could not be loaded"
          actions={
            <button type="button" className="btn" onClick={again}>
              Try again
            </button>
          }
        >
          <p>{errorText(error)}</p>
        </Alert>
      )}
      <Conversations
        compact={compact}
        list={list ?? (error ? { items: [] } : null)}
        search={search}
        setSearch={setSearch}
        savedOnly={savedOnly}
        setSavedOnly={setSavedOnly}
        open={(id) => { to("chat", id); }}
        openAll={() => { to("history"); }}
        newQuestion={() => { to("ask"); }}
        toggleSaved={(item) => { save.mutate({ id: item.conversation_id, saved: !item.saved }); }}
        loadMore={more}
      />
    </>
  );
}

