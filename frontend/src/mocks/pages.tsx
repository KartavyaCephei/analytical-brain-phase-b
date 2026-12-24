/** Preview pages of the later steps, with made-up data. Only for development (ASK-116). */
import type { ReactElement } from "react";
import { BoardLibrary } from "../features/questions/boards/BoardLibrary";
import { ChartCard } from "../features/questions/charts/ChartCard";
import { EvidenceSheet } from "../features/questions/evidence/EvidenceSheet";
import { Progress } from "../features/questions/progress/Progress";
import { boardResults, boards } from "./boards";
import { chartCases } from "./charts";
import { evidence } from "./evidence";
import { Dashboard, History, Home } from "./PageViews";
import { progressLines } from "./progress";

const nothing = () => undefined;

export const pages: { id: string; title: string; element: ReactElement }[] = [
  {
    id: "progress",
    title: "Progress (step 13)",
    element: (
      <div className="mx-auto max-w-[850px] space-y-4">
        {[2, 3, 4, 6].map((n) => (
          <Progress key={n} lines={progressLines.slice(0, n)} />
        ))}
        <Progress />
      </div>
    ),
  },
  {
    id: "evidence",
    title: "Evidence (step 12)",
    element: (
      <div className="mx-auto max-w-3xl">
        <EvidenceSheet evidence={evidence} />
      </div>
    ),
  },
  {
    id: "charts",
    title: "Charts (step 18)",
    element: (
      <div className="mx-auto grid max-w-[1100px] gap-x-5 lg:grid-cols-2">
        {chartCases.map((c) => (
          <ChartCard key={c.id} visual={c.visual} />
        ))}
      </div>
    ),
  },
  { id: "history", title: "Conversations (step 14)", element: <History /> },
  { id: "home", title: "Home (step 17)", element: <Home /> },
  {
    id: "dashboards",
    title: "Dashboards (step 16)",
    element: <BoardLibrary boards={boards} results={boardResults} create={nothing} open={nothing} edit={nothing} pin={nothing} />,
  },
  { id: "dashboard", title: "Pinned dashboard (step 16)", element: <Dashboard /> },
];
