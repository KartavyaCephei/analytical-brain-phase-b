import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Calculator, Check, Flag, Plus, RotateCw } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { useMe } from "../../../api/auth";
import { ApiError } from "../../../api/client";
import { useModelMetrics } from "../../../api/model";
import { statusKey, useStatus } from "../../../api/onboarding";
import { publishModel } from "../../../api/validation";
import {
  addComputedNumber,
  answerComputedNumber,
  calculateNumbers,
  computedChecksKey,
  useComputedChecks,
  type ComputedCheck,
  type ComputedCheckPage,
} from "../../../api/validationChecks";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { Card } from "../../../components/Card";
import { FormField } from "../../../components/FormField";
import { Select } from "../../../components/Select";
import { Skeleton } from "../../../components/Skeleton";
import { TextInput } from "../../../components/TextInput";
import { Toast } from "../../../components/Toast";
import { useToast } from "../../../components/useToast";
import { Page } from "../../../shell/Page";
import { routeForStage } from "../../../shell/steps";
import { can } from "../../auth/permissions";
import { TrendSparkline } from "../published/TrendSparkline";
import { formatNumber, monthLabel, parseNumber, recentMonths } from "./format";

const BEFORE_VALIDATING = new Set([
  "company", "connection", "review_1", "understanding", "review_2", "modeling", "review_3",
]);
const SUBTITLE =
  "We calculated a few of your numbers for the latest complete month. Compare each with your own reports and tell us if it looks right.";
const features = tableFeatures({});
const helper = createColumnHelper<typeof features, ComputedCheck>();
const columns = helper.columns([helper.accessor("case_id", { id: "case_id" })]);
const TH = "border-b border-border bg-subtle px-3 py-2.5 text-left text-xs font-medium text-muted";
const TD = "border-b border-border px-3 py-3 align-middle";

type FlagDraft = { caseId: string; reason: string; theirs: string };

function DecisionText({ check }: { check: ComputedCheck }) {
  if (check.decision === "confirmed") {
    return (
      <span className="inline-flex items-center gap-1 text-sm font-medium text-ok">
        <Check aria-hidden="true" className="size-4" strokeWidth={2} />
        Confirmed
      </span>
    );
  }
  if (check.decision === "flagged") {
    return (
      <span className="inline-flex flex-col text-sm">
        <span className="inline-flex items-center gap-1 font-medium text-err">
          <Flag aria-hidden="true" className="size-4" strokeWidth={2} />
          Flagged
        </span>
        {check.reason !== null && <span className="text-muted">{check.reason}</span>}
        {check.user_value !== null && (
          <span className="text-muted">Your number: {formatNumber(check.user_value)}</span>
        )}
      </span>
    );
  }
  return <span className="text-sm text-muted">Waiting for you</span>;
}

