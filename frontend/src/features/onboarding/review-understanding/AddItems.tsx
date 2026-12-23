import { Select } from "../../../components/Select";
import { Plus } from "lucide-react";
import { useId, useState, type SyntheticEvent, type ReactNode } from "react";
import { ApiError } from "../../../api/client";
import {
  addDataProblem,
  addFact,
  addPersonalData,
  addTerm,
  addValueMeaning,
  type FactType,
  type PiiActionValue,
  type PiiClass,
  type SeverityValue,
} from "../../../api/userItems";
import { Button } from "../../../components/Button";
import { inputClass } from "../../../components/inputStyles";
import { PII_OPTIONS, type Card } from "./cards";


/** What a tab needs to let the user add their own items; undefined: the user cannot add. */
export type AddContext = {
  /** Columns the user can pick (the column cards of Tables & columns). */
  columns: readonly Card[];
  /** "Show" for personal data: data owners and admins only. */
  canShowPersonal: boolean;
  /** Called after an item is saved: refetch the cards. */
  onAdded: () => void;
};

const FACT_TYPES: readonly { value: FactType; label: string }[] = [
  { value: "industry", label: "Industry" },
  { value: "offering", label: "What you sell" },
  { value: "segment", label: "Business line" },
  { value: "channel", label: "Sales channel" },
  { value: "customer_type", label: "Customer type" },
  { value: "geography", label: "Where you operate" },
  { value: "fiscal_year", label: "Financial year" },
  { value: "currency", label: "Currency" },
];
const PII_CLASSES: readonly { value: PiiClass; label: string }[] = [
  { value: "name", label: "A person's name" },
  { value: "phone", label: "A phone number" },
  { value: "email", label: "An email address" },
  { value: "address", label: "An address" },
  { value: "dob", label: "A date of birth" },
  { value: "national_id", label: "A national ID" },
  { value: "tax_id", label: "A tax ID" },
  { value: "bank", label: "A bank account" },
  { value: "free_text_pii", label: "Text with personal data inside" },
];
const SEVERITIES: readonly { value: SeverityValue; label: string }[] = [
  { value: "critical", label: "Serious: numbers are wrong" },
  { value: "warning", label: "Worth fixing" },
  { value: "info", label: "Minor" },
];

function errorText(error: unknown): string {
  if (error instanceof ApiError && (error.status === 409 || error.status === 404 || error.status === 422)) {
    return error.message;
  }
  if (error instanceof ApiError && error.status === 403) return "Your role cannot add this.";
  return "We couldn't save it. Please try again.";
}

type Field = { label: string; control: (id: string) => ReactNode };

