import { ListSearch } from "../../../components/ListSearch";
import { matches } from "../../../components/matches";
import { Select } from "../../../components/Select";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, Pencil, Plus, RotateCw, X } from "lucide-react";
import { useId, useState } from "react";
import { decideRcaEvent, rcaEventsKey, saveRcaEvent, useRcaEvents, type RcaEvent, type RcaEventDraft } from "../../../api/rcaSheet";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { EmptyState } from "../../../components/EmptyState";
import { borderFor, inputClass } from "../../../components/inputStyles";
import { StatusPill } from "../../../components/StatusPill";
import { useModel } from "./modelContext";
import {
  EFFECT_TEXT,
  EMPTY_EVENT,
  eventErrors,
  KIND_TEXT,
  NAME_MAX,
  PILL,
  type Effect,
  type EventForm as Form,
  type Kind,
} from "./rcaFormat";
import { TabSkeleton } from "./TabStates";

function EventForm({
  initial,
  scope,
  onDone,
  eventId,
}: {
  initial: Form;
  scope: RcaEventDraft["scope"];
  onDone: () => void;
  eventId: string | null;
}) {
  const queryClient = useQueryClient();
  const ids = { name: useId(), kind: useId(), start: useId(), end: useId(), effect: useId(), err: useId() };
  const [form, setForm] = useState<Form>(initial);
  const [tried, setTried] = useState(false);
  const errors = eventErrors(form);
  const show = (key: keyof Form) => (tried ? errors[key] : undefined);
  // The end-before-start error shows as soon as both dates are picked.
  const endError = show("end_date") ?? (form.end_date !== "" && form.start_date !== "" ? errors.end_date : undefined);
  const save = useMutation({
    mutationFn: (body: RcaEventDraft) => saveRcaEvent(eventId, body),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: rcaEventsKey });
      onDone();
    },
  });
  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
  };
  return (
    <form
      aria-label={eventId === null ? "Add an event" : "Edit event"}
      className="flex flex-col gap-3 rounded-card border border-border bg-surface p-5"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        setTried(true);
        if (Object.keys(errors).length > 0) return;
        save.mutate({ ...form, name: form.name.trim(), scope });
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.name} className="text-sm font-medium text-text">
            Event name
          </label>
          <input
            id={ids.name}
            value={form.name}
            maxLength={NAME_MAX}
            aria-invalid={show("name") !== undefined}
            className={`${inputClass} ${borderFor(show("name") !== undefined)}`}
            onChange={(e) => {
              set("name", e.target.value);
            }}
          />
          {show("name") !== undefined && <p className="text-sm text-err">{show("name")}</p>}
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.kind} className="text-sm font-medium text-text">
            Kind
          </label>
          <Select
            id={ids.kind}
            value={form.kind}
            options={(Object.keys(KIND_TEXT) as Kind[]).map((k) => ({ value: k, label: KIND_TEXT[k] }))}
            onChange={(e) => {
              set("kind", e.target.value as Kind);
            }}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.start} className="text-sm font-medium text-text">
            Starts
          </label>
          <input
            id={ids.start}
            type="date"
            value={form.start_date}
            aria-invalid={show("start_date") !== undefined}
            className={`${inputClass} ${borderFor(show("start_date") !== undefined)}`}
            onChange={(e) => {
              set("start_date", e.target.value);
            }}
          />
          {show("start_date") !== undefined && <p className="text-sm text-err">{show("start_date")}</p>}
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.end} className="text-sm font-medium text-text">
            Ends
          </label>
          <input
            id={ids.end}
            type="date"
            value={form.end_date}
            aria-invalid={endError !== undefined}
            aria-describedby={endError !== undefined ? ids.err : undefined}
            className={`${inputClass} ${borderFor(endError !== undefined)}`}
            onChange={(e) => {
              set("end_date", e.target.value);
            }}
          />
          {endError !== undefined && (
            <p id={ids.err} role="alert" className="text-sm text-err">
              {endError}
            </p>
          )}
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.effect} className="text-sm font-medium text-text">
            Expected effect
          </label>
          <Select
            id={ids.effect}
            value={form.expected_effect}
            options={(Object.keys(EFFECT_TEXT) as Effect[]).map((k) => ({ value: k, label: EFFECT_TEXT[k] }))}
            onChange={(e) => {
              set("expected_effect", e.target.value as Effect);
            }}
          />
        </div>
      </div>
      {save.error !== null && (
        <Alert tone="err" role="alert" title="We couldn't save the event.">
          <p>{save.error.message}</p>
        </Alert>
      )}
      <div className="flex gap-2">
        <Button type="submit" icon={Check} className="h-9" disabled={save.isPending}>
          Save event
        </Button>
        <Button variant="secondary" className="h-9" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function dateRange(e: RcaEvent): string {
  return e.start_date === e.end_date ? e.start_date : `${e.start_date} to ${e.end_date}`;
}

