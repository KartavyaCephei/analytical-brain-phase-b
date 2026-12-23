import { Select } from "../../../components/Select";
import { Eye } from "lucide-react";
import { useId, useState } from "react";
import { Button } from "../../../components/Button";
import { Modal } from "../../../components/Modal";
import { PII_OPTIONS, piiAction, type Card, type PiiAction } from "./cards";
import { useReview } from "./reviewContext";

type PiiChoiceProps = {
  card: Card;
  /** Called once the choice is saved (guided review moves on). */
  onChosen?: () => void;
  /** Hide the visible label (the table header names the column). */
  compact?: boolean;
};

/**
 * Hide · Mask · Count only · Show for a personal-data column (spec Screen 4). Show needs
 * the "Anyone with access will see this data" confirmation and the data-owner role.
 */
export function PiiChoice({ card, onChosen, compact = false }: PiiChoiceProps) {
  const { act, canAct, canShowPersonal, readOnly } = useReview();
  const id = useId();
  const meaningId = useId();
  const [confirmShow, setConfirmShow] = useState(false);
  const value = piiAction(card);
  const meaning = PII_OPTIONS.find((o) => o.value === value)?.meaning ?? "";
  const disabled = readOnly || !canAct(card);

  const choose = (next: PiiAction) => {
    act(card.id, { action: "edit", pii_action: next });
    onChosen?.();
  };

  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className={compact ? "sr-only" : "text-sm font-medium text-text-2"}>
        {`What we'll do with ${card.title}`}
      </label>
      <Select
        id={id}
        value={value}
        disabled={disabled}
        aria-describedby={meaningId}
        className="w-44"
        options={PII_OPTIONS.map((o) => ({ value: o.value, label: o.label, disabled: o.value === "allow" && !canShowPersonal }))}
        onChange={(e) => {
          const next = PII_OPTIONS.find((o) => o.value === e.target.value)?.value;
          if (next === undefined || next === value) return;
          if (next === "allow") setConfirmShow(true);
          else choose(next);
        }}
      />
      <p id={meaningId} className="text-xs text-muted">
        {meaning}
      </p>
      {confirmShow && (
        <Modal
          role="alertdialog"
          title="Show this data in full?"
          onClose={() => { setConfirmShow(false); }}
          actions={
            <>
              <Button variant="secondary" data-autofocus onClick={() => { setConfirmShow(false); }}>
                Cancel
              </Button>
              <Button
                icon={Eye}
                onClick={() => {
                  setConfirmShow(false);
                  choose("allow");
                }}
              >
                Show in full
              </Button>
            </>
          }
        >
          <p>Anyone with access will see this data. Are you sure?</p>
          <p className="text-muted">{card.title}</p>
        </Modal>
      )}
    </div>
  );
}
