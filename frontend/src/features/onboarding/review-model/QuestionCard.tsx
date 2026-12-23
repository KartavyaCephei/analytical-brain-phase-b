import { Select } from "../../../components/Select";
import { ArrowRight, Check, Clock, Pencil, Undo2 } from "lucide-react";
import { useEffect, useId, useState, type SyntheticEvent } from "react";
import { useOtherCount } from "../../../api/onboarding";
import { Button } from "../../../components/Button";
import { StatusPill } from "../../../components/StatusPill";
import { inputClass } from "../../../components/inputStyles";
import { plural, type Card } from "../review-understanding/cards";
import { EvidencePanel } from "../review-understanding/EvidencePanel";
import { QuestionChart } from "./charts/QuestionChart";
import { useModel } from "./modelContext";
import {
  TIME_SCOPES,
  answerText,
  countUnit,
  defaultPer,
  otherUnit,
  startOption,
  subject,
  type Option,
  type TimeScope,
} from "./review3";

/** Spec 5.2: an "Other" value's count shows within 1 s of typing. */
export const OTHER_DEBOUNCE_MS = 300;

type QuestionCardProps = {
  card: Card;
  /** Guided: one card, evidence open, and the guided bar's button saves the answer. */
  mode: "browse" | "guided";
  /** The form's id, so a button outside the card (the guided bar) can save it. */
  formId?: string;
  /** Called after the answer was saved (guided review moves on). */
  onAnswered?: () => void;
  level?: 2 | 3;
};

function useDebounced(value: string, ms: number): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebounced(value);
    }, ms);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, ms]);
  return debounced;
}

function Result({ children }: { children: string }) {
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 text-sm text-muted tabular-nums">
      <ArrowRight aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
      <span className="sr-only">gives </span>
      {children}
    </span>
  );
}

/** "Other": the typed value, its unit, and the live count under it. */
function OtherCount({ card, value, active }: { card: Card; value: string; active: boolean }) {
  const unit = countUnit(card);
  const debounced = useDebounced(value, OTHER_DEBOUNCE_MS);
  const count = useOtherCount(card.id, debounced, active && unit !== null);
  if (unit === null || !active || value.trim() === "") return null;
  if (count.isError) return <span className="text-sm text-muted">We couldn&apos;t count this value.</span>;
  if (count.data === undefined || debounced.trim() !== value.trim()) {
    return (
      <span role="status" className="text-sm text-muted">
        Counting…
      </span>
    );
  }
  return (
    <span role="status">
      <Result>{`${new Intl.NumberFormat().format(count.data.count)} ${unit}`}</Result>
    </span>
  );
}

