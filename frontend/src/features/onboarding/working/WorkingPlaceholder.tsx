import { AnalysisDetails, EvidenceLog, type Detail } from "./AnalysisDetails";
import { reports } from "../../../mocks/analysisData";
import { Check, ChevronRight, Clock3, LockKeyhole, TriangleAlert, Tags, Circle, CircleAlert, LoaderCircle, type LucideIcon } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { Link, Navigate, useLocation } from "react-router";

import { useContext, useEffect, useState } from "react";
import { agents } from "./agents";
import { MotionPaused } from "../../../components/motion";
import { AgentArt } from "./AgentArt";
import { routeForStage } from "../../../shell/steps";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMe } from "../../../api/auth";
import { retryRun, statusKey, useStatus, watchOnboarding } from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";

type StepStatus = Schemas["StepStatus"];

/** Step names in the user's words (spec: Working screen). */
const STEP_LABEL: Record<Schemas["WorkingStep"], string> = {
  scan_tables: "Finding your tables",
  measure_tables: "Measuring your tables",
  personal_data: "Looking for personal data",
  data_problems: "Looking for data problems",
  describe: "Describing your data",
  joins: "Finding how tables connect",
  levels: "Finding levels",
  rules: "Suggesting business rules",
  metrics: "Suggesting metrics",
  drivers: "Finding what drives your numbers",
  check_numbers: "Checking the numbers",
};

const STATE: Record<Schemas["StepState"], { Icon: LucideIcon; tone: string; word: string }> = {
  done: { Icon: Check, tone: "text-ok", word: "done" },
  running: { Icon: LoaderCircle, tone: "text-terracotta animate-spin", word: "in progress" },
  pending: { Icon: Circle, tone: "text-faint", word: "not started" },
  failed: { Icon: CircleAlert, tone: "text-err", word: "needs attention" },
};

