import { useState } from "react";
import { KeyRound } from "lucide-react";
import { useAuth } from "../../../state/auth";
import { Dialog } from "./Dialog";

/** Until Phase A gives sign-in (BLD-7, Q-7). The page stays behind it; waiting requests go on with the new token. */
export function TokenScreen() {
  const { needed, refused, setToken } = useAuth();
  const [text, type] = useState("");
  if (!needed) return null;
  return (
    <Dialog title="Paste your access token">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          setToken(text.trim());
          type("");
        }}
      >
        <p className="sub">
          {refused ? "Your access token is not accepted or has ended. Paste a new one." : "You need an access token to use Cephei."}
        </p>
        <input
          type="password"
          className="field"
          aria-label="Access token"
          autoComplete="off"
          spellCheck={false}
          value={text}
          onChange={(e) => {
            type(e.target.value);
          }}
        />
        <button className="primary" disabled={!text.trim()}>
          <KeyRound size={15} aria-hidden="true" />
          Continue
        </button>
      </form>
    </Dialog>
  );
}
