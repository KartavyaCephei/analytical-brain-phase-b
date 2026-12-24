/** The preview pages that have state. */
import { useState } from "react";
import { BoardPage } from "../features/questions/boards/BoardPage";
import { Conversations } from "../features/questions/history/Conversations";
import { HistoryRail } from "../features/questions/history/HistoryRail";
import { HomePage } from "../features/questions/home/HomePage";
import { HomeWatch } from "../features/questions/watch/HomeWatch";
import { board, boardResults, boards } from "./boards";
import { conversations } from "./history";
import { detailBlock, focusBlock, kpiBlocks, mainBlock, rankingBlock } from "./home";
import { watch } from "./watch";

const nothing = () => undefined;

export function History() {
  const [search, setSearch] = useState("");
  const [savedOnly, setSavedOnly] = useState(false);
  return (
    <div className="grid min-w-0 grid-cols-1 gap-8 lg:grid-cols-[240px_minmax(0,1fr)]">
      <HistoryRail items={conversations.items} current="c-1" open={nothing} find={nothing} openAll={nothing} />
      <Conversations
        list={conversations}
        search={search}
        setSearch={setSearch}
        savedOnly={savedOnly}
        setSavedOnly={setSavedOnly}
        open={nothing}
        toggleSaved={nothing}
        newQuestion={nothing}
        loadMore={nothing}
      />
    </div>
  );
}

export function Home() {
  const [period, setPeriod] = useState(30);
  const [region, setRegion] = useState("north");
  return (
    <HomePage
      dateText="24 December 2026"
      clientName="Sample company"
      areaLabel="Sales"
      periods={[7, 30, 90]}
      period={period}
      setPeriod={setPeriod}
      main={{ splitLabel: "Channel", result: mainBlock }}
      kpis={kpiBlocks.map((result) => ({ result }))}
      focus={{ result: focusBlock }}
      ranking={{
        label: "Regions",
        list: { result: rankingBlock },
        detail: { result: detailBlock },
        choices: [{ label: "Region", value: region, set: setRegion, options: ["North", "South", "East", "West"].map((label) => ({ value: label.toLowerCase(), label })) }],
      }}
      boards={boards}
      watch={<HomeWatch {...watch} save={nothing} remove={nothing} />}
      ask={nothing}
      openAsk={nothing}
      openBoard={nothing}
      openBoards={nothing}
    />
  );
}

export function Dashboard() {
  const [shown, setShown] = useState(board);
  const [editing, setEditing] = useState(false);
  const [region, setRegion] = useState("All regions");
  return (
    <BoardPage
      board={shown}
      slots={Object.fromEntries(Object.entries(boardResults).map(([id, result]) => [id, { result }]))}
      editing={editing}
      setEditing={setEditing}
      back={nothing}
      togglePin={() => {
        setShown({ ...shown, pinned: !shown.pinned });
      }}
      toggleStart={() => {
        setShown({ ...shown, start_page: !shown.start_page });
      }}
      kinds={[
        { id: "metric", label: "Metric" },
        { id: "trend", label: "Trend" },
        { id: "ranking", label: "Regions" },
      ]}
      add={nothing}
      change={(tiles) => {
        setShown({ ...shown, tiles });
      }}
      filters={[{ label: "Region", options: ["All regions", "North", "South", "East", "West"], value: region, set: setRegion }]}
      resetFilters={() => {
        setRegion("All regions");
      }}
      dateText="24 December 2026"
    />
  );
}
