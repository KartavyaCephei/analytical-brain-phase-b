import { Check, Pencil, Undo2, X } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import type { Schemas } from "../../../api/client";
import type { CardAction } from "../../../api/onboarding";
import { Button } from "../../../components/Button";
import { inputClass } from "../../../components/inputStyles";
import { Modal } from "../../../components/Modal";
import { REJECT_REASONS } from "../review-understanding/cards";
import { useModel, type ModelItem } from "./modelContext";
import { defaultPer, startOption } from "./review3";

type Reason = Schemas["RejectReason"];

/** Spec 5.1 "Not right": quick reasons as chips; "Other" asks what is wrong. */
export function NotRightReasons({
  question = "Why is this not right?",
  onPick,
  onCancel,
}: {
  question?: string;
  onPick: (reason: Reason, note?: string) => void;
  onCancel?: () => void;
}) {
  const groupId = useId();
  const noteId = useId();
  const [other, setOther] = useState(false);
  const [note, setNote] = useState("");
  return (
    <div className="flex flex-col gap-3">
      <p id={groupId} className="text-sm font-medium text-text-2">
        {question}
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
              if (reason.value === "other") setOther(true);
              else onPick(reason.value);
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
            onChange={(e) => {
              setNote(e.target.value);
            }}
          />
        </div>
      )}
      {(other || onCancel !== undefined) && (
        <div className="flex gap-2">
          {other && (
            <Button
              variant="secondary"
              className="h-9"
              onClick={() => {
                onPick("other", note.trim() === "" ? undefined : note.trim());
              }}
            >
              Mark not right
            </Button>
          )}
          {onCancel !== undefined && (
            <Button variant="ghost" className="h-9" onClick={onCancel}>
              Cancel
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

type ItemActionsProps = {
  item: ModelItem;
  /** The item's business name, for the buttons' labels ("Confirm Sales team"). */
  name: string;
  /**
   * icons: ✓ and ✕ (table rows, levels); risk: "Keep separate" and "Change" (a connection
   * with a double counting risk); buttons: "Confirm" and "Not right" with words (details);
   * row: small "Confirm" and "Not right" buttons with words, named after the item (list rows).
   */
  look?: "icons" | "risk" | "buttons" | "row";
  /**
   * Edit the item (opens the panel's editor). Shown in every state, also when the item is
   * confirmed or auto-approved, and when it has no card (e.g. one the user added).
   */
  onEdit?: (() => void) | undefined;
  /** For "Change": the item's own filled-in form, shown with the reasons inside it. */
  changeForm?: ((reasons: ReactNode, close: () => void) => ReactNode) | undefined;
};

function EditButton({ name, onEdit, words }: { name: string; onEdit: () => void; words: boolean }) {
  return (
    <Button
      variant="secondary"
      icon={Pencil}
      className={words ? "h-8 px-2.5" : "h-8 px-2!"}
      aria-label={`Edit ${name}`}
      onClick={onEdit}
    >
      {words ? "Edit" : undefined}
    </Button>
  );
}

/**
 * Confirm, Not right and Undo for a model item, through its Review 3 card (PATCH
 * /cards/{id}). Nothing is shown when the item has no card or the user can't act on it.
 */
export function ItemActions({ item, name, look = "icons", onEdit, changeForm }: ItemActionsProps) {
  const core = <CardButtons item={item} name={name} look={look} changeForm={changeForm} />;
  if (onEdit === undefined) return core;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {core}
      <EditButton name={name} onEdit={onEdit} words={look !== "icons"} />
    </div>
  );
}

/**
 * What Confirm sends. A question card (a rule asked as a question) takes an answer, not a
 * plain confirm: Confirm picks the option the data suggests, else the first value.
 */
function confirmBody(card: Schemas["ReviewCard"]): CardAction {
  if (card.kind !== "question") return { action: "confirm" };
  const option = startOption(card) ?? card.options.find((o) => o.kind === "value");
  if (option === undefined || option.kind === "other") return { action: "confirm" };
  return { action: "answer", option_id: option.id, per: defaultPer(card) };
}

function CardButtons({ item, name, look = "icons", changeForm }: Omit<ItemActionsProps, "onEdit">) {
  const { cardFor, canActOn, act } = useModel();
  const [asking, setAsking] = useState(false);
  // The button pressed is replaced (Confirm -> Undo): focus moves to the new one, so
  // keyboard users keep their place (and Esc still closes a drawer around it).
  const [acted, setActed] = useState(false);
  const card = cardFor(item);
  if (card === undefined || !canActOn(card)) return null;

  const open = card.status === "needs_you" || card.status === "skipped";
  if (!open) {
    if (card.status === "auto_approved") {
      // Approved by us, not by a person: the user can still confirm it themselves.
      return (
        <Button
          variant="secondary"
          icon={Check}
          className="h-8 px-2.5"
          aria-label={`Confirm ${name}`}
          autoFocus={acted}
          onClick={() => {
            setActed(true);
            act(card.id, confirmBody(card));
          }}
        >
          Confirm
        </Button>
      );
    }
    return (
      <Button
        variant="ghost"
        icon={Undo2}
        className="h-8 px-2.5"
        aria-label={`Undo ${name}`}
        autoFocus={acted}
        onClick={() => {
          setActed(true);
          act(card.id, { action: "undo" });
        }}
      >
        Undo
      </Button>
    );
  }

  const risk = look === "risk";
  const reject = (reason: Reason, note?: string) => {
    setActed(true);
    act(card.id, { action: "reject", reason, ...(note === undefined ? {} : { note }) });
    setAsking(false);
  };
  const close = () => {
    setAsking(false);
  };
  const reasons = (
    <NotRightReasons
      question={risk ? "Why should these be joined differently?" : "Why is this not right?"}
      onPick={reject}
    />
  );

  return (
    <>
      {look === "row" ? (
        <div className="flex flex-wrap gap-1.5">
          <Button
            icon={Check}
            className="h-8 px-2.5"
            aria-label={`Confirm ${name}`}
            autoFocus={acted}
            onClick={() => {
              setActed(true);
              act(card.id, confirmBody(card));
            }}
          >
            Confirm
          </Button>
          <Button
            variant="secondary"
            icon={X}
            className="h-8 px-2.5"
            aria-label={`Not right: ${name}`}
            onClick={() => {
              setAsking(true);
            }}
          >
            Not right
          </Button>
        </div>
      ) : look === "icons" ? (
        <div className="flex gap-1">
          <Button
            variant="secondary"
            icon={Check}
            className="h-8 px-2!"
            aria-label={`Confirm ${name}`}
            autoFocus={acted}
            onClick={() => {
              setActed(true);
              act(card.id, confirmBody(card));
            }}
          />
          <Button
            variant="secondary"
            icon={X}
            className="h-8 px-2!"
            aria-label={`Not right: ${name}`}
            onClick={() => {
              setAsking(true);
            }}
          />
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button
            icon={Check}
            className={risk ? "h-8 px-3" : "h-9"}
            autoFocus={acted}
            onClick={() => {
              setActed(true);
              act(card.id, confirmBody(card));
            }}
          >
            {risk ? "Keep separate" : "Confirm"}
          </Button>
          <Button
            variant="secondary"
            icon={risk ? Pencil : X}
            className={risk ? "h-8 px-3" : "h-9"}
            onClick={() => {
              setAsking(true);
            }}
          >
            {risk ? "Change" : "Not right"}
          </Button>
        </div>
      )}
      {asking && risk && changeForm !== undefined && changeForm(reasons, close)}
      {asking && !(risk && changeForm !== undefined) && (
        <Modal
          title={risk ? "What should change?" : "What's not right?"}
          onClose={() => {
            setAsking(false);
          }}
          actions={
            <Button
              variant="secondary"
              onClick={() => {
                setAsking(false);
              }}
            >
              Cancel
            </Button>
          }
        >
          <p className="font-medium text-text">{name}</p>
          {reasons}
        </Modal>
      )}
    </>
  );
}