function EventRow({ event, onEdit }: { event: RcaEvent; onEdit: () => void }) {
  const { canReview } = useModel();
  const queryClient = useQueryClient();
  const decide = useMutation({
    mutationFn: (decision: "approve" | "reject") => decideRcaEvent(event.id, decision),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: rcaEventsKey });
    },
  });
  const scope = event.scope.map((s) => (s.field_name === null ? s.member : `${s.field_name}: ${s.member}`));
  return (
    <li>
      <article aria-label={event.name} className="flex flex-col gap-2 rounded-card border border-border bg-surface p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex min-w-0 flex-col gap-0.5">
            <h3 className="font-semibold text-text">{event.name}</h3>
            <p className="text-sm text-text-2">
              {KIND_TEXT[event.kind]} · {dateRange(event)} · {EFFECT_TEXT[event.expected_effect]}
            </p>
            <p className="text-sm text-text-2">Where: {scope.length === 0 ? "Everywhere" : scope.join(", ")}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusPill status={PILL[event.status]} />
            {canReview && event.status !== "approved" && (
              <Button
                variant="secondary"
                icon={Check}
                className="h-8 px-2"
                aria-label={`Approve ${event.name}`}
                title="Approve"
                disabled={decide.isPending}
                onClick={() => {
                  decide.mutate("approve");
                }}
              />
            )}
            {canReview && event.status !== "rejected" && (
              <Button
                variant="secondary"
                icon={X}
                className="h-8 px-2"
                aria-label={`Reject ${event.name}`}
                title="Reject"
                disabled={decide.isPending}
                onClick={() => {
                  decide.mutate("reject");
                }}
              />
            )}
            {canReview && (
              <Button
                variant="secondary"
                icon={Pencil}
                className="h-8 px-2"
                aria-label={`Edit ${event.name}`}
                title="Edit"
                onClick={onEdit}
              />
            )}
          </div>
        </div>
        {decide.error !== null && (
          <p role="alert" className="text-sm text-err">
            {decide.error.message}
          </p>
        )}
      </article>
    </li>
  );
}

/** Review 3 Events tab (O4): dated outside events the "why did it change" answers may mention. */
export function EventsPanel() {
  const events = useRcaEvents();
  const { canReview } = useModel();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [search, setSearch] = useState("");

  if (events.isPending) return <TabSkeleton label="Loading events…" />;
  if (events.isError) {
    return (
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load the events."
        actions={
          <Button
            variant="secondary"
            icon={RotateCw}
            onClick={() => {
              void events.refetch();
            }}
          >
            Retry
          </Button>
        }
      >
        <p>Check your connection and try again. Nothing you changed is lost.</p>
      </Alert>
    );
  }
  const list = events.data;
  const found = list.filter((e) => matches(search, e.name, KIND_TEXT[e.kind], e.start_date, e.end_date));
  const done = () => {
    setAdding(false);
    setEditing(null);
  };
  return (
    <div className="flex flex-col gap-4">
      {canReview && !adding && editing === null && (
        <div className="flex justify-start">
          <Button
            icon={Plus}
            onClick={() => {
              setAdding(true);
            }}
          >
            Add event
          </Button>
        </div>
      )}
      {adding && <EventForm initial={EMPTY_EVENT} scope={[]} eventId={null} onDone={done} />}
      {list.length === 0 && !adding ? (
        <div className="rounded-card border border-border bg-surface">
          <EmptyState icon={CalendarDays} message="No events yet. Add festivals, price changes or other dated events." />
        </div>
      ) : (
        <>
        {list.length > 0 && (
          <ListSearch label="Search events" value={search} onChange={setSearch} shown={found.length} total={list.length} />
        )}
        <ul className="flex flex-col gap-3" aria-label="Events">
          {found.map((e) =>
            editing === e.id ? (
              <li key={e.id}>
                <EventForm
                  initial={{
                    name: e.name,
                    kind: e.kind,
                    start_date: e.start_date,
                    end_date: e.end_date,
                    expected_effect: e.expected_effect,
                  }}
                  scope={e.scope.map((s) => ({ field_id: s.field_id, member: s.member }))}
                  eventId={e.id}
                  onDone={done}
                />
              </li>
            ) : (
              <EventRow
                key={e.id}
                event={e}
                onEdit={() => {
                  setEditing(e.id);
                }}
              />
            ),
          )}
        </ul>
        </>
      )}
    </div>
  );
}