function Workbench({steps,findings,refreshing,replay}:{replay:((job:StepStatus["step"])=>void)|undefined;steps:StepStatus[];findings:Schemas["FindingCounts"]|undefined;refreshing:boolean}) {
  const demo = replay!==undefined;
  const paused=useContext(MotionPaused);
  const [detailView,setDetailView]=useState<Detail>();
  const [inspect,setInspect]=useState<StepStatus["step"]>();
  const active = steps.find(s=>s.state==="running") ?? steps.find(s=>s.state==="failed") ?? steps.find(s=>s.state==="pending") ?? steps.at(-1);
  const current = steps.find(s=>s.step===inspect) ?? active;
  if(!current) return <div className="rounded-xl border border-border bg-surface p-10 text-center text-sm" role="status">Waiting for the analysis tasks…</div>;
  const job=current.step;
  const [name,,Icon,output]=agents[job];
  const count=current.done;
  const total=current.total;
  const share=total && count!==null ? Math.max(0,Math.min(1,count/total)) : current.state==="done"?1:0;
  const number=String(steps.indexOf(current)+1).padStart(2,"0");
  const following=inspect===undefined;
  const working=current.state==="running"&&!refreshing;
  const summary=[
    [LockKeyhole,"Sensitive columns","columns with personal data (will be hidden)",findings?.personal_data_columns??0],
    [TriangleAlert,"Data problems","data problems",findings?.data_problems??0],
    [Tags,"Names to review","tables whose names don't match their contents",findings?.misnamed_tables??0],
  ] as const;
  const openTask=()=>{setDetailView({job,title:name+" checks",step:current,summaryOnly:!demo});};
  const categories=["personal_data","data_problems","describe"] as const;
  const found=summary.some(([, , ,n])=>n>0);
  return <>
    {detailView&&<AnalysisDetails {...detailView} step={steps.find(s=>s.step===detailView.job)??detailView.step} close={()=>{setDetailView(undefined);}}/>}
    {steps.filter(s=>s.failed>0||s.state==="failed").map(s=><div key={s.step} role="alert" className="mb-3 rounded-lg border border-err-border bg-err-bg px-4 py-3 text-sm text-err">
      {STEP_LABEL[s.step]} needs attention. {s.failed>0&&String(s.failed)+" tables could not be analysed."}{" "}
      <button type="button" className="underline" onClick={()=>{setDetailView({job:s.step,title:agents[s.step][0]+" checks",step:s,summaryOnly:true});}}>View details</button>
    </div>)}
    <div className="grid items-stretch gap-4 lg:grid-cols-[minmax(0,1.85fr)_minmax(340px,1fr)]">
      <section aria-label="Agent workspace" data-agent={job} data-scene="working" data-motion="agents" className="flex min-w-0 flex-col overflow-hidden rounded-2xl border border-border bg-surface">
        <div className="relative isolate flex h-56 flex-1 items-center justify-center overflow-hidden bg-radial from-surface to-brand-soft/60 sm:h-64">
          <div className="absolute inset-0 -z-10 bg-[radial-gradient(var(--color-border-strong)_0.75px,transparent_1px)] bg-size-[17px_17px] opacity-50"/>
          <div className="absolute inset-x-4 top-4 z-10 flex items-center justify-between gap-2 sm:inset-x-6 sm:top-5">
            <div className="flex items-center gap-2 font-mono text-xs tracking-wider text-muted uppercase"><span className="grid size-7 place-items-center rounded-md border border-border-strong bg-surface text-text">{number}</span>{name} agent</div>
            {following?<span className="flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1 text-xs font-medium"><span data-loop="" className={working?"size-2 animate-pulse rounded-full bg-brand ring-1 ring-brand/30":"size-2 rounded-full bg-faint"} />{refreshing?"Reconnecting":demo&&paused?"Paused":working?(demo?"Live demo":"Live"):STATE[current.state].word}</span>
            :<button type="button" className="rounded-full border border-border-strong bg-white px-3 py-1 text-xs" onClick={()=>{setInspect(undefined);}}>Follow live</button>}
          </div>
          <div key={job} className={`relative mt-8 mb-2 aspect-[640/364] w-[76%] max-w-[340px] animate-rise ${working||!following?"":"[&_[data-loop]]:animate-none"}`}>
            <AgentArt job={job} share={share} demo={demo}/>
            <div className="absolute top-[26%] right-[3%] hidden items-center sm:flex">
              <span className="size-2 rounded-full bg-brand"/><span className="w-9 border-t border-dashed border-border-strong"/>
              <button type="button" onClick={openTask} className="flex items-center gap-2 rounded-md border border-border bg-surface px-2.5 py-2 text-xs font-medium shadow-xs hover:border-border-strong"><Icon className="size-4"/>{output}<ChevronRight className="size-3"/></button>
            </div>
          </div>
          <button type="button" onClick={()=>{setDetailView({job,title:"Read-only access",access:true});}} className="absolute bottom-4 left-5 flex items-center gap-1.5 text-[11px] text-muted hover:underline"><LockKeyhole className="size-3"/>Read-only<ChevronRight className="size-3"/></button>
        </div>
      </section>
      <section className="flex min-w-0 flex-col rounded-2xl border border-border bg-surface p-3 sm:px-4">
        <div className="mb-2 flex items-center justify-between"><h2 className="font-semibold tracking-tight">Agent activity</h2><span className="text-xs text-muted">{steps.filter(s=>s.state==="done").length} of {steps.length} complete</span></div>
        <ol aria-label="Progress" className="flex flex-col gap-0.5">
          {steps.map(step=>{
            const [agent,,Glyph]=agents[step.step];
            const {Icon:StateIcon,tone,word}=STATE[step.state];
            const selected=step.step===job;
            const running=step.state==="running";
            return <li key={step.step} className="flex flex-1 items-stretch gap-1">
              <button type="button" aria-pressed={selected} aria-label={(demo?"Play ":"Inspect ")+agent+" agent, "+word}
                onClick={()=>{
                  if(demo){
                    replay(step.step);
                  }else setInspect(step.step===active?.step||selected?undefined:step.step);
                }}
                className={`flex min-w-0 flex-1 items-center gap-2 rounded-lg border px-2 py-1 text-left transition-colors ${selected?"border-brand/30 bg-brand-soft":"border-transparent hover:border-border hover:bg-page"}`}>
                <span className={`grid size-8 shrink-0 place-items-center rounded-lg ${selected?"bg-brand text-white":"bg-subtle text-muted"}`}><Glyph className="size-4" strokeWidth={1.7}/></span>
                <span className="min-w-0 flex-1">
                  <strong className="block text-sm font-medium leading-tight">{STEP_LABEL[step.step]}</strong><span className="sr-only">, </span>
                  <span className="flex flex-wrap items-center gap-x-2 text-xs leading-tight text-muted"><span className="first-letter:uppercase">{word}</span>
                  {step.done!==null&&step.total!==null&&step.total>0&&<span className="border-l border-border-strong pl-2 tabular-nums">{step.done} of {step.total} tables</span>}</span>
                </span>
                <StateIcon aria-hidden="true" data-loop={running?"":undefined} className={"size-4 shrink-0 "+tone}/>
              </button>
              <button type="button" aria-label={"Details for "+agent} className="rounded-md px-1 text-muted hover:bg-hover hover:text-text" onClick={()=>{setDetailView({job:step.step,title:agent+" checks",step,summaryOnly:!demo,focus:running?Math.min(2,Math.floor(3*(step.done??0)/(step.total||1))):undefined});}}><ChevronRight className="size-4"/></button>
            </li>;
          })}
        </ol>
        <p className="mt-1.5 border-t border-border pt-1.5 text-xs text-muted">{demo?"Select an agent to replay. Open the arrow for checks and results.":"Select an agent to inspect its task. Analysis continues in the background."}</p>
      </section>
    </div>
    <section aria-label={found?"What we've found so far":"Findings"} className="grid items-center gap-3 rounded-2xl border border-border bg-surface p-5 sm:grid-cols-3 lg:grid-cols-4">
      <div className="sm:col-span-3 lg:col-span-1"><h2 className="font-semibold tracking-tight">Findings so far</h2><p className="mt-1 text-xs text-muted">Updated as tables are checked</p></div>
      {summary.map(([Glyph,title,detail,n],i)=>{
        const task=categories[i]??"describe";
        const last=import.meta.env.MODE==="mocks" && demo?reports[task]?.[n-1]:undefined;
        return <button type="button" key={title} aria-label={title+", "+String(n)+" findings"} onClick={()=>{setDetailView({job:task,title,count:n,summaryOnly:!demo,step:steps.find(s=>s.step===task)});}} className="flex min-w-0 items-center gap-3 rounded-lg border-border p-2 text-left hover:bg-page lg:border-l lg:pl-5">
          <Glyph className="size-5 shrink-0 text-muted" strokeWidth={1.6}/><strong key={n} className="animate-rise text-2xl font-medium tabular-nums">{n}</strong>
          <span className="min-w-0 flex-1 text-sm">{title}{demo&&<span key={n} className="mt-0.5 block animate-rise text-xs wrap-anywhere text-muted">{last?(task==="describe"?"Proposed · "+last[1]:last[0].slice(last[0].lastIndexOf(".")+1)+" · "+last[1]):"No findings yet"}</span>}</span>
          <ChevronRight className="size-4 shrink-0 text-muted"/>{n>0&&<span className="sr-only">{detail}</span>}
        </button>;
      })}
    </section>
    {!detailView&&<EvidenceLog steps={steps} findings={findings}/>}
  </>;
}

