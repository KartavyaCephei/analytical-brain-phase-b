import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  EyeOff,
  Lock,
  ShieldCheck,
  UserPlus,
} from "lucide-react";
import { useEffect, useRef, useState, type ComponentProps } from "react";
import { useNavigate } from "react-router";
import { useCan } from "../../../api/auth";
import { ApiError, type Schemas } from "../../../api/client";
import {
  activateConnection,
  createConnection,
  statusKey,
  testConnection,
  useEgressIps,
  useStatus,
} from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { Card } from "../../../components/Card";
import { Checklist } from "../../../components/Checklist";
import { CodeBlock } from "../../../components/CodeBlock";
import { CopyButton } from "../../../components/CopyButton";
import { FormField } from "../../../components/FormField";
import { PasswordInput } from "../../../components/PasswordInput";
import { Select, type SelectOption } from "../../../components/Select";
import { Skeleton } from "../../../components/Skeleton";
import { Spinner } from "../../../components/Spinner";
import { TextInput } from "../../../components/TextInput";
import { Tooltip } from "../../../components/Tooltip";
import { Page } from "../../../shell/Page";
import { FORBIDDEN_MESSAGE } from "../../auth/permissions";
import { FabricReadOnlySteps } from "./FabricGuide";
import {
  checklistOf,
  outcomeOf,
  outcomeOfError,
  type Outcome,
} from "./outcome";
import { postgresReadOnlyScript } from "./readOnlyScript";
import { EMPTY_FIELDS, validateConnection, type Fields } from "./validation";

const FORM_ID = "connection-form";
const COMING_SOON = "Coming soon: invite a colleague to do this step.";
const READ_ONLY = "Only an admin or data owner can connect the database.";
/** Stages after this screen: the database is already connected. */
const BEFORE_CONNECTED = new Set<Schemas["OnboardingStage"]>([
  "company",
  "connection",
]);

/** PostgreSQL and Microsoft Fabric are supported; SQL Server is not yet. */
const DATABASE_TYPES: readonly SelectOption[] = [
  { value: "postgres", label: "PostgreSQL" },
  { value: "fabric", label: "Microsoft Fabric" },
  { value: "sqlserver", label: "SQL Server (coming soon)", disabled: true },
];

type Result =
  | { phase: "idle" }
  | { phase: "testing" }
  | {
      phase: "done";
      outcome: Outcome;
      report: Schemas["ReadOnlyReport"] | null;
    };

function IpAddresses({ ips }: { ips: readonly string[] }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <span className="font-mono text-xs text-text-2">{ips.join(", ")}</span>
      <CopyButton text={ips.join("\n")} label="Copy IP addresses" />
    </span>
  );
}

function ProblemAlert({
  outcome,
  report,
  ips,
  database,
  engine,
}: {
  outcome: Outcome;
  report: Schemas["ReadOnlyReport"] | null;
  ips: readonly string[];
  database: string;
  engine: string;
}) {
  const fabric = engine === "fabric";
  switch (outcome) {
    case "write-access":
      return (
        <Alert tone="err" role="alert" title="This account can change data">
          <p>For your safety, we only connect with read-only accounts.</p>
          {report !== null && report.privileges_found.length > 0 && (
            <p>This account can: {report.privileges_found.join(", ")}.</p>
          )}
          <p className="font-medium text-text">How to fix it:</p>
          {fabric ? (
            <>
              <p>
                This service principal has a workspace role, so it can write.
                Fix it in Fabric, then test again.
              </p>
              <FabricReadOnlySteps />
            </>
          ) : (
            <>
              <ol className="ml-5 list-decimal">
                <li>Create a read-only user (copy the script below).</li>
                <li>Enter its details here and test again.</li>
              </ol>
              <CodeBlock
                title="PostgreSQL script"
                code={postgresReadOnlyScript(database)}
                copyLabel="Copy script"
              />
            </>
          )}
          <div>
            <Tooltip content={COMING_SOON}>
              {(id) => (
                <Button
                  variant="secondary"
                  icon={UserPlus}
                  disabled
                  aria-describedby={id}
                >
                  Send these steps to my IT team
                </Button>
              )}
            </Tooltip>
          </div>
        </Alert>
      );
    case "unreachable":
      return (
        <Alert
          tone="err"
          role="alert"
          title="We couldn't reach the server. Check the host and port, and that our IP address is allowed."
        >
          {ips.length > 0 && (
            <p className="flex flex-wrap items-center gap-2">
              Allow these IP addresses in your firewall:{" "}
              <IpAddresses ips={ips} />
            </p>
          )}
        </Alert>
      );
    case "wrong-login":
      return (
        <Alert
          tone="err"
          role="alert"
          title={
            fabric
              ? "The tenant ID, client ID or client secret is wrong."
              : "The username or password is wrong."
          }
        >
          <p>Check the details with your IT team and test again.</p>
        </Alert>
      );
    case "login-timeout":
      return (
        <Alert
          tone="err"
          role="alert"
          title="Sign-in timed out. Check the service principal and that the tenant setting for service principals is on."
        >
          <p>The setup guide below explains both.</p>
        </Alert>
      );
    case "no-tables":
      return (
        <Alert
          tone="err"
          role="alert"
          title="This account can't see any tables. Ask your IT team to grant read access."
        >
          <p>The setup guide below has the script they can run.</p>
        </Alert>
      );
    case "unavailable":
      return (
        <Alert
          tone="warn"
          role="alert"
          title="The check could not run just now. Please try again in a minute."
        />
      );
    case "forbidden":
      return <Alert tone="err" role="alert" title={FORBIDDEN_MESSAGE} />;
    case "failed":
      return (
        <Alert
          tone="err"
          role="alert"
          title="We couldn't test this connection. Check your connection and try again."
        />
      );
    case "connected":
      return null;
  }
}