export function ValidationScreen() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const status = useStatus();
  const me = useMe();
  const metrics = useModelMetrics();
  const checks = useComputedChecks();
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const [calculating, setCalculating] = useState(false);
  const [autoStarted, setAutoStarted] = useState(false);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [flag, setFlag] = useState<FlagDraft | null>(null);
  const [adding, setAdding] = useState(false);
  const [extraMetric, setExtraMetric] = useState("");
  const [extraMonth, setExtraMonth] = useState("");
  const [publishing, setPublishing] = useState(false);
  const months = useMemo(() => recentMonths(), []);

  const stage = status.data?.stage;
  const role = me.data?.role;
  const published = stage === "published";
  const canEdit = role !== undefined && !published && can(role, "check_numbers");
  const canPublishRole = role !== undefined && can(role, "publish") && !published;
  const items = useMemo(() => checks.data?.items ?? [], [checks.data]);
  const metricList = useMemo(() => metrics.data ?? [], [metrics.data]);
  const busy = calculating || adding || savingId !== null;

  const store = (page: ComputedCheckPage) => {
    queryClient.setQueryData(computedChecksKey, page);
  };

  const calculate = async () => {
    setError(null);
    setCalculating(true);
    try {
      store(await calculateNumbers());
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 409
          ? e.message
          : "We couldn't calculate your numbers. Try again.",
      );
    } finally {
      setCalculating(false);
    }
  };

  // "Calculate numbers" on load: the first visit fills the table without a click.
  if (
    !autoStarted && checks.data !== undefined && checks.data.items.length === 0 &&
    canEdit && stage !== undefined && !BEFORE_VALIDATING.has(stage)
  ) {
    setAutoStarted(true);
    void calculate();
  }

  const answer = async (check: ComputedCheck, body: Parameters<typeof answerComputedNumber>[1]) => {
    setSavingId(check.case_id);
    try {
      store(await answerComputedNumber(check.case_id, body));
      setFlag(null);
    } catch {
      toast.show("We couldn't save your answer. Try again.");
    } finally {
      setSavingId(null);
    }
  };

  const addNumber = async () => {
    if (extraMetric === "" || extraMonth === "") {
      setError("Choose a metric and a month to calculate.");
      return;
    }
    setError(null);
    setAdding(true);
    try {
      store(await addComputedNumber({ metric_id: extraMetric, period_start: `${extraMonth}-01` }));
      setExtraMetric("");
      setExtraMonth("");
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409 ? e.message : "We couldn't calculate that number. Try again.");
    } finally {
      setAdding(false);
    }
  };

  const publish = async () => {
    setPublishing(true);
    try {
      await publishModel();
      await queryClient.invalidateQueries({ queryKey: statusKey });
      void navigate(routeForStage("published"));
    } catch (e) {
      setPublishing(false);
      setError(e instanceof ApiError && e.status === 403 ? "Your role can't publish. Ask your admin." : "We couldn't publish. Try again.");
    }
  };

  const table = useTable({ features, columns, data: items, getRowId: (r) => r.case_id });

  if (status.isPending || checks.isPending) {
    return (
      <Page scene="check-numbers" reading={{ value: "—", label: "Checks" }} title="Check the numbers" subtitle={SUBTITLE}>
        <span className="sr-only" role="status">Loading…</span>
        <Skeleton className="h-48 w-full" />
      </Page>
    );
  }
  if (stage !== undefined && BEFORE_VALIDATING.has(stage)) {
    return (
      <Page scene="check-numbers" reading={{ value: "—", label: "Checks" }} title="Check the numbers" subtitle="Prove our numbers match the numbers you already trust.">
        <Alert
          tone="info"
          title="This step opens after you confirm your business logic."
          actions={
            <Button variant="secondary" onClick={() => { void navigate(routeForStage(stage)); }}>
              Go to the current step
            </Button>
          }
        />
      </Page>
    );
  }
  if (checks.isError || status.isError) {
    return (
      <Page scene="check-numbers" reading={{ value: "—", label: "Checks" }} title="Check the numbers" subtitle={SUBTITLE}>
        <Alert
          tone="err"
          role="alert"
          title="We couldn't load your checks. Check your connection and try again."
          actions={
            <Button variant="secondary" icon={RotateCw} onClick={() => { void checks.refetch(); void status.refetch(); }}>
              Retry
            </Button>
          }
        />
      </Page>
    );
  }

  const page = checks.data;
  const canPublishNow = canPublishRole && page.can_publish && !busy;
  return (
    <Page scene="check-numbers"
      reading={calculating ? { value: "Calculating", label: "Numbers", state: "busy" }
        : page.flagged > 0 ? { value: String(page.flagged), label: "Flagged", state: "apart" }
        : items.length > 0 ? { value: `${String(page.confirmed)}/${String(items.length)}`, label: "Confirmed", state: "aligned" }
        : { value: "3–5", label: "Numbers" }}
      title="Check the numbers"
      subtitle={SUBTITLE}
      width="wide"
      footer={
        <>
          <Button variant="secondary" icon={ArrowLeft} onClick={() => { void navigate("/onboarding/confirm-logic"); }}>
            Back
          </Button>
          <div className="flex items-center gap-3">
            <span className="text-sm text-muted">
              {!canPublishRole && !published
                ? "Only an admin can publish."
                : `Publish turns on when at least ${String(page.needed)} numbers are confirmed and none is flagged.`}
            </span>
            <Button disabled={!canPublishNow} loading={publishing} loadingLabel="Publishing…" onClick={() => { void publish(); }}>
              Publish
            </Button>
          </div>
        </>
      }
    >
      {!canEdit && (
        <Alert tone="info" title={published ? "Published. These numbers are read-only." : "Your role can't answer these checks. Ask your admin or a data owner."} />
      )}
      {error !== null && <Alert tone="err" role="alert" title={error} />}
      {calculating && <Alert tone="info" role="status" title="Calculating your numbers…" />}
      {page.flagged > 0 && (
        <Alert
          tone="warn"
          title="A flagged number blocks publishing. Fix the metric on the previous step and calculate again, or confirm it if it turns out right."
        />
      )}
      <Card className="overflow-x-auto p-0">
        <table className="w-full min-w-[760px] border-separate border-spacing-0 text-sm">
          <thead>
            <tr>
              <th scope="col" className={`${TH} w-[24%]`}>Metric</th>
              <th scope="col" className={`${TH} w-[14%]`}>Period</th>
              <th scope="col" className={`${TH} w-[26%]`}>Our number</th>
              <th scope="col" className={TH}>Your check</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && (
              <tr>
                <td className={`${TD} text-muted`} colSpan={4}>
                  {calculating ? "Calculating…" : "No numbers yet. Choose Calculate numbers."}
                </td>
              </tr>
            )}
            {table.getRowModel().rows.map((tr) => {
              const check = tr.original;
              const label = `${check.metric_name}, ${monthLabel(check.period_start.slice(0, 7))}`;
              const saving = savingId === check.case_id;
              const editing = flag?.caseId === check.case_id;
              return (
                <tr key={tr.id}>
                  <td className={`${TD} font-medium`}>{check.metric_name}</td>
                  <td className={TD}>{monthLabel(check.period_start.slice(0, 7))}</td>
                  <td className={`${TD} tabular-nums`}>
                    <div className="flex items-center gap-3">
                      <span>
                        {check.value === null ? "–" : formatNumber(check.value)}
                        {check.unit !== null && <span className="ml-1 text-xs text-muted">{check.unit}</span>}
                      </span>
                      {check.trend.length > 1 && (
                        <span className="h-8 w-24" aria-hidden="true"><TrendSparkline trend={check.trend} /></span>
                      )}
                    </div>
                  </td>
                  <td className={TD}>
                    <div className="flex flex-col gap-2">
                      <DecisionText check={check} />
                      {canEdit && !editing && (
                        <div className="flex gap-2">
                          <Button
                            variant={check.decision === "confirmed" ? "primary" : "secondary"}
                            icon={Check}
                            aria-label={`Looks right: ${label}`}
                            disabled={busy || check.decision === "confirmed"}
                            loading={saving}
                            loadingLabel="Saving…"
                            onClick={() => { void answer(check, { decision: "confirm" }); }}
                          >
                            Looks right
                          </Button>
                          <Button
                            variant="ghost"
                            icon={Flag}
                            aria-label={`Not right: ${label}`}
                            disabled={busy}
                            onClick={() => {
                              setFlag({
                                caseId: check.case_id,
                                reason: check.reason ?? "",
                                theirs: check.user_value === null ? "" : formatNumber(check.user_value),
                              });
                            }}
                          >
                            Not right
                          </Button>
                        </div>
                      )}
                      {editing && (
                        <div className="flex flex-col gap-2">
                          <FormField label="What looks wrong? (optional)">
                            {(control) => (
                              <TextInput control={control} value={flag.reason} maxLength={500}
                                onChange={(e) => { setFlag({ ...flag, reason: e.target.value }); }} />
                            )}
                          </FormField>
                          <FormField label="Your number (optional)">
                            {(control) => (
                              <TextInput control={control} inputMode="decimal" className="tabular-nums" value={flag.theirs}
                                onChange={(e) => { setFlag({ ...flag, theirs: e.target.value }); }} />
                            )}
                          </FormField>
                          <div className="flex gap-2">
                            <Button
                              loading={saving}
                              loadingLabel="Saving…"
                              onClick={() => {
                                void answer(check, {
                                  decision: "flag",
                                  reason: flag.reason.trim() === "" ? null : flag.reason.trim(),
                                  user_value: parseNumber(flag.theirs),
                                });
                              }}
                            >
                              Flag it
                            </Button>
                            <Button variant="ghost" onClick={() => { setFlag(null); }}>Cancel</Button>
                          </div>
                        </div>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Card>
      {canEdit && (
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-2">
            <FormField label="Add a metric">
              {(control) => (
                <Select control={control} value={extraMetric} disabled={busy} placeholder="Choose a metric"
                  options={metricList.map((m) => ({ value: m.id, label: m.display_name ?? m.name }))}
                  onChange={(e) => { setExtraMetric(e.target.value); }} />
              )}
            </FormField>
            <FormField label="Month">
              {(control) => (
                <Select control={control} value={extraMonth} disabled={busy} placeholder="Choose a month"
                  options={months} onChange={(e) => { setExtraMonth(e.target.value); }} />
              )}
            </FormField>
            <Button variant="secondary" icon={Plus} disabled={busy} loading={adding} loadingLabel="Calculating…"
              onClick={() => { void addNumber(); }}>
              Add number
            </Button>
          </div>
          <Button variant="secondary" icon={Calculator} disabled={busy} loading={calculating} loadingLabel="Calculating…"
            onClick={() => { void calculate(); }}>
            {items.length === 0 ? "Calculate numbers" : "Calculate again"}
          </Button>
        </div>
      )}
      <Toast toast={toast.toast} onHide={toast.hide} />
    </Page>
  );
}