/** Spec 5.2: the question card. Options come from real data and show what they produce. */
export function QuestionCard({ card, mode, formId, onAnswered, level = 3 }: QuestionCardProps) {
  const { showTechnical, canActOn, act } = useModel();
  const ownFormId = useId();
  const titleId = useId();
  const whyId = useId();
  const perId = useId();
  const otherId = useId();
  const errorId = useId();
  const [changing, setChanging] = useState(false);
  const [choice, setChoice] = useState<string | null>(() => startOption(card)?.id ?? null);
  const [other, setOther] = useState(card.answer?.other_value ?? "");
  const [per, setPer] = useState<TimeScope | null>(() => defaultPer(card));
  const [showWhy, setShowWhy] = useState(mode === "guided");
  const [error, setError] = useState<string | null>(null);

  const canAnswer = canActOn(card);
  const answered = card.status === "confirmed" && card.answer !== null;
  const affects = card.impact?.affects ?? [];
  const chosen: Option | undefined = card.options.find((o) => o.id === choice);
  const Heading = level === 2 ? "h2" : "h3";
  const form = formId ?? ownFormId;

  if (answered && !changing) {
    return (
      <article
        aria-label={card.title}
        data-question=""
        className={`flex flex-wrap items-center gap-x-4 gap-y-1 rounded-card bg-surface px-4 py-2.5 ${
          mode === "guided" ? "" : "border border-border"
        }`}
      >
        <div className="min-w-0 flex-1">
          <Heading className="sr-only">{card.title}</Heading>
          <p className="text-sm text-text">
            <span className="font-medium">{subject(card)}</span>
            {" = "}
            {answerText(card)}
          </p>
        </div>
        <span className="inline-flex items-center gap-1.5 text-sm font-medium text-ok">
          <Check aria-hidden="true" className="size-4" strokeWidth={2} />
          Answered
        </span>
        {canAnswer && (
          <>
            <Button
              variant="ghost"
              icon={Pencil}
              className="h-8 px-2.5"
              onClick={() => {
                setChanging(true);
              }}
            >
              Change
            </Button>
            <Button
              variant="ghost"
              icon={Undo2}
              className="h-8 px-2.5"
              onClick={() => {
                act(card.id, { action: "undo" });
              }}
            >
              Undo
            </Button>
          </>
        )}
      </article>
    );
  }

  const save = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canAnswer) return;
    if (chosen === undefined) {
      setError("Choose an answer first.");
      return;
    }
    if (chosen.kind === "other" && other.trim() === "") {
      setError("Type a value for Other, or choose another answer.");
      return;
    }
    setError(null);
    act(card.id, {
      action: "answer",
      option_id: chosen.id,
      ...(chosen.kind === "other" ? { other_value: other.trim() } : {}),
      ...(per !== null && chosen.kind !== "not_used" ? { per } : {}),
    });
    setChanging(false);
    onAnswered?.();
  };

  const unit = otherUnit(card);
  const showPer = defaultPer(card) !== null;

  return (
    <article
      aria-labelledby={titleId}
      data-question=""
      className={`flex flex-col gap-4 rounded-card bg-surface ${mode === "guided" ? "p-0" : "border border-border p-5"}`}
    >
      <header className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <Heading id={titleId} className={mode === "guided" ? "text-2xl font-bold tracking-tight text-text" : "text-base font-semibold text-text"}>
            {card.title}
          </Heading>
          {showTechnical && card.technical_name !== null && (
            <p className="mt-0.5 font-mono text-xs break-all text-muted">{card.technical_name}</p>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {card.status === "skipped" && <StatusPill status="skipped" />}
          {affects.length > 0 && (
            <span className="rounded-full border border-border bg-subtle px-2.5 py-0.5 text-xs font-medium text-text-2 tabular-nums">
              {`Affects ${plural(affects.length, "metric")}`}
            </span>
          )}
        </div>
      </header>

      {card.proposal !== null && <p className="text-sm leading-6 text-text-2">{card.proposal}</p>}

      <form id={form} noValidate onSubmit={save} className="flex flex-col gap-4">
        <fieldset className="flex flex-col gap-2" aria-describedby={error === null ? undefined : errorId}>
          <legend className="sr-only">{card.title}</legend>
          {card.options.map((option) => {
            const checked = choice === option.id;
            const radio = (
              <input
                type="radio"
                name={`${form}-answer`}
                value={option.id}
                checked={checked}
                disabled={!canAnswer}
                className="size-4 shrink-0 accent-brand"
                onChange={() => {
                  setChoice(option.id);
                  setError(null);
                }}
              />
            );
            const box = `flex flex-wrap items-center gap-x-3 gap-y-2 rounded-card border px-3 py-2.5 transition-colors duration-150 ${
              checked ? "border-brand bg-brand-soft/40" : "border-border hover:bg-hover"
            }`;
            if (option.kind === "other") {
              return (
                <div key={option.id} className={box}>
                  <label className="inline-flex items-center gap-3 text-sm text-text">
                    {radio}
                    {option.label}
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      id={otherId}
                      type="text"
                      aria-label={`${option.label} value`}
                      value={other}
                      maxLength={200}
                      disabled={!canAnswer}
                      autoComplete="off"
                      className={`${inputClass} h-9 w-36 border-border-strong`}
                      onChange={(e) => {
                        setOther(e.target.value);
                        setChoice(option.id);
                        setError(null);
                      }}
                    />
                    {unit !== null && <span className="text-sm whitespace-nowrap text-text-2">{unit}</span>}
                  </div>
                  <span className="ml-auto">
                    <OtherCount card={card} value={other} active={checked} />
                  </span>
                </div>
              );
            }
            return (
              <label key={option.id} className={`${box} cursor-pointer`}>
                {radio}
                <span className="min-w-0 flex-1 text-sm text-text">
                  {option.label}
                  {option.suggested && <span className="ml-2 text-xs font-medium text-muted">Suggested</span>}
                </span>
                {option.result !== null && <Result>{option.result}</Result>}
              </label>
            );
          })}
        </fieldset>
        {error !== null && (
          <p id={errorId} role="alert" className="text-sm text-err">
            {error}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3">
          {showPer ? (
            <div className="flex items-center gap-2">
              <label htmlFor={perId} className="text-sm font-medium text-text-2">
                Per:
              </label>
              <div className="relative">
                <Select
                  id={perId}
                  value={per ?? "per_month"}
                  disabled={!canAnswer || chosen?.kind === "not_used"}
                  className="w-44"
                  options={TIME_SCOPES}
                  onChange={(e) => {
                    const next = TIME_SCOPES.find((t) => t.value === e.target.value);
                    if (next !== undefined) setPer(next.value);
                  }}
                />
              </div>
            </div>
          ) : (
            <span />
          )}
          <button
            type="button"
            aria-expanded={showWhy}
            aria-controls={whyId}
            className="inline-flex items-center gap-1 text-sm font-medium text-brand-text underline-offset-2 hover:underline"
            onClick={() => {
              setShowWhy(!showWhy);
            }}
          >
            Why we&apos;re asking
            <ArrowRight
              aria-hidden="true"
              className={`size-3.5 transition-transform duration-150 ${showWhy ? "rotate-90" : ""}`}
              strokeWidth={2}
            />
          </button>
        </div>

        {showWhy && (
          <div id={whyId} className="flex flex-col gap-4 rounded-card border border-border bg-subtle p-4">
            <EvidencePanel
              card={card}
              heading={false}
              chart={<QuestionChart card={card} selectedOptionId={choice} />}
            />
            {affects.length > 0 && <p className="text-sm text-muted">{`Affects: ${affects.join(", ")}`}</p>}
          </div>
        )}

        {canAnswer ? (
          mode === "browse" && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {changing && (
                <Button
                  variant="ghost"
                  className="h-9"
                  onClick={() => {
                    setChanging(false);
                    setError(null);
                  }}
                >
                  Cancel
                </Button>
              )}
              <Button type="submit" icon={Check} className="h-9">
                Save answer
              </Button>
            </div>
          )
        ) : (
          card.status === "needs_you" && (
            <p className="inline-flex items-center gap-1.5 text-sm text-muted">
              <Clock aria-hidden="true" className="size-4" strokeWidth={1.75} />A business reviewer or admin answers this question.
            </p>
          )
        )}
      </form>
    </article>
  );
}
