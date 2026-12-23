import { Select } from "../../../components/Select";
import {
  ArrowRight,
  Check,
  Clock,
  Info,
  MessageSquarePlus,
  Pencil,
  BadgeCheck,
  TriangleAlert,
  Undo2,
  UserRound,
  Wrench,
  X,
} from "lucide-react";
import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { ConfidenceBadge } from "../../../components/ConfidenceBadge";
import { StatusPill } from "../../../components/StatusPill";
import { inputClass } from "../../../components/inputStyles";
import {
  FIELD_ROLE_OPTIONS,
  LEAVE_IT,
  REJECT_REASONS,
  TAB_LABEL,
  confirmLabel,
  fieldRole,
  isAnswered,
  isColumn,
  isLeftAsIs,
  isReviewSection,
  nameNote,
  sourceLabel,
  type Card,
  type FieldRole,
} from "./cards";
import { EvidencePanel } from "./EvidencePanel";
import { useReview } from "./reviewContext";

export type Panel = "none" | "edit" | "reject";

type ReviewCardProps = {
  overview?: boolean;
  card: Card;
  /** Guided: one card, evidence inline, Confirm lives in the guided bar. */
  mode: "browse" | "guided";
  /** Guided review controls which panel is open (keys E and N). */
  panel?: Panel;
  onPanel?: (panel: Panel) => void;
  /** Called after Edit or Not right was answered (guided review moves on). */
  onActed?: () => void;
  /** Extra content under the proposal (columns, personal-data choice, synonyms...). */
  children?: ReactNode;
  /** Shown next to the title (e.g. "Affects 6 metrics"). */
  aside?: ReactNode;
  /** Show the tab name (Auto-approved list). */
  showSection?: boolean;
  /** Offer a bulk-selection checkbox. */
  selectable?: boolean;
  /** Heading level of the title. */
  level?: 2 | 3;
  /** Edit somewhere else (e.g. the metric builder) instead of the inline editor. */
  onEdit?: () => void;
};

const FOCUS_CARD = "[data-review-card]";
const TYPING = new Set(["INPUT", "TEXTAREA", "SELECT"]);

function moveFocus(from: HTMLElement, step: 1 | -1) {
  const all = [...document.querySelectorAll<HTMLElement>(FOCUS_CARD)];
  all[all.indexOf(from) + step]?.focus();
}

function answeredText(card: Card): { text: string; icon: typeof Check; tone: string } {
  if (isLeftAsIs(card)) return { text: "Left as it is", icon: X, tone: "text-muted" };
  if (card.status === "rejected") return { text: "Marked not right", icon: X, tone: "text-err" };
  if (card.status === "skipped") return { text: "Answer later", icon: Clock, tone: "text-muted" };
  if (card.status === "auto_approved") return { text: "Auto-approved", icon: BadgeCheck, tone: "text-info" };
  if (card.section === "issues") return { text: "Saved", icon: Wrench, tone: "text-ok" };
  return { text: "Confirmed", icon: Check, tone: "text-ok" };
}

function TechnicalName({ card }: { card: Card }) {
  const { showTechnical } = useReview();
  if (!showTechnical || card.technical_name === null) return null;
  return <p className="mt-0.5 font-mono text-xs break-all text-muted">{card.technical_name}</p>;
}