const tasks:StepStatus["step"][]=["scan_tables","measure_tables","personal_data","data_problems","describe"];
function playback(tick:number){
  const fraction=(i:number)=>Math.max(0,Math.min(1,tick/15-i));
  const steps:StepStatus[]=tasks.map((step,i)=>({
    step,state:i===Math.floor(tick/15)?"running":i<tick/15?"done":"pending",
    done:i>tick/15?null:Math.floor(fraction(i)*74),total:74,failed:0
  }));
  return {stage:"understanding",steps,findings:{personal_data_columns:Math.ceil(fraction(2)*12),data_problems:Math.ceil(fraction(3)*23),misnamed_tables:Math.ceil(fraction(4)*8)}};
}

/** Stages in which the Working screen expects the run to be busy. */
const WORKING_STAGES: ReadonlySet<Schemas["OnboardingStage"]> = new Set(["understanding", "modeling"]);

/** The run is not running and waits for no one: a step stopped on an error. */
function isStopped(status: Schemas["OnboardingStatus"] | undefined): boolean {
  return status !== undefined && !!status.run_id && !status.working && status.review === null && WORKING_STAGES.has(status.stage);
}

function StoppedNotice() {
  const queryClient = useQueryClient();
  const { data: me } = useMe();
  const retry = useMutation({
    mutationFn: retryRun,
    onSuccess: (status) => { queryClient.setQueryData(statusKey, status); },
  });
  const isAdmin = me?.role === "admin";
  return (
    <Alert
      tone="err"
      role="alert"
      title="The analysis stopped before it finished."
      actions={
        isAdmin ? (
          <Button onClick={() => { retry.mutate(); }} loading={retry.isPending} loadingLabel="Starting again…">
            Try again
          </Button>
        ) : undefined
      }
    >
      <p>Something went wrong on our side. Nothing you chose is lost: trying again continues from the last step that finished.</p>
      {!isAdmin && <p>Ask your admin to try again.</p>}
      {retry.isError && <p className="text-err">We couldn&apos;t start it again. Please try once more.</p>}
    </Alert>
  );
}

/**
 * Where "Use these tables" leads. Shows the steps the status reports and what was found,
 * refreshes on every event from the live stream (status polling covers a dropped stream),
 * and moves on to the review screen once that review is open.
 */
