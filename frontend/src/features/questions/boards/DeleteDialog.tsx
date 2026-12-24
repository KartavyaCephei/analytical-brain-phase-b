/** The question before a dashboard is deleted. It stays open, with a sentence, when the delete fails. */
import { useRef, useState } from "react";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { Dialog } from "../shell/Dialog";

export function DeleteDialog({ remove, close }: { remove: () => unknown; close: () => void }) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const sending = useRef(false);
  const send = async () => {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    try {
      await remove();
      close();
    } catch (error) {
      setFailure(errorText(error));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };
  return (
    <Dialog title="Delete this dashboard?" close={close}>
      {failure && <Alert tone="err" role="alert" title={failure} />}
      <div className="split mt-4">
        <button type="button" className="primary" disabled={busy} onClick={() => void send()}>
          Delete
        </button>
        <button type="button" className="link" data-start onClick={close}>
          Cancel
        </button>
      </div>
    </Dialog>
  );
}