/** "Request a change" on a submitted review (spec 17). */
function RequestChange({ card }: { card: Card }) {
  const { requestChange } = useReview();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [sending, setSending] = useState(false);
  const id = useId();
  if (!open) {
    return (
      <Button variant="ghost" icon={MessageSquarePlus} className="h-8 px-2.5" onClick={() => { setOpen(true); }}>
        Request a change
      </Button>
    );
  }
  return (
    <div className="flex w-full flex-col gap-2 pt-2">
      <label htmlFor={id} className="text-sm font-medium text-text-2">
        What should change?
      </label>
      <textarea
        id={id}
        rows={2}
        value={reason}
        maxLength={500}
        className={`${inputClass} h-auto py-2`}
        onChange={(e) => { setReason(e.target.value); }}
      />
      <div className="flex gap-2">
        <Button
          variant="secondary"
          className="h-8"
          loading={sending}
          disabled={reason.trim() === ""}
          onClick={() => {
            setSending(true);
            void requestChange(card, reason.trim()).then((ok) => {
              setSending(false);
              if (ok) setOpen(false);
            });
          }}
        >
          Send request
        </Button>
        <Button variant="ghost" className="h-8" onClick={() => { setOpen(false); }}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

type EditorProps = {
  card: Card;
  /** Opened from "Wrong name" / "Wrong meaning": can also just mark it not right. */
  rejectReason: "wrong_name" | "wrong_meaning" | null;
  onDone: () => void;
  onCancel: () => void;
};

/** Spec 5.1 inline editor: name, description and, for columns, the type. */
function CardEditor({ card, rejectReason, onDone, onCancel }: EditorProps) {
  const { act } = useReview();
  const nameId = useId();
  const textId = useId();
  const typeId = useId();
  const [title, setTitle] = useState(card.title);
  const [proposal, setProposal] = useState(card.proposal ?? "");
  const startRole = fieldRole(card);
  const [role, setRole] = useState<FieldRole | null>(startRole);
  const isTerm = card.section === "terms";
  // What each kind of card may change (backend): facts only their wording (title).
  const titleOnly = card.section === "business" || card.object_type === "value_mapping";
  const nameLabel = isTerm ? "Term" : card.section === "business" ? "What we understood" : "Business name";
  const textLabel = isTerm ? "Meaning" : card.section === "issues" ? "What is wrong" : "Description";

  const save = () => {
    act(card.id, {
      action: "edit",
      title: title.trim() === "" ? card.title : title.trim(),
      ...(titleOnly ? {} : { proposal: proposal.trim() === "" ? card.proposal : proposal.trim() }),
      ...(role !== null && role !== startRole ? { field_role: role } : {}),
    });
    onDone();
  };

  return (
    <form
      className="flex flex-col gap-3 rounded-card border border-border bg-subtle p-4"
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onCancel();
        }
      }}
    >
      {rejectReason !== null && (
        <p className="text-sm text-text-2">
          {rejectReason === "wrong_name" ? "Tell us the right name." : "Tell us what it really means."}
        </p>
      )}
      <div className="flex flex-col gap-1.5">
        <label htmlFor={nameId} className="text-sm font-medium text-text-2">
          {nameLabel}
        </label>
        <input
          id={nameId}
          // The editor opens because the user asked for it: start typing straight away.
          autoFocus
          value={title}
          maxLength={200}
          className={`${inputClass} border-border-strong`}
          onChange={(e) => { setTitle(e.target.value); }}
        />
      </div>
      {!titleOnly && (
        <div className="flex flex-col gap-1.5">
          <label htmlFor={textId} className="text-sm font-medium text-text-2">
            {textLabel}
          </label>
          <textarea
            id={textId}
            rows={2}
            value={proposal}
            maxLength={1000}
            className={`${inputClass} h-auto border-border-strong py-2`}
            onChange={(e) => { setProposal(e.target.value); }}
          />
        </div>
      )}
      {isColumn(card) && (
        <div className="flex flex-col gap-1.5">
          <label htmlFor={typeId} className="text-sm font-medium text-text-2">
            Type
          </label>
          <Select
            id={typeId}
            value={role ?? ""}
            placeholder="Choose a type"
            className="w-48"
            options={FIELD_ROLE_OPTIONS}
            onChange={(e) => {
              const next = FIELD_ROLE_OPTIONS.find((o) => o.value === e.target.value);
              if (next !== undefined) setRole(next.value);
            }}
          />
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" icon={Check} className="h-9">
          Save and confirm
        </Button>
        {rejectReason !== null && (
          <Button
            variant="secondary"
            className="h-9"
            onClick={() => {
              act(card.id, { action: "reject", reason: rejectReason });
              onDone();
            }}
          >
            Just mark not right
          </Button>
        )}
        <Button variant="ghost" className="h-9" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** "Not right": quick reasons as chips, then the editor where it helps (spec 5.1). */
function NotRightPanel({ card, onDone, onEdit, onCancel }: { card: Card; onDone: () => void; onEdit: (reason: "wrong_name" | "wrong_meaning") => void; onCancel: () => void }) {
  const { act } = useReview();
  const groupId = useId();
  const noteId = useId();
  const [other, setOther] = useState(false);
  const [note, setNote] = useState("");
  return (
    <div className="flex flex-col gap-3 rounded-card border border-border bg-subtle p-4">
      <p id={groupId} className="text-sm font-medium text-text-2">
        Why is this not right?
      </p>
      <div role="group" aria-labelledby={groupId} className="flex flex-wrap gap-2">
        {REJECT_REASONS.map((reason) => (
          <button
            key={reason.value}
            type="button"
            aria-pressed={reason.value === "other" ? other : undefined}
            className={`rounded-full border px-3 py-1 text-sm transition-colors duration-150 ${
              reason.value === "other" && other
                ? "border-brand bg-brand-soft text-brand-text"
                : "border-border-strong bg-surface text-text-2 hover:bg-hover"
            }`}
            onClick={() => {
              if (reason.value === "wrong_name" || reason.value === "wrong_meaning") {
                onEdit(reason.value);
              } else if (reason.value === "other") {
                setOther(true);
              } else {
                act(card.id, { action: "reject", reason: reason.value });
                onDone();
              }
            }}
          >
            {reason.label}
          </button>
        ))}
      </div>
      {other && (
        <div className="flex flex-col gap-1.5">
          <label htmlFor={noteId} className="text-sm font-medium text-text-2">
            What&apos;s wrong?
          </label>
          <textarea
            id={noteId}
            rows={2}
            value={note}
            maxLength={500}
            autoFocus
            className={`${inputClass} h-auto border-border-strong py-2`}
            onChange={(e) => { setNote(e.target.value); }}
          />
        </div>
      )}
      <div className="flex gap-2">
        {other && (
          <Button
            variant="secondary"
            className="h-9"
            onClick={() => {
              act(card.id, { action: "reject", reason: "other", ...(note.trim() === "" ? {} : { note: note.trim() }) });
              onDone();
            }}
          >
            Mark not right
          </Button>
        )}
        <Button variant="ghost" className="h-9" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

/** Cards whose wording cannot be edited (card_store._EDITABLE): personal data changes in its own choice. */
const NOT_EDITABLE_TYPES = new Set(["pii_classification", "relationship", "hierarchy", "driver"]);

/** Spec 5.1: the review card. Collapses to one line after an action, with Undo. */
export function ReviewCard({
  card,
  mode,
  panel: controlledPanel,
  onPanel,
  onActed,
  children,
  aside,
  showSection = false,
  selectable = false,
  overview = false,
  level = 3,
  onEdit,
}: ReviewCardProps) {
  const review = useReview();
  const { act, openEvidence, canAct, readOnly, isSelected, toggleSelected } = review;
  const titleId = useId();
  const [ownPanel, setOwnPanel] = useState<Panel>("none");
  const [editReason, setEditReason] = useState<"wrong_name" | "wrong_meaning" | null>(null);
  const [changing, setChanging] = useState(false);
  const panel = controlledPanel ?? ownPanel;
  const setPanel = (next: Panel) => {
    if (next === "none") setEditReason(null);
    if (onPanel === undefined) setOwnPanel(next);
    else onPanel(next);
  };
  // canAct knows which tabs the role may act on (Review 2 and Review 3 alike).
  const allowed = canAct(card) && !readOnly;
  const isIssue = card.section === "issues";
  // Every answered or auto-approved item can still be edited; personal data changes in its own choice.
  const editableHere =
    card.kind !== "question" && card.section !== "privacy" && !NOT_EDITABLE_TYPES.has(card.object_type ?? "");
  const Heading = level === 2 ? "h2" : "h3";
  const done = () => {
    setPanel("none");
    setChanging(false);
    onActed?.();
  };

  const collapsed =
    !changing && (readOnly || isAnswered(card) || (card.status === "auto_approved" && mode === "browse"));

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    // Browse mode: shortcuts act on the focused card (guided review listens on the page).
    if (mode !== "browse" || event.target !== event.currentTarget || event.altKey || event.ctrlKey || event.metaKey) return;
    if (TYPING.has((event.target as HTMLElement).tagName)) return;
    const key = event.key.toLowerCase();
    if (["c", "e", "n", "u"].includes(key)) event.preventDefault();
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      moveFocus(event.currentTarget, event.key === "ArrowDown" ? 1 : -1);
    } else if (allowed && key === "c" && !collapsed) {
      act(card.id, { action: "confirm" });
    } else if (allowed && key === "e" && editableHere) {
      if (onEdit !== undefined) onEdit();
      else {
        setChanging(true);
        setPanel("edit");
      }
    } else if (allowed && key === "n") {
      if (isIssue) act(card.id, LEAVE_IT);
      else {
        setChanging(true);
        setPanel("reject");
      }
    } else if (allowed && key === "u" && isAnswered(card)) {
      act(card.id, { action: "undo" });
    }
  };

  const box = `rounded-card border bg-surface transition-colors duration-150 focus-visible:outline-2 ${
    mode === "guided" ? "border-transparent" : "border-border"
  }`;

  if (collapsed) {
    const state = answeredText(card);
    const Icon = state.icon;
    return (
      <article
        aria-label={card.title}
        data-kind={card.object_type ?? card.section}
        data-review-card={mode === "browse" ? "" : undefined}
        tabIndex={mode === "browse" ? 0 : undefined}
        onKeyDown={onKeyDown}
        className={`${box} flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2.5`}
      >
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Heading id={titleId} className="text-sm font-medium text-text">
              {card.title}
            </Heading>
            {showSection && isReviewSection(card.section) && (
              <span className="text-xs text-muted">{TAB_LABEL[card.section]}</span>
            )}
          </div>
          <TechnicalName card={card} />
          {(showSection || readOnly || card.status === "auto_approved") && card.proposal !== null && (
            <p className="mt-0.5 truncate text-sm text-muted">{card.proposal}</p>
          )}
        </div>
        <span className={`inline-flex items-center gap-1.5 text-sm font-medium ${state.tone}`}>
          <Icon aria-hidden="true" className="size-4" strokeWidth={2} />
          {state.text}
          {card.edited && card.status === "confirmed" && <span className="font-normal text-muted">· Changed</span>}
        </span>
        {readOnly
          ? review.submitted && canAct(card) && <RequestChange card={card} />
          : allowed && (
              <>
                {editableHere && (
                  <Button
                    variant="ghost"
                    icon={Pencil}
                    className="h-8 px-2.5"
                    aria-label={`Edit ${card.title}`}
                    onClick={() => {
                      if (onEdit !== undefined) onEdit();
                      else {
                        setChanging(true);
                        setPanel("edit");
                      }
                    }}
                  >
                    Edit
                  </Button>
                )}
                {card.status === "auto_approved" ? (
                  <Button variant="ghost" className="h-8 px-2.5" onClick={() => { setChanging(true); }}>
                    Change
                  </Button>
                ) : (
                  <Button
                    variant="ghost"
                    icon={Undo2}
                    className="h-8 px-2.5"
                    onClick={() => {
                      act(card.id, { action: "undo" });
                    }}
                  >
                    Undo
                  </Button>
                )}
              </>
            )}
        {/* a confirmed table still opens its columns */}
        {children !== undefined && <div className="basis-full">{children}</div>}
      </article>
    );
  }

  const note = nameNote(card);
  const source = mode === "browse" ? sourceLabel(card) : null;
  const affects = overview ? [] : card.impact?.affects ?? [];
  const selectableHere = selectable && allowed && card.status === "needs_you";

  return (
    <article
      aria-label={card.title}
      data-kind={card.object_type ?? card.section}
      data-review-card={mode === "browse" ? "" : undefined}
      tabIndex={mode === "browse" ? 0 : undefined}
      onKeyDown={onKeyDown}
      className={`${box} flex flex-col wrap-anywhere ${overview ? "gap-3" : "gap-4"} ${mode === "guided" ? "p-0" : "p-5"}`}
    >
      <header className="flex items-start gap-3">
        {selectableHere && (
          <Checkbox
            className="mt-1.5"
            aria-label={`Select ${card.title}`}
            checked={isSelected(card.id)}
            onChange={() => { toggleSelected(card.id); }}
          />
        )}
        <div className="min-w-0 flex-1">
          <Heading id={titleId} className={mode === "guided" ? "text-2xl font-bold tracking-tight text-text" : "text-base font-semibold text-text"}>
            {card.title}
          </Heading>
          <TechnicalName card={card} />
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
          {aside}
          {card.waiting_for !== null && (
            <span className="inline-flex items-center gap-1 rounded-full border border-border bg-hover px-2 py-0.5 text-xs font-medium text-text-2">
              <UserRound aria-hidden="true" className="size-3" strokeWidth={2} />
              Waiting for {card.waiting_for.name}
            </span>
          )}
          {card.status === "skipped" && <StatusPill status="skipped" />}
          {card.status === "auto_approved" && <StatusPill status="auto_approved" />}
          {card.confidence !== null && <ConfidenceBadge confidence={card.confidence} />}
        </div>
      </header>

      {source !== null && (
        <p className="-mt-2 text-xs font-medium text-muted">{source}</p>
      )}
      {card.proposal !== null && <p className="text-sm leading-6 text-text-2">{card.proposal}</p>}
      {note !== null && (
        <p className="flex gap-2 rounded-card border border-info-border bg-info-bg px-3 py-2 text-sm text-text-2">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-info" strokeWidth={1.75} />
          {note}
        </p>
      )}
      {children}
      {(affects.length > 0 || card.impact?.text != null) && !isIssue && (
        <div className="flex flex-col gap-0.5 text-sm">
          {card.impact?.text != null && (
            <p className="inline-flex items-center gap-1.5 text-text-2">
              <TriangleAlert aria-hidden="true" className="size-3.5 text-warn" strokeWidth={1.75} />
              {card.impact.text}
            </p>
          )}
          {affects.length > 0 && <p className="text-muted">Affects: {affects.join(", ")}</p>}
        </div>
      )}
      {isIssue && card.impact?.text != null && <p className="text-sm text-muted">{card.impact.text}</p>}

      {mode === "guided" ? (
        <div className="rounded-card border border-border bg-subtle p-4">
          <EvidencePanel card={card} wide={overview} />
        </div>
      ) : (
        <div>
          <button
            type="button"
            className="inline-flex items-center gap-1 text-sm font-medium text-brand-text underline-offset-2 hover:underline"
            onClick={() => { openEvidence(card); }}
          >
            Why we think this
            <ArrowRight aria-hidden="true" className="size-3.5" strokeWidth={2} />
          </button>
        </div>
      )}

      {panel === "edit" && (
        <CardEditor
          card={card}
          rejectReason={editReason}
          onDone={done}
          onCancel={() => {
            setPanel("none");
            setChanging(false);
          }}
        />
      )}
      {panel === "reject" && (
        <NotRightPanel
          card={card}
          onDone={done}
          onEdit={(reason) => {
            if (onEdit !== undefined) {
              // Edited elsewhere: record the reason; the user can edit it from there.
              act(card.id, { action: "reject", reason });
              done();
              return;
            }
            setEditReason(reason);
            setPanel("edit");
          }}
          onCancel={() => {
            setPanel("none");
            setChanging(false);
          }}
        />
      )}

      {allowed && panel === "none" && (
        <div className="flex flex-wrap items-center gap-2">
          {mode === "browse" && (
            <Button
              icon={isIssue ? Wrench : Check}
              className="h-9"
              onClick={() => {
                act(card.id, { action: "confirm" });
                setChanging(false);
              }}
            >
              {confirmLabel(card)}
            </Button>
          )}
          {editableHere && (
            <Button variant="secondary" icon={Pencil} className="h-9" onClick={() => { if (onEdit !== undefined) onEdit(); else setPanel("edit"); }}>
              Edit
            </Button>
          )}
          <Button
            variant="secondary"
            icon={X}
            className="h-9"
            onClick={() => {
              if (isIssue) {
                act(card.id, LEAVE_IT);
                done();
              } else setPanel("reject");
            }}
          >
            {isIssue ? "Leave it" : "Not right"}
          </Button>
          {changing && (
            <Button variant="ghost" className="h-9" onClick={() => { setChanging(false); }}>
              Cancel
            </Button>
          )}
        </div>
      )}
      {!allowed && !readOnly && card.status === "needs_you" && isReviewSection(card.section) && (
        <p className="text-sm text-muted">
          {card.section === "privacy" || card.section === "issues"
            ? "A data owner or admin reviews this item."
            : "A business reviewer or admin reviews this item."}
        </p>
      )}
    </article>
  );
}
