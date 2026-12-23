import {lazy,Suspense} from 'react';
import { ArrowLeft } from "lucide-react";
import { Link, Route, Routes } from "react-router";
import { AcceptInvitePage, InviteLink } from "./features/auth/AcceptInvitePage";
import { RequireSignIn, SignInRedirect } from "./features/auth/RequireSignIn";
import { SessionExpiredModal } from "./features/auth/SessionExpiredModal";
import { SignInPage } from "./features/auth/SignInPage";
import { CompanyScreen } from "./features/onboarding/company/CompanyScreen";
import { ConnectionScreen } from "./features/onboarding/connection/ConnectionScreen";
import { DataModelPage } from "./features/onboarding/published/DataModelPage";
import { PublishedScreen } from "./features/onboarding/published/PublishedScreen";
import { ValidationScreen } from "./features/onboarding/validation/ValidationScreen";
import { ReviewModelScreen } from "./features/onboarding/review-model/ReviewModelScreen";
import { ReviewUnderstandingScreen } from "./features/onboarding/review-understanding/ReviewUnderstandingScreen";
import { StageRedirect } from "./features/onboarding/StageRedirect";
import { TableSelectionScreen } from "./features/onboarding/table-selection/TableSelectionScreen";
import { WorkingPlaceholder } from "./features/onboarding/working/WorkingPlaceholder";
import { AppShell } from "./shell/AppShell";
import { useAuth } from "./state/auth";

const Questions=lazy(()=>import("./features/questions/Questions"));
function NotFoundPage() {
  return (
    <main className="mx-auto max-w-[640px] px-4 py-12">
      <section className="rounded-card border border-border bg-surface p-6">
        <h1 className="text-2xl font-semibold tracking-tight">Page not found</h1>
        <p className="mt-2 text-muted">This address doesn&apos;t exist.</p>
        <Link
          to="/"
          className="mt-4 inline-flex items-center gap-2 rounded-card bg-brand px-4 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-brand-hover"
        >
          <ArrowLeft aria-hidden="true" className="size-4" strokeWidth={1.75} />
          Go to onboarding
        </Link>
      </section>
    </main>
  );
}

type AppProps = {
  /** Screen 2 waits this long after "Read-only access confirmed" (tests pass 0). */
  continueDelayMs?: number;
};

export function App({ continueDelayMs }: AppProps) {
  const expired = useAuth((s) => s.expired);
  return (
    <>
      {/* While the "sign in again" modal is open, the page behind it can't be used. */}
      <div inert={expired}>
        <Routes>
          <Route path="/sign-in" element={<SignInPage />} />
          <Route path="/invite" element={<AcceptInvitePage />} />
          <Route path="/invite/:token" element={<InviteLink />} />
          <Route element={<RequireSignIn />}>
            <Route path="/" element={<StageRedirect />} />
            <Route path="/questions" element={<Suspense fallback={<p>Opening questions…</p>}><Questions/></Suspense>} />
            <Route path="/model" element={<DataModelPage />} />
            <Route path="/onboarding" element={<AppShell />}>
              <Route path="company" element={<CompanyScreen />} />
              <Route
                path="connect"
                element={
                  continueDelayMs === undefined ? (
                    <ConnectionScreen />
                  ) : (
                    <ConnectionScreen continueDelayMs={continueDelayMs} />
                  )
                }
              />
              <Route path="choose-data" element={<TableSelectionScreen />} />
              <Route path="working" element={<WorkingPlaceholder />} />
              <Route path="check-understanding" element={<ReviewUnderstandingScreen />} />
              <Route path="confirm-logic" element={<ReviewModelScreen />} />
              <Route path="check-numbers" element={<ValidationScreen />} />
              <Route path="ready" element={<PublishedScreen />} />
            </Route>
          </Route>
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </div>
      <SessionExpiredModal />
      <SignInRedirect />
    </>
  );
}
