import { ListSearch } from "../../../components/ListSearch";
import { matches } from "../../../components/matches";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Check, ChevronRight, Layers, Plus, Trash2 } from "lucide-react";
import { useId, useState } from "react";
import { useModelDatasets } from "../../../api/builders";
import type { Schemas } from "../../../api/client";
import { modelKey } from "../../../api/model";
import { removeHierarchy, saveHierarchy, type HierarchyDraft } from "../../../api/modelEdits";
import { Button } from "../../../components/Button";
import { ConfidenceBadge } from "../../../components/ConfidenceBadge";
import { EmptyState } from "../../../components/EmptyState";
import { borderFor, inputClass } from "../../../components/inputStyles";
import { StatusPill } from "../../../components/StatusPill";
import { FieldPicker } from "./FieldPicker";
import { ItemActions } from "./ItemActions";
import { useModel } from "./modelContext";
import { Technical } from "./TabStates";
import { useTabActions } from "./tabActions";

type Hierarchy = Schemas["ModelHierarchy"];
type Level = Schemas["ModelLevel"];
/** A level while editing: `key` stays the same when it is renamed or moved. */
type DraftLevel = { key: number; name: string; field_id: string | null };

/** Top level first (level 1 = top), whatever order the API sends them in. */
function topDown(levels: readonly Level[]): Level[] {
  return [...levels].sort((a, b) => a.level_no - b.level_no);
}

type ChainEditorProps = {
  /** The set of levels being changed; null to add a new one. */
  hierarchy: Hierarchy | null;
  onDone: (message: string) => void;
  onCancel: () => void;
};

/**
 * Name the set of levels, then add, remove, rename and reorder its levels (top first),
 * each one a column. Saved to the server (PUT / POST /model/hierarchies).
 */
