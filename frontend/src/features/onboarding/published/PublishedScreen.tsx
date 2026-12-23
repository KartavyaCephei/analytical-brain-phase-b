import { Observatory } from "../../../components/DataMotion";
import { ArrowRight, CheckCircle2, MessageCircleQuestionMark, RotateCw, ChartNoAxesCombined } from "lucide-react";
import { Link, Navigate, useNavigate } from "react-router";
import { ApiError } from "../../../api/client";
import { useDay1Insights, useModelSummary } from "../../../api/insights";
import { useStatus } from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { EmptyState } from "../../../components/EmptyState";
import { Skeleton } from "../../../components/Skeleton";
import { Page } from "../../../shell/Page";
import { routeForStage } from "../../../shell/steps";
import { useSession } from "../../../state/session";
import { plural } from "../review-model/format";
import { InsightCard } from "./InsightCard";

const FORBIDDEN_TEXT = "Your role can't see this. Ask your admin.";
const PREVIEW_HINT = "Explore questions with sample data.";

function Loading() {
  return (
    <div className="grid gap-4 md:grid-cols-3">
      <span className="sr-only" role="status" aria-label="Loading your insights" />
      {[0, 1, 2].map((i) => (
        <Skeleton key={i} className="h-48" />
      ))}
    </div>
  );
}

function Insights() {
  const insights = useDay1Insights();
  if (insights.isPending) return <Loading />;
  if (insights.isError) {
    const forbidden = insights.error instanceof ApiError && insights.error.status === 403;
    return forbidden ? (
      <Alert tone="warn" role="alert" title={FORBIDDEN_TEXT} />
    ) : (
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load your insights. Check your connection and try again."
        actions={
          <Button variant="secondary" icon={RotateCw} onClick={() => void insights.refetch()}>
            Retry
          </Button>
        }
      />
    );
  }
  const { cards } = insights.data;
  if (cards.length === 0) {
    return (
      <EmptyState
        icon={ChartNoAxesCombined}
        message="We're still preparing your first insights. This page updates by itself."
      />
    );
  }
  const hasNumbers = cards.some((c) => c.latest.value !== null);
  if (!hasNumbers) {
    return <EmptyState icon={ChartNoAxesCombined} message="There are no numbers to show yet. Ask a question to see your data." />;
  }
  return (
    <div className="stagger grid gap-4 md:grid-cols-3">
      {cards.map((card, i) => (
        <InsightCard key={card.metric_id} card={card} index={i} />
      ))}
    </div>
  );
}

function Questions() {
  const navigate = useNavigate();
  const insights = useDay1Insights();
  const questions = insights.data?.questions ?? [];
  if (questions.length === 0) return null;
  return (
    <section className="relative flex flex-col gap-5 overflow-hidden rounded-card bg-blush p-7">
      <h2 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-text">
        <ChartNoAxesCombined aria-hidden="true" className="size-5 text-terracotta" strokeWidth={1.75} />
        Try asking
      </h2>
      <div role="group" aria-label="Try asking" className="relative flex flex-wrap gap-2">
        {questions.map((q) => (
          <Button key={q.text} className="h-auto min-h-10 py-2 whitespace-normal!" variant="secondary" icon={MessageCircleQuestionMark} onClick={()=>{void navigate("/questions",{state:{question:q.text}});}}>
            {q.text}
          </Button>
        ))}
      </div>
    </section>
  );
}

function ModelSummary({ version }: { version: string | undefined }) {
  const summary = useModelSummary();
  return (
    <div className="relative flex flex-col gap-2 ">
      <p className="text-xl leading-snug font-semibold tracking-tight text-text">
        {summary.data === undefined
          ? "Your data model is live."
          : `Your data model is live: ${plural(summary.data.tables, "table")} · ${plural(summary.data.metrics, "metric")} · ${plural(summary.data.rules, "business rule")}.`}
      </p>
      <p className="text-sm text-muted">All numbers checked against your reports.</p>
      <p className="mt-3 text-sm text-muted">
        <Link
          className="inline-flex h-10 items-center rounded-full bg-brand px-5 font-medium text-surface transition-colors hover:bg-brand-hover"
          to="/model"
        >
          View your data model (read-only)
        </Link>
        {version !== undefined && <span> · Version {version}</span>}
      </p>
    </div>
  );
}

/** Screen 7 · You're ready: celebrate, show value now, hand over to asking questions. */
export function PublishedScreen() {
  const navigate = useNavigate();
  const status = useStatus();
  const companyName = useSession((s) => s.companyName);
  const insights = useDay1Insights();

  if (status.isSuccess && status.data.stage !== "published") {
    return <Navigate to={routeForStage(status.data.stage)} replace />;
  }

  return (
    <Page scene="ready"
      signal={insights.data?.cards.length ?? 0}
      width="wide"
      title={companyName === null ? "You're ready" : `You're ready, ${companyName}`}
      subtitle="Your business is set up. Here is what we already see."
      footer={
        <>
          <p className="text-sm text-muted">{PREVIEW_HINT}</p>
          <Button iconAfter={ArrowRight} onClick={()=>{void navigate("/questions");}}>
            Start asking questions
          </Button>
        </>
      }
    >
      <section className="flex flex-col gap-4">
        <h2 className="text-2xl font-bold tracking-tight text-text">Here&apos;s what we already see</h2>
        <Insights />
      </section>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <section className="relative overflow-hidden rounded-card border border-border bg-surface p-7 lg:pl-[40%]">
          <div className="absolute top-1/2 left-3 hidden w-[35%] -translate-y-1/2 lg:block">
            <Observatory scene="ready" value="Live" label="Model" state="aligned" />
          </div>
          <p className="relative mb-4 flex items-center gap-2 text-sm text-muted">
            <CheckCircle2 aria-hidden="true" className="size-5 text-olive" strokeWidth={1.75} />
            Published
          </p>
          <ModelSummary version={insights.data?.version} />
        </section>
        <Questions />
      </div>
    </Page>
  );
}
