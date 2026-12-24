import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { EvidenceSheet } from "./EvidenceSheet";

/** Step 12. Loaded when it is opened, each time again: the rights of today decide what is shown. */
export function Evidence({ turns }: { turns: { turnId: string; question: string }[] }) {
  const [turnId, choose] = useState(turns.at(-1)?.turnId ?? "");
  const { data, error, refetch, isFetching } = useQuery({ queryKey: ["evidence", turnId], queryFn: () => api.evidence(turnId), retry: false, gcTime: 0 });
  return (
    <>
      {turns.length > 1 && (
        <select
          aria-label="Choose the answer"
          className="mb-4 w-full truncate rounded-lg border border-border bg-page p-3"
          value={turnId}
          onChange={(e) => {
            choose(e.target.value);
          }}
        >
          {turns.map((t) => (
            <option key={t.turnId} value={t.turnId}>
              {t.question}
            </option>
          ))}
        </select>
      )}
      {data ? (
        <EvidenceSheet evidence={data} />
      ) : error && !isFetching ? (
        <Alert
          tone="err"
          role="alert"
          title="The evidence could not be loaded"
          actions={
            <button type="button" className="btn" onClick={() => void refetch()}>
              Try again
            </button>
          }
        >
          <p>{errorText(error)}</p>
        </Alert>
      ) : (
        <p role="status" className="sub">
          Loading the evidence…
        </p>
      )}
    </>
  );
}
