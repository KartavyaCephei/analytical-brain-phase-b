import { Select } from "../../../components/Select";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Trash2 } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { useModelDatasets } from "../../../api/builders";
import type { Schemas } from "../../../api/client";
import { modelKey } from "../../../api/model";
import { removeJoin, saveJoin, type Cardinality, type JoinDraft, type JoinType } from "../../../api/modelEdits";
import { Button } from "../../../components/Button";
import { Modal } from "../../../components/Modal";
import { FieldPicker } from "./FieldPicker";
import { datasetOf } from "./fields";
import { useModel } from "./modelContext";

type Join = Schemas["ModelJoin"];

const MATCHES: { value: Cardinality; label: string }[] = [
  { value: "many_to_one", label: "Many rows of the first table match one row of the second" },
  { value: "one_to_one", label: "Each row matches exactly one row" },
  { value: "one_to_many", label: "One row of the first table matches many rows of the second" },
  { value: "many_to_many", label: "Many rows match many rows (totals may count twice)" },
];

const TYPES: { value: JoinType; label: string }[] = [
  { value: "left", label: "Keep every row of the first table" },
  { value: "inner", label: "Keep only rows that match" },
];

type JoinEditorProps = {
  /** The join being edited; null to add one. */
  join: Join | null;
  /** For a new connection: the table to start with. */
  startTableId?: string | null;
  /** Replaces the usual title. */
  title?: string;
  /** Shown under the form. */
  children?: ReactNode;
  onClose: () => void;
};

/** Add or change how two tables connect: a column of each, and how their rows match. */
export function JoinEditor({ join, startTableId = null, title, children, onClose }: JoinEditorProps) {
  const queryClient = useQueryClient();
  const { notAvailable } = useModel();
  const datasets = useModelDatasets();
  const matchId = useId();
  const typeId = useId();
  // undefined until the user picks: a new connection then shows the starting table.
  const [picked, setFrom] = useState<string | null | undefined>(join === null ? undefined : (join.from_field_id ?? null));
  const [to, setTo] = useState<string | null>(join?.to_field_id ?? null);
  const [cardinality, setCardinality] = useState<Cardinality>(join?.cardinality ?? "many_to_one");
  const [joinType, setJoinType] = useState<JoinType>(join?.join_type ?? "left");
  const [problem, setProblem] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (body: JoinDraft) => saveJoin(join?.id ?? null, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: modelKey });
      notAvailable(join === null ? "Connection added." : "Connection saved.");
      onClose();
    },
    onError: (error) => {
      setProblem(error.message);
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => removeJoin(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: modelKey });
      notAvailable("Connection removed.");
      onClose();
    },
    onError: (error) => {
      setProblem(error.message);
    },
  });

  const list = datasets.data ?? [];
  // Picking a table selects its first column, so the starting table does the same.
  const from = picked !== undefined ? picked : (list.find((d) => d.id === startTableId)?.fields[0]?.id ?? null);
  const composite = (join?.from_columns.length ?? 0) > 1 || (join?.to_columns.length ?? 0) > 1;
  const submit = () => {
    if (composite || !datasetOf(list, from) || !datasetOf(list, to) || from === null || to === null) {
      setProblem("Choose a column in each table.");
      return;
    }
    if (datasetOf(list, from)?.id === datasetOf(list, to)?.id) {
      setProblem("Choose columns from two different tables.");
      return;
    }
    setProblem(null);
    save.mutate({ from_field_id: from, to_field_id: to, cardinality, join_type: joinType });
  };

  return (
    <Modal
      title={title ?? (join === null ? "Add a connection" : `Change ${join.from_name} → ${join.to_name}`)}
      onClose={onClose}
      actions={
        <>
          {join !== null && (
            <Button
              variant="ghost"
              icon={Trash2}
              disabled={remove.isPending}
              onClick={() => {
                remove.mutate(join.id);
              }}
            >
              Remove
            </Button>
          )}
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button icon={Check} disabled={save.isPending || datasets.isPending || composite} onClick={submit}>
            {save.isPending ? "Saving…" : "Save connection"}
          </Button>
        </>
      }
    >
      {datasets.isError ? (
        <p role="alert" className="text-err">
          We couldn&apos;t load your tables. Close this and try again.
        </p>
      ) : (
        <div className="flex flex-col gap-4">
          {join && <div className="rounded-lg bg-subtle p-3 text-sm">
            <strong>{join.from_name} → {join.to_name}</strong>
            <p>{join.description}</p>
            {join.from_columns.map((column, i) => <code className="block wrap-anywhere" key={column}>{column} → {join.to_columns[i]}</code>)}
            {join.match_pct != null && <p>{join.match_pct}% match</p>}
            {composite && <p>This connection uses multiple columns. Only single-column joins can be changed here.</p>}
          </div>}
          {!composite && <><p>Pick the column in each table that holds the same values (for example a retailer ID).</p>
          <FieldPicker label="First" datasets={list} value={from} onChange={setFrom} invalid={problem !== null && from === null} />
          <FieldPicker label="Second" datasets={list} value={to} onChange={setTo} invalid={problem !== null && to === null} />
          <div className="flex flex-col gap-1">
            <label htmlFor={matchId} className="text-xs font-medium text-text-2">
              How rows match
            </label>
            <Select
              id={matchId}
              value={cardinality}
              options={MATCHES}
              onChange={(e) => {
                setCardinality(e.target.value as Cardinality);
              }}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={typeId} className="text-xs font-medium text-text-2">
              Rows without a match
            </label>
            <Select
              id={typeId}
              value={joinType}
              options={TYPES}
              onChange={(e) => {
                setJoinType(e.target.value as JoinType);
              }}
            />
          </div>
          </>}
          {problem !== null && (
            <p role="alert" className="text-err">
              {problem}
            </p>
          )}
          {children}
        </div>
      )}
    </Modal>
  );
}
