import { useMutation } from "@tanstack/react-query";
import { LogIn } from "lucide-react";
import { useState, type ComponentProps } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { login, useCompleteSignIn } from "../../api/auth";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { FormField } from "../../components/FormField";
import { PasswordInput } from "../../components/PasswordInput";
import { TextInput } from "../../components/TextInput";
import { AuthLayout } from "./AuthLayout";
import { safeNextPath } from "./safeNextPath";
import { signInErrorText } from "./signInError";

/** /sign-in (B1.7, an agreed extra to the spec): email and password, then back to `next`. */
export function SignInPage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const completeSignIn = useCompleteSignIn();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const signIn = useMutation({
    mutationFn: login,
    onSuccess: async (response) => {
      completeSignIn(response, { fresh: true });
      await navigate(safeNextPath(params.get("next")), { replace: true });
    },
  });

  const emailError = submitted && email.trim() === "" ? "Enter your email." : null;
  const passwordError = submitted && password === "" ? "Enter your password." : null;

  const onSubmit: ComponentProps<"form">["onSubmit"] = (event) => {
    event.preventDefault();
    setSubmitted(true);
    if (email.trim() === "" || password === "") return;
    signIn.mutate({ email: email.trim(), password });
  };

  return (
    <AuthLayout title="Sign in" subtitle="Sign in to carry on setting up your analytics.">
      <form noValidate onSubmit={onSubmit} className="flex flex-col gap-5">
        {signIn.isError && <Alert tone="err" role="alert" title={signInErrorText(signIn.error)} />}
        <fieldset disabled={signIn.isPending} className="flex flex-col gap-5">
          <legend className="sr-only">Your account</legend>
          <FormField label="Email" error={emailError}>
            {(control) => (
              <TextInput
                control={control}
                type="email"
                value={email}
                autoComplete="username"
                spellCheck={false}
                placeholder="you@company.com"
                onChange={(e) => {
                  setEmail(e.target.value);
                }}
              />
            )}
          </FormField>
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
        <Button type="submit" icon={LogIn} loading={signIn.isPending} loadingLabel="Signing in…" className="w-full">
          Sign in
        </Button>
        <p className="text-center text-sm text-muted">New here? Ask your admin to invite you.</p>
      </form>
    </AuthLayout>
  );
}
