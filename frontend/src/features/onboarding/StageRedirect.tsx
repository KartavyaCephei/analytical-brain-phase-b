import { RotateCw, UserRoundX } from "lucide-react";
import { Navigate } from "react-router";
import { ApiError } from "../../api/client";
import { useStatus } from "../../api/onboarding";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Skeleton } from "../../components/Skeleton";
import { routeForStage } from "../../shell/steps";

export function CenteredPage({ children }: { children: React.ReactNode }) {
  return <div className="mx-auto flex min-h-screen max-w-[640px] flex-col justify-center gap-4 px-4">{children}</div>;
}

/** The skeleton shown while the user and their onboarding load. */
export function LoadingOnboarding() {
  return (
    <CenteredPage>
      <span className="sr-only" role="status">
        Loading your onboarding…
      </span>
      <Skeleton className="h-8 w-64" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-40 w-full" />
    </CenteredPage>
  );
}

export function NoAccount() {
  return (
    <CenteredPage>
      <Card className="flex flex-col gap-3">
        <span className="inline-flex size-10 items-center justify-center rounded-card bg-warn-bg text-warn">
          <UserRoundX aria-hidden="true" className="size-5" strokeWidth={1.75} />
        </span>
        <h1 className="text-2xl font-semibold tracking-tight">Your account isn&apos;t set up yet</h1>
        <p className="text-muted">
          Ask your administrator to create your company&apos;s account, then reload this page.
        </p>
        <div>
          <Button
            variant="secondary"
            icon={RotateCw}
            onClick={() => {
              window.location.reload();
            }}
          >
            Reload
          </Button>
        </div>
      </Card>
    </CenteredPage>
  );
}

/** "/": open the screen for the client's current stage, so leaving and coming back loses nothing. */
export function StageRedirect() {
  const status = useStatus();

  if (status.isPending) return <LoadingOnboarding />;
  if (status.isError) {
    if (status.error instanceof ApiError && status.error.code === "tenant_not_found") return <NoAccount />;
    return (
      <CenteredPage>
        <Alert
          tone="err"
          role="alert"
          title="We couldn't load your onboarding. Check your connection and try again."
          actions={
            <Button
              variant="secondary"
              icon={RotateCw}
              onClick={() => {
                void status.refetch();
              }}
            >
              Retry
            </Button>
          }
        />
      </CenteredPage>
    );
  }
  return <Navigate to={routeForStage(status.data.stage)} replace />;
}
