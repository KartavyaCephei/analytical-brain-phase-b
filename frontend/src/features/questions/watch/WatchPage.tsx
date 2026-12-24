/** The watchlist with the data of the server (step 16). The check runs when the rules are there (DSH-10). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { HomeWatch } from "./HomeWatch";

type RuleBody = Schemas["WatchRuleBody"];

const RULES = ["watch-rules"];
const CHECK = ["watch-check"];

function Failed({ title, error, again }: { title: string; error: unknown; again: () => void }) {
  return (
    <Alert
      tone="err"
      role="alert"
      title={title}
      actions={
        <button type="button" className="btn" onClick={again}>
          Try again
        </button>
      }
    >
      <p>{errorText(error)}</p>
    </Alert>
  );
}

/** Two areas can have a measure with the same name: then the name of its area stands with it. */
function named(options: Schemas["WatchOptions"], areas: Schemas["AreaRef"][] = []): Schemas["WatchOptions"] {
  const label = (m: Schemas["WatchMeasure"]) => {
    const area = areas.find((a) => a.name === m.area)?.label;
    return area && options.measures.some((x) => x !== m && x.label === m.label) ? m.label + " · " + area : m.label;
  };
  return { ...options, measures: options.measures.map((m) => ({ ...m, label: label(m) })) };
}

export function WatchPage() {
  const client = useQueryClient();
  const list = useQuery({ queryKey: RULES, queryFn: api.rules, retry: false });
  const check = useQuery({ queryKey: CHECK, queryFn: api.checkRules, enabled: !!list.data, retry: false });
  /** After a change both are read again. A rule that is gone already is a change too. */
  const reread = (error: unknown) => {
    if (error && !(error instanceof ApiError && error.code === "not_found")) return;
    // The old results may not fit the changed rules.
    void client.resetQueries({ queryKey: CHECK });
    return client.invalidateQueries({ queryKey: RULES });
  };
  const save = useMutation({
    mutationFn: ({ body, id }: { body: RuleBody; id: string | undefined }) => (id ? api.saveRule(id, body) : api.createRule(body)),
    onSettled: (_, error) => reread(error),
  });
  const remove = useMutation({ mutationFn: api.deleteRule, onSettled: (_, error) => reread(error) });
  return (
    <>
      {list.error && <Failed title="The watchlist could not be loaded" error={list.error} again={() => void list.refetch()} />}
      {check.error && <Failed title="The rules could not be checked" error={check.error} again={() => void check.refetch()} />}
      {list.isPending && <p className="sub">Loading…</p>}
      {list.data && (
        <HomeWatch
          rules={list.data.rules}
          options={named(list.data.options, client.getQueryData<Schemas["MeReply"]>(["me"])?.areas)}
          {...(check.data ? { check: check.data } : {})}
          checkFailed={check.isError}
          save={(body, id) => save.mutateAsync({ body, id })}
          remove={(id) => remove.mutateAsync(id)}
        />
      )}
    </>
  );
}