export function WorkingPlaceholder() {
  const queryClient = useQueryClient();
  const statusQuery = useStatus();
  const { data: remote, refetch, isError, isFetchedAfterMount } = statusQuery;
  const runId = remote?.run_id;

  // Live progress: refresh the status on every event; reconnect after 3 s if the stream drops.
  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    const refresh = () => { void queryClient.invalidateQueries({ queryKey: statusKey }); };
    async function watch() {
      while (!controller.signal.aborted) {
        try {
          await watchOnboarding(controller.signal, refresh);
        } catch {
          // Status polling remains available while the event stream is offline.
        }
        await new Promise<void>((resolve) => {
          if (controller.signal.aborted) {
            resolve();
            return;
          }
          const finish = () => {
            window.clearTimeout(timer);
            controller.signal.removeEventListener("abort", finish);
            resolve();
          };
          const timer = window.setTimeout(finish, 3000);
          controller.signal.addEventListener("abort", finish, { once: true });
        });
      }
    }
    void watch();
    return () => { controller.abort(); };
  }, [queryClient, runId]);

  useEffect(() => {
    if (!remote?.working) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) void refetch({ cancelRefetch: false });
    }, 5000);
    return () => { window.clearInterval(timer); };
  }, [remote?.working, refetch]);
  const params = new URLSearchParams(useLocation().search);
  const summaryView = params.get("view") === "analysis";
  const demo = import.meta.env.MODE === "mocks" && ["agents","live"].includes(params.get("demo") ?? "");
  const [sawRun, setSawRun] = useState(false);
  if (remote?.working && !sawRun) setSawRun(true);
  const duration = tasks.length * 15;
  const paused=useContext(MotionPaused);
  const [tick,setTick]=useState(0);
  useEffect(()=>{
    if(!demo||paused||tick>=duration)return;
    const timer=window.setInterval(()=>{if(!document.hidden)setTick(n=>Math.min(duration,n+1));},600);
    return ()=>{window.clearInterval(timer);};
  },[demo,paused,tick,duration]);
  const status=demo ? playback(tick) : remote;
  const eta=remote?.eta_seconds;
  const stage = remote?.stage;
  const reviewReady = isFetchedAfterMount && !remote?.working && (stage==="review_2" || stage==="review_3");
  if(!demo && reviewReady && !summaryView && !sawRun) return <Navigate to={routeForStage(stage)} replace/>;
  const complete = demo ? tick===duration : reviewReady || stage==="published" || stage==="validating";
  const waiting = !demo && (stage==="company" || stage==="connection" || stage==="review_1");
  const nextRoute = demo ? "/onboarding/check-understanding?stage=review_2" : stage && routeForStage(stage);
  const heading = complete ? "Analysis complete" : waiting ? "Data analysis" : "We're analysing your data";
  const message = waiting ? "Choose your data to start the analysis." : complete ? "Your analysis results are ready." : "You can close this page. We’ll email you when your review is ready.";
  return (
    <div className="mx-auto flex w-full max-w-[1240px] flex-col gap-4 px-5 py-5 md:px-10 md:py-7">
      <header className="flex flex-wrap items-center justify-between gap-x-5 gap-y-3 pb-1">
        <div>
          <h1 className="animate-rise text-[28px] leading-tight font-medium tracking-[-0.05em] text-balance md:text-[36px]">
            {heading}
          </h1>
          <p className="mt-1.5 text-sm text-muted">
            {message}
          </p>
        </div>
        {(complete || waiting) && nextRoute && (
          <Link reloadDocument={demo} className="rounded-full bg-brand px-5 py-2 text-sm font-medium text-white" to={nextRoute}>
            {waiting ? "Continue setup" : !demo && stage==="published" ? "View workspace" : "Continue to review"}
          </Link>
        )}
        {!demo && remote?.working && eta != null && eta > 0 && (
          <span className="inline-flex items-center gap-2 rounded-full bg-brand-soft px-3 py-2 text-xs font-medium text-brand-text">
            <Clock3 aria-hidden="true" className="size-4" />
            {Math.ceil(eta / 60)} min remaining
          </span>
        )}
      </header>
      {!demo && isFetchedAfterMount && isStopped(remote) && <StoppedNotice />}
      {isError&&<p role="alert" className="text-sm text-err">Unable to refresh progress. <button type="button" className="underline" onClick={()=>{void refetch();}}>Retry</button></p>}
      {!waiting && (!complete || status?.steps.length) ? <Workbench replay={demo?(job)=>{const i=tasks.indexOf(job);if(i>=0)setTick(i*15);}:undefined}
        steps={status?.steps??[]} findings={status?.findings} refreshing={isError}/> : null}
    </div>
  );
}