function ChainEditor({ hierarchy, onDone, onCancel }: ChainEditorProps) {
  const errorId = useId();
  const nameId = useId();
  const queryClient = useQueryClient();
  const datasets = useModelDatasets();
  const [name, setName] = useState(hierarchy?.name ?? "");
  const [draft, setDraft] = useState<DraftLevel[]>(() =>
    hierarchy === null
      ? [{ key: 0, name: "", field_id: null }]
      : topDown(hierarchy.levels).map((l, i) => ({ key: i, name: l.name, field_id: l.field_id ?? null })),
  );
  const [nextKey, setNextKey] = useState(draft.length);
  const [tried, setTried] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const after = (message: string) => {
    void queryClient.invalidateQueries({ queryKey: modelKey });
    onDone(message);
  };
  const save = useMutation({
    mutationFn: (body: HierarchyDraft) => saveHierarchy(hierarchy?.id ?? null, body),
    onSuccess: () => {
      after(hierarchy === null ? "Levels added." : "Your changes to these levels are saved.");
    },
    onError: (error) => {
      setProblem(error.message);
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => removeHierarchy(id),
    onSuccess: () => {
      after("Levels removed.");
    },
    onError: (error) => {
      setProblem(error.message);
    },
  });

  const unnamed = draft.some((l) => l.name.trim() === "");
  const unpicked = draft.some((l) => l.field_id === null);
  const fields = draft.map((l) => l.field_id).filter((f) => f !== null);
  const twice = new Set(fields).size !== fields.length;
  const missingName = name.trim() === "";
  const invalid = unnamed || unpicked || twice || missingName;
  const message = missingName
    ? "Give these levels a name."
    : unnamed
      ? "Give every level a name, or remove it."
      : unpicked
        ? "Choose a column for every level."
        : "Each level needs its own column.";

  const move = (index: number, by: -1 | 1) => {
    setDraft((old) => {
      const next = [...old];
      const [item] = next.splice(index, 1);
      if (item !== undefined) next.splice(index + by, 0, item);
      return next;
    });
  };
  const update = (key: number, change: Partial<DraftLevel>) => {
    setDraft((old) => old.map((l) => (l.key === key ? { ...l, ...change } : l)));
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex max-w-md flex-col gap-1">
        <label htmlFor={nameId} className="text-xs font-medium text-text-2">
          Name of these levels
        </label>
        <input
          id={nameId}
          type="text"
          value={name}
          maxLength={200}
          placeholder="e.g. Sales team"
          aria-invalid={tried && missingName}
          className={`${inputClass} ${borderFor(tried && missingName)} h-9`}
          onChange={(e) => {
            setName(e.target.value);
          }}
        />
      </div>
      <ol className="flex flex-col gap-3">
        {draft.map((level, i) => {
          const label = level.name.trim() === "" ? `level ${String(i + 1)}` : level.name;
          return (
            <li key={level.key} className="flex flex-col gap-2 rounded-card border border-border p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="w-6 text-right text-xs text-muted tabular-nums">{i + 1}</span>
                <input
                  type="text"
                  aria-label={`Name of level ${String(i + 1)}`}
                  aria-invalid={tried && level.name.trim() === ""}
                  aria-describedby={tried && invalid ? errorId : undefined}
                  value={level.name}
                  maxLength={100}
                  className={`${inputClass} ${borderFor(tried && level.name.trim() === "")} h-9 max-w-xs flex-1`}
                  onChange={(e) => {
                    update(level.key, { name: e.target.value });
                  }}
                />
                <Button
                  variant="ghost"
                  icon={ArrowUp}
                  className="h-9 px-2"
                  aria-label={`Move ${label} up`}
                  disabled={i === 0}
                  onClick={() => {
                    move(i, -1);
                  }}
                />
                <Button
                  variant="ghost"
                  icon={ArrowDown}
                  className="h-9 px-2"
                  aria-label={`Move ${label} down`}
                  disabled={i === draft.length - 1}
                  onClick={() => {
                    move(i, 1);
                  }}
                />
                <Button
                  variant="ghost"
                  icon={Trash2}
                  className="h-9 px-2"
                  aria-label={`Remove ${label}`}
                  disabled={draft.length === 1}
                  onClick={() => {
                    setDraft((old) => old.filter((l) => l.key !== level.key));
                  }}
                />
              </div>
              <div className="pl-8">
                <FieldPicker
                  label={`Level ${String(i + 1)}`}
                  datasets={datasets.data ?? []}
                  value={level.field_id}
                  invalid={tried && level.field_id === null}
                  onChange={(fieldId) => {
                    update(level.key, { field_id: fieldId });
                  }}
                />
              </div>
            </li>
          );
        })}
      </ol>
      <div>
        <Button
          variant="secondary"
          icon={Plus}
          className="h-9"
          onClick={() => {
            setDraft((old) => [...old, { key: nextKey, name: "", field_id: null }]);
            setNextKey((k) => k + 1);
          }}
        >
          Add level
        </Button>
      </div>
      {tried && invalid && (
        <p id={errorId} role="alert" className="text-sm text-err">
          {message}
        </p>
      )}
      {problem !== null && (
        <p role="alert" className="text-sm text-err">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          icon={Check}
          className="h-9"
          disabled={save.isPending}
          onClick={() => {
            if (invalid) {
              setTried(true);
              return;
            }
            setProblem(null);
            save.mutate({
              name: name.trim(),
              kind: hierarchy?.kind ?? null,
              levels: draft.map((l) => ({ name: l.name.trim(), field_id: l.field_id ?? "" })),
            });
          }}
        >
          {save.isPending ? "Saving…" : "Save levels"}
        </Button>
        <Button variant="secondary" className="h-9" onClick={onCancel}>
          Cancel
        </Button>
        {hierarchy !== null && (
          <Button
            variant="ghost"
            icon={Trash2}
            className="h-9"
            disabled={remove.isPending}
            onClick={() => {
              remove.mutate(hierarchy.id);
            }}
          >
            Remove these levels
          </Button>
        )}
      </div>
    </div>
  );
}

function Chain({ hierarchy }: { hierarchy: Hierarchy }) {
  const { showTechnical, canReview, stateOf, notAvailable } = useModel();
  const [editing, setEditing] = useState(false);
  const levels = topDown(hierarchy.levels);
  return (
    <article aria-label={hierarchy.name} className="flex flex-col gap-3 rounded-card border border-border bg-surface p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h3 className="text-lg font-semibold tracking-tight text-text">{hierarchy.name}</h3>
          {showTechnical && hierarchy.kind !== null && <Technical>{hierarchy.kind}</Technical>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {hierarchy.confidence !== null && <ConfidenceBadge confidence={hierarchy.confidence} />}
          <StatusPill status={stateOf(hierarchy)} />
          {!editing && (
            <ItemActions
              item={hierarchy}
              name={hierarchy.name}
              onEdit={
                canReview
                  ? () => {
                      setEditing(true);
                    }
                  : undefined
              }
            />
          )}
        </div>
      </div>
      {editing ? (
        <ChainEditor
          hierarchy={hierarchy}
          onCancel={() => {
            setEditing(false);
          }}
          onDone={(message) => {
            setEditing(false);
            notAvailable(message);
          }}
        />
      ) : (
        <ol aria-label={`Levels of ${hierarchy.name}, top first`} className="flex flex-wrap items-center gap-y-2 text-sm text-text">
          {levels.map((level, i) => (
            <li key={`${String(level.level_no)}-${level.name}`} className="inline-flex items-center">
              {i > 0 && <ChevronRight aria-hidden="true" className="mx-1.5 size-4 text-faint" strokeWidth={1.75} />}
              <span className="rounded-full bg-hover px-2.5 py-1 font-medium">{level.name}</span>
            </li>
          ))}
        </ol>
      )}
    </article>
  );
}

/** Spec Tab 5 (B3.7): one row per set of levels, top first; add, rename, reorder or remove (saved). */
export function LevelsPanel({ hierarchies }: { hierarchies: Hierarchy[] }) {
  const { canReview, notAvailable } = useModel();
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState("");
  const found = hierarchies.filter((h) => matches(search, h.name, ...h.levels.map((l) => l.name)));

  const addCard = adding && (
    <article aria-label="New levels" className="flex flex-col gap-3 rounded-card border border-brand bg-surface p-5">
      <h3 className="text-lg font-semibold tracking-tight text-text">Add levels</h3>
      <ChainEditor
        hierarchy={null}
        onCancel={() => {
          setAdding(false);
        }}
        onDone={(message) => {
          setAdding(false);
          notAvailable(message);
        }}
      />
    </article>
  );
  const confirmAll = useTabActions();
  const addButton = canReview && !adding && (
    <div>
      <Button
        icon={Plus}
        className="h-9"
        onClick={() => {
          setAdding(true);
        }}
      >
        Add levels
      </Button>
    </div>
  );

  return (
    <div className="flex flex-col gap-4">
      {(addButton !== false || confirmAll !== null) && (
        <div className="flex flex-wrap items-center gap-2">
          {confirmAll}
          {addButton}
        </div>
      )}
      {addCard}
      {hierarchies.length === 0 && !adding ? (
        <div className="rounded-card border border-border bg-surface">
          <EmptyState icon={Layers} message="We didn't find any levels in your data." />
        </div>
      ) : (
        <>
          {hierarchies.length > 0 && (
            <ListSearch label="Search levels" value={search} onChange={setSearch} shown={found.length} total={hierarchies.length} />
          )}
          {found.map((h) => <Chain key={h.id} hierarchy={h} />)}
        </>
      )}
    </div>
  );
}
