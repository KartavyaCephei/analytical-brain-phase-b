import { useRef, useState } from "react";
import { RotateCcw } from "lucide-react";
import { api, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { AnswerTable } from "../answer/AnswerTable";
import { isNumeric, type VisualData } from "../charts/data";
import { features } from "../shell/features";

type Props = {
  label: string;
  data: VisualData;
  truncated?: boolean;
  totals?: Record<string, string> | null;
  turnId: string;
  cardId: string;
  /** The place of the table in `tables` of the card. */
  index: number;
};
type Sort = Schemas["SortChoice"];
type State = { table?: Schemas["TableSpec"]; sort?: Sort; asked?: Sort; busy?: boolean; problem?: string };

/** A table of an answer. A cut list is sorted by the server, with a run of its view (SAV-10). */
export function SortedTable({ turnId, cardId, index, ...first }: Props) {
  const [state, set] = useState<State>({});
  const view = useRef<Promise<string>>(undefined);
  const latest = useRef(0);
  if (!features.views || !(first.truncated || first.data.truncated)) return <AnswerTable {...first} />;

  const data = state.table?.data ?? first.data;
  const run = async (sort: Sort) => {
    const mine = ++latest.current;
    set((s) => ({ ...s, asked: sort, busy: true, problem: "" }));
    let next: Partial<State>;
    try {
      view.current ??= api.createView({ turn_id: turnId, card_id: cardId, list: "tables", index }).then((v) => v.view_id);
      const id = await view.current.catch((error: unknown) => {
        view.current = undefined; // the next try makes it again
        throw error;
      });
      const result = await api.runView(id, { sort });
      next =
        result.status === "ok" && result.table?.data
          ? { table: result.table, sort }
          : { problem: result.message ?? "The sorted list could not be loaded." };
    } catch (error) {
      next = { problem: errorText(error) };
    }
    // a later click wins over the reply of an earlier one
    if (mine === latest.current) set((s) => ({ ...s, ...next, busy: false }));
  };
  const choose = (column: string) => {
    const now = state.busy ? state.asked : state.sort;
    const up = now?.column === column ? now.direction === "desc" : !isNumeric(data, data.columns.indexOf(column));
    void run({ column, direction: up ? "asc" : "desc" });
  };
  const { asked, table } = state;
  return (
    <div className="min-w-0 space-y-2" aria-busy={state.busy ?? false}>
      {state.busy && (
        <p role="status" className="sub">
          Sorting…
        </p>
      )}
      {state.problem && asked && (
        <Alert
          tone="err"
          role="alert"
          title={state.problem}
          actions={
            <button type="button" className="btn" onClick={() => void run(asked)}>
              <RotateCcw size={13} aria-hidden="true" />
              Try again
            </button>
          }
        />
      )}
      <AnswerTable
        label={first.label}
        data={data}
        truncated={table ? table.truncated : true}
        totals={table ? (table.grand_total_text ?? null) : (first.totals ?? null)}
        server={{ sort: state.sort, choose }}
      />
    </div>
  );
}