/** Why connecting is safe: the guarantees behind this screen, beside the form. */
const PROMISES = [
  { Icon: ShieldCheck, title: "Read-only, checked", text: "We test that the account can't change anything before we connect." },
  { Icon: Lock, title: "Encrypted at rest", text: "Login details are stored encrypted and never displayed." },
  { Icon: EyeOff, title: "Personal data hidden", text: "Names, phone numbers and IDs are masked before anyone sees them." },
] as const;

function SafetyCard() {
  return (
    <section aria-labelledby="safety-title" className="border-t border-border pt-4">
      <h2 id="safety-title" className="relative text-lg font-semibold tracking-tight text-text">
        How we keep your data safe
      </h2>
      <ul className="relative mt-4 flex flex-col gap-3">
        {PROMISES.map(({ Icon, title, text }) => (
          <li key={title} className="flex gap-3">
            <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-full bg-brand-soft text-brand">
              <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
            </span>
            <span className="flex flex-col gap-0.5 text-sm">
              <span className="font-medium text-text">{title}</span>
              <span className="text-muted">{text}</span>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

type ConnectionScreenProps = {
  /** How long the "Read-only access confirmed" result stays before moving on (spec: 2 s). */
  continueDelayMs?: number;
};

export function ConnectionScreen({
  continueDelayMs = 2000,
}: ConnectionScreenProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const egress = useEgressIps();
  const ips = egress.data?.ips ?? [];
  const canEdit = useCan("manage_connection");
  const stage = useStatus().data?.stage;
  const connectedBefore = stage !== undefined && !BEFORE_CONNECTED.has(stage);

  const [engine, setEngine] = useState("postgres");
  const [fields, setFields] = useState<Fields>(EMPTY_FIELDS);
  const [submitted, setSubmitted] = useState(false);
  const [result, setResult] = useState<Result>({ phase: "idle" });
  const resultRef = useRef<HTMLDivElement>(null);

  const fabric = engine === "fabric";
  const errors = submitted ? validateConnection(fields, engine) : {};
  const testing = result.phase === "testing";
  const connected = result.phase === "done" && result.outcome === "connected";

  useEffect(() => {
    if (!connected) return;
    const timer = window.setTimeout(() => {
      void navigate("/onboarding/choose-data");
    }, continueDelayMs);
    return () => {
      window.clearTimeout(timer);
    };
  }, [connected, continueDelayMs, navigate]);

  useEffect(() => {
    if (result.phase === "done")
      resultRef.current?.scrollIntoView({
        behavior: typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
        block: "nearest",
      });
  }, [result]);

  const set = (key: keyof Fields) => (value: string) => {
    setFields((old) => ({ ...old, [key]: value }));
  };

  const run = async () => {
    setResult({ phase: "testing" });
    let report: Schemas["ReadOnlyReport"] | null = null;
    try {
      const base = {
        name: `${fields.database.trim()} on ${fields.host.trim()}`,
        engine,
        host: fields.host.trim(),
        database_name: fields.database.trim(),
      };
      // Fabric mapping (assumption, A6.3 to confirm): client ID is the user, the secrets go in extra_secrets.
      const connection = await createConnection(
        fabric
          ? {
              ...base,
              port: 1433,
              user_name: fields.clientId.trim(),
              extra_secrets: {
                tenant_id: fields.tenantId.trim(),
                client_secret: fields.clientSecret,
              },
            }
          : {
              ...base,
              port: Number(fields.port),
              user_name: fields.username.trim(),
              password: fields.password,
              extra_secrets: {},
            },
      );
      report = await testConnection(connection.id);
      const outcome = outcomeOf(report);
      if (outcome === "connected") {
        try {
          await activateConnection(connection.id);
        } catch (error) {
          // Already started (e.g. a second tab): carry on to the next screen.
          if (!(
            error instanceof ApiError && error.code === "run_already_started"
          ))
            throw error;
        }
        await queryClient.invalidateQueries({ queryKey: statusKey });
      }
      setResult({ phase: "done", outcome, report });
    } catch (error) {
      setResult({ phase: "done", outcome: outcomeOfError(error), report });
    }
  };

  const onSubmit: ComponentProps<"form">["onSubmit"] = (event) => {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateConnection(fields, engine)).length > 0) return;
    void run();
  };

  const formatCount = (n: number) => n.toLocaleString();

  return (
    <Page scene="connect"
      split
      reading={connected ? { value: "Verified", label: "Read-only", state: "aligned" }
        : testing ? { value: "Testing", label: "Access", state: "busy" }
        : result.phase === "done" ? { value: "Review", label: "Access", state: "apart" }
        : { value: "Access", label: "Read-only" }}
      title="Connect your database"
      subtitle="We only ever read your data. We never change it."
      side={<SafetyCard />}
      footer={
        <>
          <Button
            variant="secondary"
            icon={ArrowLeft}
            onClick={() => {
              void navigate("/onboarding/company");
            }}
          >
            Back
          </Button>
          {canEdit ? (
            <Button
              type="submit"
              form={FORM_ID}
              loading={testing}
              loadingLabel="Testing…"
              disabled={connected}
              iconAfter={ArrowRight}
            >
              Test and connect
            </Button>
          ) : connectedBefore ? (
            // Read-only, but the database is already connected: just move on.
            <Button
              iconAfter={ArrowRight}
              onClick={() => {
                void navigate("/onboarding/choose-data");
              }}
            >
              Continue
            </Button>
          ) : (
            <Tooltip content={READ_ONLY}>
              {(id) => (
                <Button iconAfter={ArrowRight} disabled aria-describedby={id}>
                  Test and connect
                </Button>
              )}
            </Tooltip>
          )}
        </>
      }
    >
      {!canEdit && <Alert tone="info" title={READ_ONLY} />}

      <Card>
        <form id={FORM_ID} noValidate onSubmit={onSubmit}>
          <fieldset
            disabled={testing || connected || !canEdit}
            className="flex flex-col gap-5"
          >
            <legend className="sr-only">Database connection</legend>
            <FormField label="Database type">
              {(control) => (
                <Select
                  control={control}
                  options={DATABASE_TYPES}
                  value={engine}
                  onChange={(e) => {
                    setEngine(e.target.value);
                  }}
                />
              )}
            </FormField>

            {fabric ? (
              <>
                <FormField
                  label="SQL connection string"
                  required
                  error={errors.host}
                >
                  {(control) => (
                    <TextInput
                      control={control}
                      value={fields.host}
                      placeholder="xxxx.datawarehouse.fabric.microsoft.com"
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => {
                        set("host")(e.target.value);
                      }}
                    />
                  )}
                </FormField>
                <FormField
                  label="Warehouse name"
                  required
                  error={errors.database}
                >
                  {(control) => (
                    <TextInput
                      control={control}
                      value={fields.database}
                      placeholder="Gold_WH"
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => {
                        set("database")(e.target.value);
                      }}
                    />
                  )}
                </FormField>
                <div className="grid gap-5 sm:grid-cols-2">
                  <FormField label="Tenant ID" required error={errors.tenantId}>
                    {(control) => (
                      <TextInput
                        control={control}
                        value={fields.tenantId}
                        autoComplete="off"
                        spellCheck={false}
                        onChange={(e) => {
                          set("tenantId")(e.target.value);
                        }}
                      />
                    )}
                  </FormField>
                  <FormField label="Client ID" required error={errors.clientId}>
                    {(control) => (
                      <TextInput
                        control={control}
                        value={fields.clientId}
                        autoComplete="off"
                        spellCheck={false}
                        onChange={(e) => {
                          set("clientId")(e.target.value);
                        }}
                      />
                    )}
                  </FormField>
                </div>
                <FormField
                  label="Client secret"
                  required
                  error={errors.clientSecret}
                >
                  {(control) => (
                    <PasswordInput
                      control={control}
                      value={fields.clientSecret}
                      onChange={(e) => {
                        set("clientSecret")(e.target.value);
                      }}
                    />
                  )}
                </FormField>
              </>
            ) : (
              <>
                <div className="grid gap-5 sm:grid-cols-[1fr_8rem]">
                  <FormField label="Host" required error={errors.host}>
                    {(control) => (
                      <TextInput
                        control={control}
                        value={fields.host}
                        placeholder="db.company.com"
                        autoComplete="off"
                        spellCheck={false}
                        onChange={(e) => {
                          set("host")(e.target.value);
                        }}
                      />
                    )}
                  </FormField>
                  <FormField label="Port" error={errors.port}>
                    {(control) => (
                      <TextInput
                        control={control}
                        value={fields.port}
                        inputMode="numeric"
                        onChange={(e) => {
                          set("port")(e.target.value);
                        }}
                      />
                    )}
                  </FormField>
                </div>
                <FormField label="Database" required error={errors.database}>
                  {(control) => (
                    <TextInput
                      control={control}
                      value={fields.database}
                      placeholder="analytics"
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => {
                        set("database")(e.target.value);
                      }}
                    />
                  )}
                </FormField>
                <div className="grid gap-5 sm:grid-cols-2">
                  <FormField label="Username" required error={errors.username}>
                    {(control) => (
                      <TextInput
                        control={control}
                        value={fields.username}
                        placeholder="readonly_user"
                        autoComplete="off"
                        spellCheck={false}
                        onChange={(e) => {
                          set("username")(e.target.value);
                        }}
                      />
                    )}
                  </FormField>
                  <FormField label="Password" required error={errors.password}>
                    {(control) => (
                      <PasswordInput
                        control={control}
                        value={fields.password}
                        onChange={(e) => {
                          set("password")(e.target.value);
                        }}
                      />
                    )}
                  </FormField>
                </div>
              </>
            )}
          </fieldset>
        </form>

        <div className="mt-6 flex flex-col gap-3 border-t border-border pt-5 text-sm text-muted">
          <p className="flex items-start gap-2">
            <Lock
              aria-hidden="true"
              className="mt-0.5 size-4 shrink-0"
              strokeWidth={1.75}
            />
            {fabric ? "Your client secret" : "Your password"} is encrypted and
            never shown again.
          </p>
          <div className="flex items-start gap-2">
            <ShieldCheck
              aria-hidden="true"
              className="mt-0.5 size-4 shrink-0"
              strokeWidth={1.75}
            />
            {egress.isPending ? (
              <Skeleton className="h-5 w-72" />
            ) : ips.length > 0 ? (
              <p className="flex flex-wrap items-center gap-2">
                Allow these IP addresses in your firewall:{" "}
                <IpAddresses ips={ips} />
              </p>
            ) : (
              <p>
                Make sure your firewall allows connections from our servers.
              </p>
            )}
          </div>
          <details className="group">
            <summary className="flex cursor-pointer items-center gap-2 font-medium text-brand-text underline-offset-4 hover:underline">
              <BookOpen
                aria-hidden="true"
                className="size-4"
                strokeWidth={1.75}
              />
              {fabric
                ? "How to create a read-only service principal"
                : "Read-only setup guide for PostgreSQL"}
            </summary>
            <div className="mt-3 flex flex-col gap-3 text-text-2">
              {fabric ? (
                <FabricReadOnlySteps />
              ) : (
                <>
                  <p>
                    Ask your IT team to create a user that can only read, then
                    enter its details above.
                  </p>
                  <CodeBlock
                    title="PostgreSQL script"
                    code={postgresReadOnlyScript(fields.database)}
                    copyLabel="Copy setup script"
                  />
                </>
              )}
            </div>
          </details>
        </div>
      </Card>

      <div ref={resultRef} aria-live="polite" className="flex flex-col gap-4">
        {testing && (
          <p className="flex items-center gap-2 text-sm text-muted">
            <Spinner /> Checking the connection and that it is read-only…
          </p>
        )}
        {result.phase === "done" && result.report !== null && (
          <Card>
            <Checklist
              label="Connection checks"
              items={checklistOf(result.report, formatCount)}
            />
          </Card>
        )}
        {connected && (
          <Alert tone="ok" role="status" title="Read-only access confirmed">
            <p>Continuing to choose your data…</p>
          </Alert>
        )}
        {result.phase === "done" && (
          <ProblemAlert
            outcome={result.outcome}
            report={result.report}
            ips={ips}
            database={fields.database}
            engine={engine}
          />
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3 text-sm text-muted">
        <span>Don&apos;t have these details?</span>
        <Tooltip content={COMING_SOON}>
          {(id) => (
            <Button
              variant="secondary"
              icon={UserPlus}
              disabled
              aria-describedby={id}
            >
              Ask a colleague from IT
            </Button>
          )}
        </Tooltip>
      </div>
    </Page>
  );
}
