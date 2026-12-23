import { useMutation } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { useLayoutEffect, useState, type ComponentProps } from "react";
import { Navigate, useNavigate, useParams } from "react-router";
import { acceptInvite, useCompleteSignIn } from "../../api/auth";
import { ApiError } from "../../api/client";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { FormField } from "../../components/FormField";
import { PasswordInput } from "../../components/PasswordInput";
import { useAuth } from "../../state/auth";
import { AuthLayout } from "./AuthLayout";
import { SIGN_IN_UNAVAILABLE } from "./signInError";

const MIN_LENGTH = 10;
const MAX_LENGTH = 256;
const LINK_INVALID = "This invite link has expired or was already used. Ask your admin to send a new one.";

/**
 * /invite/<token> (the link in the invite email): keep the token in memory only and move
 * to /invite, so it leaves the address bar and the browser history straight away.
 */
export function InviteLink() {
  const { token } = useParams();
  const setInviteToken = useAuth((s) => s.setInviteToken);
  // A layout effect runs before <Navigate>'s effect, so the token is kept before the move.
  useLayoutEffect(() => {
    setInviteToken(token ?? null);
  }, [token, setInviteToken]);
  return <Navigate to="/invite" replace />;
}

function passwordError(password: string): string | null {
  if (password.length < MIN_LENGTH) return `Use at least ${String(MIN_LENGTH)} characters.`;
  if (password.length > MAX_LENGTH) return `Use ${String(MAX_LENGTH)} characters or fewer.`;
  return null;
}

type Failure = "invalid-link" | "unavailable" | "network" | "other";

function failureOf(error: unknown): Failure {
  if (error instanceof ApiError) {
    if (error.isNetwork) return "network";
    if (error.status === 503) return "unavailable";
    if (error.status >= 400 && error.status < 500 && error.status !== 422) return "invalid-link";
  }
  return "other";
}

const FAILURE_TEXT: Record<Exclude<Failure, "invalid-link">, string> = {
  unavailable: SIGN_IN_UNAVAILABLE,
  network: "We couldn't reach the server. Check your connection and try again.",
  other: "Something went wrong. Please try again in a minute.",
};

/** /invite: an invited colleague chooses a password and is signed in. */
export function AcceptInvitePage() {
  const navigate = useNavigate();
  const token = useAuth((s) => s.inviteToken);
  const setInviteToken = useAuth((s) => s.setInviteToken);
  const completeSignIn = useCompleteSignIn();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const accept = useMutation({
    mutationFn: acceptInvite,
    onSuccess: async (response) => {
      setInviteToken(null);
      completeSignIn(response, { fresh: true });
      await navigate("/", { replace: true });
    },
  });

  const subtitle = "You've been invited to help set up your company's analytics. Choose a password to sign in.";

  if (token === null) {
    return (
      <AuthLayout title="Set your password" subtitle={subtitle}>
        <Alert tone="warn" role="alert" title="Open the invite link from your email again.">
          <p>For your safety, the link only works from the email.</p>
        </Alert>
      </AuthLayout>
    );
  }

  const failure = accept.isError ? failureOf(accept.error) : null;
  if (failure === "invalid-link") {
    return (
      <AuthLayout title="Set your password" subtitle={subtitle}>
        <Alert tone="err" role="alert" title={LINK_INVALID} />
      </AuthLayout>
    );
  }

  const newError = submitted ? passwordError(password) : null;
  const confirmError = submitted && newError === null && confirm !== password ? "The passwords don't match." : null;

  const onSubmit: ComponentProps<"form">["onSubmit"] = (event) => {
    event.preventDefault();
    setSubmitted(true);
    if (passwordError(password) !== null || confirm !== password) return;
    accept.mutate({ token, password });
  };

  return (
    <AuthLayout title="Set your password" subtitle={subtitle}>
      <form noValidate onSubmit={onSubmit} className="flex flex-col gap-5">
        {failure !== null && <Alert tone="err" role="alert" title={FAILURE_TEXT[failure]} />}
        <fieldset disabled={accept.isPending} className="flex flex-col gap-5">
          <legend className="sr-only">Your new password</legend>
          <FormField label="New password" help="At least 10 characters." error={newError}>
            {(control) => (
              <PasswordInput
                control={control}
                value={password}
                maxLength={MAX_LENGTH}
                onChange={(e) => {
                  setPassword(e.target.value);
                }}
              />
            )}
          </FormField>
          <FormField label="Confirm password" error={confirmError}>
            {(control) => (
              <PasswordInput
                control={control}
                value={confirm}
                maxLength={MAX_LENGTH}
                onChange={(e) => {
                  setConfirm(e.target.value);
                }}
              />
            )}
          </FormField>
        </fieldset>
        <Button
          type="submit"
          iconAfter={ArrowRight}
          loading={accept.isPending}
          loadingLabel="Setting your password…"
          className="w-full"
        >
          Set password and continue
        </Button>
      </form>
    </AuthLayout>
  );
}
