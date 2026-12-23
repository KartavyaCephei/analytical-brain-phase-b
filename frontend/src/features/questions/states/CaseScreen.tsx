import { useEffect, useState, type ReactElement } from "react";
import { ArrowUpRight, Grid2X2 } from "lucide-react";
import { EmptyState } from "../../../components/EmptyState";
import * as answers from "./AnswerStates";
import * as results from "./ResultStates";
import { cases, type CaseId } from "./cases";
import "./states.css";

const screens: Record<CaseId, ReactElement> = {
  "question-back": <answers.QuestionBack />,
  "cannot-answer": <answers.CannotAnswer />,
  "no-data": <answers.NoData />,
  partial: <answers.Partial />,
  error: <answers.Failed />,
  "no-access": <answers.NoAccess />,
  "several-answers": <answers.SeveralAnswers />,
  "text-left-out": <answers.TextLeftOut />,
  notes: <answers.Notes />,
  "old-data": <answers.OldData />,
  feedback: <answers.FeedbackStates />,
  blocks: <answers.Blocks />,
  "no-number": <answers.NoNumber />,
  "data-problem": <results.DataProblem />,
  target: <results.Target />,
  "no-target": <results.NoTarget />,
  rules: <results.Rules />,
  masked: <results.Masked />,
  "small-groups": <results.SmallGroups />,
  "level-down": <results.LevelDown />,
  notice: <results.Notice />,
};

const themeKey = "cephei-preview/case-theme";
function savedTheme() {
  try {
    return localStorage.getItem(themeKey) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

/** One preview case. The light/dark choice applies to these screens only. */
export function CaseScreen({ id }: { id: string }) {
  const [theme, setTheme] = useState(savedTheme);
  useEffect(() => {
    document.documentElement.dataset.caseTheme = theme;
    return () => {
      delete document.documentElement.dataset.caseTheme;
    };
  }, [theme]);
  const entry = cases.find((c) => c.id === id);
  const content = entry && screens[entry.id];
  return (
    <div className={"mx-auto " + (id === "blocks" ? "max-w-[1100px]" : "max-w-[850px]")}>
      <div className="split mb-6">
        <div>
          <div className="cap mb-1">{entry ? "Preview case " + String(entry.no) + " of " + String(cases.length) : "Preview"}</div>
          <h2 role="heading" aria-level={1}>
            {entry?.title ?? "Screen not found"}
          </h2>
        </div>
        <div className="seg" role="group" aria-label="Style">
          {(["light", "dark"] as const).map((t) => (
            <button
              key={t}
              className={theme === t ? "chosen" : ""}
              aria-pressed={theme === t}
              onClick={() => {
                setTheme(t);
                try {
                  localStorage.setItem(themeKey, t);
                } catch {
                  /* Storage unavailable. Keep the choice in memory. */
                }
              }}
            >
              {t === "light" ? "Light" : "Dark"}
            </button>
          ))}
        </div>
      </div>
      {content ?? (
        <EmptyState icon={Grid2X2} message="This preview screen does not exist. Open Explore to choose one." />
      )}
    </div>
  );
}

/** The entries in the Explore sheet. */
export function CaseList({ open }: { open: (id: CaseId) => void }) {
  return (
    <>
      {(
        [
          ["states", "Answer states"],
          ["results", "New results"],
        ] as const
      ).map(([group, title]) => (
        <section key={group} aria-label={title} className="mt-6">
          <h3 className="mb-3">{title}</h3>
          <div className="grid gap-3 sm:grid-cols-2">
            {cases
              .filter((c) => c.group === group)
              .map((c) => (
                <button
                  key={c.id}
                  className="row hover:bg-subtle border border-border p-3 rounded-xl text-left"
                  onClick={() => {
                    open(c.id);
                  }}
                >
                  <span aria-hidden="true" className="w-5 shrink-0 text-muted">
                    {c.no}
                  </span>
                  {c.title}
                  <ArrowUpRight className="ml-auto" size={15} aria-hidden="true" />
                </button>
              ))}
          </div>
        </section>
      ))}
    </>
  );
}
