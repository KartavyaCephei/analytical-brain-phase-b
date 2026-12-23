import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Lock, LogIn } from "lucide-react";
import { useEffect, useId, useRef, useState, type ComponentProps, type KeyboardEvent } from "react";
import { useLocation, useNavigate } from "react-router";
import { login, meKey, useCompleteSignIn, useSignOut } from "../../api/auth";
import type { Schemas } from "../../api/client";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { FormField } from "../../components/FormField";
import { PasswordInput } from "../../components/PasswordInput";
import { TextInput } from "../../components/TextInput";
import { useAuth } from "../../state/auth";
import { signInPath } from "./safeNextPath";
import { signInErrorText } from "./signInError";

const FOCUSABLE = "button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex='-1'])";

/**
 * Spec 17 "Session expiry": a sign-in prompt in a modal. Requests made meanwhile wait;
 * after signing in they are sent again, so the user stays exactly where they were.
 */
export function SessionExpiredModal() {
  const expired = useAuth((s) => s.expired);
  if (!expired) return null;
  return <ExpiredDialog />;
}

function ExpiredDialog() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const completeSignIn = useCompleteSignIn();
  const signOut = useSignOut();
  const titleId = useId();
  const textId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);

  // The email of whoever was signed in; unknown when a saved token expired before loading.
  const [previous] = useState(() => queryClient.getQueryData<Schemas["Me"]>(meKey) ?? null);
  const [email, setEmail] = useState(previous?.email ?? "");
  const [password, setPassword] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const signIn = useMutation({
    mutationFn: login,
    onSuccess: async (response) => {
      const sameUser = previous === null || previous.user_id === response.user.user_id;
      completeSignIn(response, { fresh: !sameUser });
      if (!sameUser) await navigate("/", { replace: true });
    },
  });

  useEffect(() => {
    dialogRef.current?.querySelector<HTMLInputElement>("input:not([type=hidden])")?.focus();
  }, []);

  // Keep Tab inside the dialog (the page behind it is inert).
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Tab" || dialogRef.current === null) return;
    const items = [...dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    const first = items[0];
    const last = items[items.length - 1];
    if (first === undefined || last === undefined) return;
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  const emailError = submitted && email.trim() === "" ? "Enter your email." : null;
  const passwordError = submitted && password === "" ? "Enter your password." : null;

  const onSubmit: ComponentProps<"form">["onSubmit"] = (event) => {
    event.preventDefault();
    setSubmitted(true);
    if (email.trim() === "" || password === "") return;
    signIn.mutate({ email: email.trim(), password });
  };

  const switchUser = async () => {
    await signOut();
    await navigate(signInPath(`${location.pathname}${location.search}`), { replace: true });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-text/40 px-4">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={textId}
        onKeyDown={onKeyDown}
        className="w-full max-w-[420px] rounded-card border border-border bg-surface p-6 shadow-sm"
      >
        <span className="inline-flex size-10 items-center justify-center rounded-card bg-brand-soft text-brand-text">
          <Lock aria-hidden="true" className="size-5" strokeWidth={1.75} />
        </span>
        <h2 id={titleId} className="mt-3 text-2xl font-bold tracking-tight text-text">
          Your session has expired
        </h2>
        <p id={textId} className="mt-1.5 text-sm text-muted">
          {previous === null ? (
            "Sign in again to carry on where you left off. Nothing you saved is lost."
          ) : (
            <>
              You were signed in as <span className="font-medium text-text-2">{previous.email}</span>. Sign in
              again to carry on where you left off.
            </>
          )}
        </p>
        <form noValidate onSubmit={onSubmit} className="mt-5 flex flex-col gap-4">
          {signIn.isError && <Alert tone="err" role="alert" title={signInErrorText(signIn.error)} />}
          <fieldset disabled={signIn.isPending} className="flex flex-col gap-4">
            <legend className="sr-only">Sign in again</legend>
            {previous === null && (
              <FormField label="Email" error={emailError}>
                {(control) => (
                  <TextInput
                    control={control}
                    type="email"
                    value={email}
                    autoComplete="username"
                    spellCheck={false}
                    onChange={(e) => {
                      setEmail(e.target.value);
                    }}
                  />
                )}
              </FormField>
            )}
            <FormField label="Password" error={passwordError}>
              {(control) => (
                <PasswordInput
                  control={control}
                  value={password}
                  autoComplete="current-password"
                  onChange={(e) => {
                    setPassword(e.target.value);
                  }}
                />
              )}
            </FormField>
          </fieldset>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Button
              variant="ghost"
              className="px-2"
              onClick={() => {
                void switchUser();
              }}
            >
              Sign in as someone else
            </Button>
            <Button type="submit" icon={LogIn} loading={signIn.isPending} loadingLabel="Signing in…">
              Sign in
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
