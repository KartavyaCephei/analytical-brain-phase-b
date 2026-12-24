/** Home with the data of the server (step 17). Each block runs alone (SAV-8), with the view id of the server. */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { askNew } from "../ask/chats";
import { cellText } from "../charts/data";
import { useBlock, useBlocks } from "../saved/useBlock";
import { features } from "../shell/features";
import { go } from "../shell/route";
import { WatchPage } from "../watch/WatchPage";
import { HomePage, type Choice, type HomeProps } from "./HomePage";

const FIRST_PERIOD = 30;

export function HomeScreen({ me }: { me: Schemas["MeReply"] }) {
  const [area, setArea] = useState(me.default_area);
  const [period, setPeriod] = useState(FIRST_PERIOD);
  const { data, error, refetch } = useQuery({ queryKey: ["home", area], queryFn: () => api.home(area), retry: false });
  if (error && !data)
    return (
      <Alert
        tone="err"
        role="alert"
        title="Home could not be loaded"
        actions={
          <button type="button" className="btn" onClick={() => void refetch()}>
            Try again
          </button>
        }
      >
        <p>{errorText(error)}</p>
      </Alert>
    );
  if (!data)
    return (
      <p role="status" className="sub">
        Loading…
      </p>
    );
  const choice: Choice = { label: "Area", value: area, set: setArea, options: me.areas.map((a) => ({ value: a.name, label: a.label })) };
  return <Sections key={area} area={area} areaChoice={choice} home={data} period={period} setPeriod={setPeriod} />;
}

/** The value filters of the ranking: the chosen value (first the largest one) and the page filter. */
function useRanking(area: string, ranking: Schemas["HomeRanking"] | null | undefined, run: Schemas["ViewRun"]): HomeProps["ranking"] {
  const [picked, pick] = useState("");
  const [filter, setFilter] = useState("");
  const filterBy = ranking?.filter_dimension;
  const filters = filterBy && filter ? [{ dimension: filterBy, value: filter }] : [];
  const list = useBlock(ranking?.view_id ?? "", filters.length ? { ...run, filters } : run, !!ranking);
  // The reply of the list names the ranking dimension. It stays known while the list loads again.
  const chart = list.result?.chart;
  const [known, setKnown] = useState<{ dimension: string; first: string }>();
  const column = chart?.dimension ? (chart.data?.columns.indexOf(chart.dimension) ?? -1) : -1;
  const top = chart?.data?.rows.map((r) => r[column] ?? null).find((x) => x !== null);
  if (!known && chart?.dimension && top !== undefined) setKnown({ dimension: chart.dimension, first: String(top) });

  const values = useQuery({
    queryKey: ["values", area, known?.dimension],
    queryFn: () => api.values(area, known?.dimension ?? ""),
    enabled: !!known,
    retry: false,
  });
  const filterValues = useQuery({
    queryKey: ["values", area, filterBy],
    queryFn: () => api.values(area, filterBy ?? ""),
    enabled: !!filterBy,
    retry: false,
  });
  const value = picked || (known?.first ?? "");
  const detail = useBlock(
    ranking?.detail_view_id ?? "",
    { ...run, filters: [{ dimension: known?.dimension ?? "", value }, ...filters] },
    !!ranking && !!known,
  );
  if (!ranking) return undefined;

  // Without the list of all values: those of the ranking.
  const rows = chart?.data?.rows.flatMap((r, i) => (chart.data && r[column] != null ? [{ value: String(r[column]), label: cellText(chart.data, i, column) }] : []));
  const offered = values.data?.values ?? rows ?? [];
  const choices: Choice[] = [];
  if (known)
    choices.push({
      label: ranking.label,
      value,
      set: pick,
      options: offered.some((o) => o.value === value) ? offered : [{ value, label: value }, ...offered],
    });
  if (ranking.filter_label && filterValues.data?.values?.length)
    choices.push({ label: ranking.filter_label, value: filter, set: setFilter, options: [{ value: "", label: "All" }, ...filterValues.data.values] });
  return { label: ranking.label, list, ...(known ? { detail } : {}), choices };
}

type Props = { area: string; areaChoice: Choice; home: Schemas["HomeReply"]; period: number; setPeriod: (days: number) => void };

function Sections({ area, areaChoice, home, period, setPeriod }: Props) {
  const { main, kpis = [], focus, ranking } = home.sections;
  // The periods of the reply are those that a run takes.
  const run = { period_days: period } as Schemas["ViewRun"];
  const mainSlot = useBlock(main?.view_id ?? "", run, !!main);
  const focusSlot = useBlock(focus?.view_id ?? "", run, !!focus);
  const cards = useBlocks(kpis.map((k) => k.view_id), run);
  const ranked = useRanking(area, ranking, run);
  const boards = useQuery({ queryKey: ["boards"], queryFn: api.boards, retry: false, enabled: features.boards });
  return (
    <HomePage
      dateText={home.date_text}
      clientName={home.client_name ?? ""}
      areaLabel={home.area_label}
      area={areaChoice}
      periods={home.periods}
      period={period}
      setPeriod={setPeriod}
      {...(main ? { main: { ...mainSlot, splitLabel: main.split_label ?? "" } } : {})}
      kpis={cards}
      {...(focus ? { focus: focusSlot } : {})}
      {...(ranked ? { ranking: ranked } : {})}
      {...(boards.data ? { boards: boards.data.boards } : {})}
      watch={features.watch && <WatchPage />}
      ask={askNew}
      openAsk={() => {
        go("ask");
      }}
      openBoard={(id) => {
        go("board", id);
      }}
      openBoards={() => {
        go("boards");
      }}
    />
  );
}
