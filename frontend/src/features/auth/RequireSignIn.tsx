import { useQueryClient } from "@tanstack/react-query";
import { RotateCw } from "lucide-react";
import { useEffect } from "react";
import { Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { meKey, useMe } from "../../api/auth";
import { ApiError } from "../../api/client";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { CenteredPage, LoadingOnboarding, NoAccount } from "../onboarding/StageRedirect";
import { useAuth } from "../../state/auth";
import { signInPath } from "./safeNextPath";

/** Onboarding routes: load who is signed in first; nobody signed in -> the sign-in page. */
export function RequireSignIn() {
  const me = useMe();
  const location = useLocation();

  if (me.isPending) return <LoadingOnboarding />;
  if (me.isError) {
    if (me.error instanceof ApiError && me.error.status === 401) {
      return <Navigate to={signInPath(`${location.pathname}${location.search}`)} replace />;
    }
    if (me.error instanceof ApiError && me.error.code === "tenant_not_found") return <NoAccount />;
    return (
      <CenteredPage>
        <Alert
          tone="err"
          role="alert"
          title="We couldn't load your account. Check your connection and try again."
          actions={
            <Button
              variant="secondary"
              icon={RotateCw}
              onClick={() => {
                void me.refetch();
              }}
            >
              Retry
            </Button>
          }
        />
      </CenteredPage>
    );
  }
  return <Outlet />;
}

/** A request said nobody is signed in (no token): go to the sign-in page, then come back. */
export function SignInRedirect() {
  const required = useAuth((s) => s.signInRequired);
  const clear = useAuth((s) => s.clearSignInRequired);
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!required) return;
    clear();
    if (location.pathname === "/sign-in" || location.pathname.startsWith("/invite")) return;
    void Promise.resolve(navigate(signInPath(`${location.pathname}${location.search}`), { replace: true })).then(
      () => {
        queryClient.removeQueries({ queryKey: meKey });
      },
    );
  }, [required, clear, location, navigate, queryClient]);

  return null;
}
