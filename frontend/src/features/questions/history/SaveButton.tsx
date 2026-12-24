import { Bookmark } from "lucide-react";
import { errorText } from "../../../api/errors";
import { useChats } from "../ask/chats";
import { useSave } from "./data";

/** Keep this chat under "Saved" (step 14). A chat without an answer is not stored yet. */
export function SaveButton({ id }: { id: string }) {
  const saved = useChats((s) => s.info[id]?.saved === true);
  const stored = useChats((s) => s.chats[id]?.some((t) => t.response ?? t.hidden) === true);
  const save = useSave();
  return (
    <>
      {save.error && (
        <span role="alert" className="sub text-err">
          {errorText(save.error)}
        </span>
      )}
      <button
        type="button"
        className="icon"
        title="Save conversation"
        aria-label="Save conversation"
        aria-pressed={saved}
        disabled={!stored || save.isPending}
        onClick={() => {
          save.mutate({ id, saved: !saved });
        }}
      >
        <Bookmark size={16} aria-hidden="true" fill={saved ? "currentColor" : "none"} />
      </button>
    </>
  );
}
