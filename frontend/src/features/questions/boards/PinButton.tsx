import { useRef, useState } from "react";
import { Pin } from "lucide-react";
import { api, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { features } from "../shell/features";

export type PinSource = { turnId: string; cardId: string; list: "kpi_cards" | "charts" | "tables"; index: number; chartKind?: string };
type Props = PinSource & {
  /** The title of the visual, for the name of the button. */
  label: string;
  /** Step 16 opens its "choose a dashboard" dialog here. */
  onSaved?: (view: Schemas["ViewCreated"]) => void;
};

/** Keeps one visual of an answer as a view on the server (SAV-1, DSH-4). */
export function PinButton({ turnId, cardId, list, index, chartKind, label, onSaved }: Props) {
  const [state, set] = useState<{ busy?: boolean; title?: string; problem?: string }>({});
  const sent = useRef(false);
  if (!features.views) return null;
  const pin = async () => {
    if (sent.current) return;
    sent.current = true;
    set({ busy: true });
    try {
      const view = await api.createView({ turn_id: turnId, card_id: cardId, list, index, ...(chartKind ? { chart_kind: chartKind } : {}) });
      set({ title: view.title });
      onSaved?.(view);
    } catch (error) {
      sent.current = false;
      set({ problem: errorText(error) });
    }
  };
  return (
    <span className="row noprint justify-end">
      {state.problem && (
        <span role="alert" className="sub">
          {state.problem}
        </span>
      )}
      <span role="status" className="sub wrap-anywhere">
        {state.title !== undefined && "Saved: " + state.title}
      </span>
      {state.title === undefined && (
        <button type="button" className="icon" title="Pin" aria-label={"Pin " + label} disabled={state.busy} onClick={() => void pin()}>
          <Pin size={15} aria-hidden="true" />
        </button>
      )}
    </span>
  );
}
