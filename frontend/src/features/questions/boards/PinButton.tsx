import { useRef, useState } from "react";
import { LayoutDashboard, Pin } from "lucide-react";
import { api, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { SaveDialog } from "./SaveDialog";
import { features } from "../shell/features";

export type PinSource = { turnId: string; cardId: string; list: "kpi_cards" | "charts" | "tables"; index: number; chartKind?: string };
/** `label`: the title of the visual, for the name of the button. */
type Props = PinSource & { label: string };

/** Keeps one visual of an answer as a view on the server (SAV-1), then asks for the dashboard (DSH-4). */
export function PinButton({ turnId, cardId, list, index, chartKind, label }: Props) {
  const [state, set] = useState<{ busy?: boolean; view?: Schemas["ViewCreated"]; problem?: string }>({});
  const [choosing, choose] = useState(false);
  const sent = useRef(false);
  if (!features.views) return null;
  const pin = async () => {
    if (sent.current) return;
    sent.current = true;
    set({ busy: true });
    try {
      const view = await api.createView({ turn_id: turnId, card_id: cardId, list, index, ...(chartKind ? { chart_kind: chartKind } : {}) });
      set({ view });
      choose(features.boards);
    } catch (error) {
      sent.current = false;
      set({ problem: errorText(error) });
    }
  };
  const { view } = state;
  return (
    <div className="row noprint justify-end">
      {state.problem && (
        <span role="alert" className="sub">
          {state.problem}
        </span>
      )}
      <span role="status" className="sub wrap-anywhere">
        {view && "Saved: " + view.title}
      </span>
      {!view && (
        <button type="button" className="icon" title="Pin" aria-label={"Pin " + label} disabled={state.busy} onClick={() => void pin()}>
          <Pin size={15} aria-hidden="true" />
        </button>
      )}
      {view && features.boards && (
        <button type="button" className="icon" title="Add to dashboard" aria-label={"Add to dashboard: " + label} onClick={() => { choose(true); }}>
          <LayoutDashboard size={15} aria-hidden="true" />
        </button>
      )}
      {view && choosing && <SaveDialog viewId={view.view_id} title={view.title} close={() => { choose(false); }} />}
    </div>
  );
}
