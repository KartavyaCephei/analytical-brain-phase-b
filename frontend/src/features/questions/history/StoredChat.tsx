import { useEffect, useState } from "react";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { loadChat } from "../ask/chats";
import { go } from "../shell/route";

/** Loads a chat that is not in memory. When it has arrived, the shell shows the transcript in this place. */
export function StoredChat({ id }: { id: string }) {
  const [problem, setProblem] = useState("");
  const [round, again] = useState(0);
  useEffect(() => {
    let left = false;
    loadChat(id).catch((error: unknown) => {
      if (!left) setProblem(errorText(error));
    });
    return () => {
      left = true;
    };
  }, [id, round]);
  if (!problem)
    return (
      <p role="status" className="sub py-6">
        Opening conversation…
      </p>
    );
  return (
    <Alert
      tone="err"
      role="alert"
      title="This conversation cannot be opened"
      actions={
        <>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setProblem("");
              again(round + 1);
            }}
          >
            Try again
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              go("ask");
            }}
          >
            New question
          </button>
        </>
      }
    >
      <p>{problem}</p>
    </Alert>
  );
}