/** "Add …" button that opens a small form; on success it closes and refetches. */
function AddForm({
  label,
  fields,
  ready,
  save,
  onAdded,
  reset,
}: {
  label: string;
  fields: readonly Field[];
  ready: boolean;
  save: () => Promise<unknown>;
  onAdded: () => void;
  reset: () => void;
}) {
  const baseId = useId();
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) {
    return (
      <div>
        <Button variant="ghost" icon={Plus} onClick={() => { setOpen(true); }}>
          {label}
        </Button>
      </div>
    );
  }
  const close = () => {
    setOpen(false);
    setError(null);
    reset();
  };
  const submit = async (e: SyntheticEvent) => {
    e.preventDefault();
    if (!ready || saving) return;
    setSaving(true);
    setError(null);
    try {
      await save();
      close();
      onAdded();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSaving(false);
    }
  };
  return (
    <form
      aria-label={label}
      className="flex flex-col gap-3 rounded-card border border-border bg-subtle p-4"
      onSubmit={(e) => { void submit(e); }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          close();
        }
      }}
    >
      {fields.map((f, i) => {
        const id = `${baseId}-${String(i)}`;
        return (
          <div key={f.label} className="flex flex-col gap-1.5">
            <label htmlFor={id} className="text-sm font-medium text-text-2">
              {f.label}
            </label>
            {f.control(id)}
          </div>
        );
      })}
      <p className="text-xs text-muted">You added it, so it is saved as confirmed. You can still change it later.</p>
      {error !== null && (
        <p role="alert" className="text-sm text-err">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="h-9" disabled={!ready} loading={saving} loadingLabel="Saving…">
          Save
        </Button>
        <Button variant="ghost" className="h-9" onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

const input = `${inputClass} border-border-strong`;

function TextBox({ id, value, onChange, max = 500, multiline = false }: { id: string; value: string; onChange: (v: string) => void; max?: number; multiline?: boolean }) {
  return multiline ? (
    <textarea id={id} rows={2} value={value} maxLength={max} className={`${input} h-auto py-2`} onChange={(e) => { onChange(e.target.value); }} />
  ) : (
    <input id={id} value={value} maxLength={max} className={input} onChange={(e) => { onChange(e.target.value); }} />
  );
}

function Choice<T extends string>({ id, value, options, onChange, placeholder }: { id: string; value: T | ""; options: readonly { value: T; label: string }[]; onChange: (v: T) => void; placeholder?: string }) {
  return (
    <Select
      id={id}
      value={value}
      className="w-full max-w-sm"
      placeholder={placeholder ?? "Choose…"}
      options={options}
      onChange={(e) => {
        const next = options.find((o) => o.value === e.target.value);
        if (next !== undefined) onChange(next.value);
      }}
    />
  );
}

function columnOptions(columns: readonly Card[]) {
  return columns.map((c) => ({ value: c.object_id ?? "", label: c.title }));
}

/* Your business */
export function AddFact({ add }: { add: AddContext }) {
  const [type, setType] = useState<FactType | "">("");
  const [value, setValue] = useState("");
  return (
    <AddForm
      label="Add a fact"
      ready={type !== "" && value.trim() !== ""}
      reset={() => { setType(""); setValue(""); }}
      onAdded={add.onAdded}
      save={() => (type === "" ? Promise.resolve() : addFact({ fact_type: type, value: value.trim() }))}
      fields={[
        { label: "Kind of fact", control: (id) => <Choice id={id} value={type} options={FACT_TYPES} onChange={setType} /> },
        { label: "What is true about your business", control: (id) => <TextBox id={id} value={value} onChange={setValue} /> },
      ]}
    />
  );
}

/* Terms */
export function AddTerm({ add }: { add: AddContext }) {
  const [term, setTerm] = useState("");
  const [meaning, setMeaning] = useState("");
  const [words, setWords] = useState("");
  return (
    <AddForm
      label="Add a term"
      ready={term.trim() !== "" && meaning.trim() !== ""}
      reset={() => { setTerm(""); setMeaning(""); setWords(""); }}
      onAdded={add.onAdded}
      save={() =>
        addTerm({
          term: term.trim(),
          definition: meaning.trim(),
          synonyms: words.split(",").map((w) => w.trim()).filter((w) => w !== ""),
        })
      }
      fields={[
        { label: "Term", control: (id) => <TextBox id={id} value={term} onChange={setTerm} max={200} /> },
        { label: "Meaning", control: (id) => <TextBox id={id} value={meaning} onChange={setMeaning} max={2000} multiline /> },
        { label: "People also say (comma separated)", control: (id) => <TextBox id={id} value={words} onChange={setWords} /> },
      ]}
    />
  );
}

/* Tables & columns: what a value means */
export function AddValueMeaning({ add }: { add: AddContext }) {
  const [field, setField] = useState("");
  const [value, setValue] = useState("");
  const [meaning, setMeaning] = useState("");
  if (add.columns.length === 0) return null;
  return (
    <AddForm
      label="Add a value meaning"
      ready={field !== "" && value.trim() !== "" && meaning.trim() !== ""}
      reset={() => { setField(""); setValue(""); setMeaning(""); }}
      onAdded={add.onAdded}
      save={() => addValueMeaning({ field_id: field, value: value.trim(), meaning: meaning.trim() })}
      fields={[
        { label: "Column", control: (id) => <Choice id={id} value={field} options={columnOptions(add.columns)} onChange={setField} placeholder="Choose a column" /> },
        { label: "Value in the data", control: (id) => <TextBox id={id} value={value} onChange={setValue} /> },
        { label: "What it means", control: (id) => <TextBox id={id} value={meaning} onChange={setMeaning} /> },
      ]}
    />
  );
}

/* Personal data */
export function AddPersonalData({ add }: { add: AddContext }) {
  const [field, setField] = useState("");
  const [cls, setCls] = useState<PiiClass | "">("");
  const [action, setAction] = useState<PiiActionValue>("hide");
  if (add.columns.length === 0) return null;
  const actions = PII_OPTIONS.filter((o) => o.value !== "allow" || add.canShowPersonal).map((o) => ({
    value: o.value,
    label: `${o.label}: ${o.meaning}`,
  }));
  return (
    <AddForm
      label="Mark a column as personal data"
      ready={field !== "" && cls !== ""}
      reset={() => { setField(""); setCls(""); setAction("hide"); }}
      onAdded={add.onAdded}
      save={() => (cls === "" ? Promise.resolve() : addPersonalData({ field_id: field, pii_class: cls, action }))}
      fields={[
        { label: "Column", control: (id) => <Choice id={id} value={field} options={columnOptions(add.columns)} onChange={setField} placeholder="Choose a column" /> },
        { label: "It holds", control: (id) => <Choice id={id} value={cls} options={PII_CLASSES} onChange={setCls} /> },
        { label: "What we'll do", control: (id) => <Choice id={id} value={action} options={actions} onChange={setAction} /> },
      ]}
    />
  );
}

/* Data problems */
export function AddDataProblem({ add }: { add: AddContext }) {
  const [field, setField] = useState("");
  const [text, setText] = useState("");
  const [severity, setSeverity] = useState<SeverityValue>("warning");
  const options = [{ value: "", label: "Not about one column" }, ...columnOptions(add.columns)];
  return (
    <AddForm
      label="Add a data problem"
      ready={text.trim() !== ""}
      reset={() => { setField(""); setText(""); setSeverity("warning"); }}
      onAdded={add.onAdded}
      save={() => addDataProblem({ description: text.trim(), severity, field_id: field === "" ? null : field })}
      fields={[
        { label: "What is wrong", control: (id) => <TextBox id={id} value={text} onChange={setText} max={2000} multiline /> },
        {
          label: "Column (optional)",
          control: (id) => (
            <Select id={id} value={field} className="w-full max-w-sm" options={options} onChange={(e) => { setField(e.target.value); }} />
          ),
        },
        { label: "How serious", control: (id) => <Choice id={id} value={severity} options={SEVERITIES} onChange={setSeverity} /> },
      ]}
    />
  );
}
