import { useCallback, useMemo } from "react";
import { treemapOption } from "./builders";
import { Chart } from "./Chart";
import type { Visual, VisualData } from "./data";
import { DataTable } from "./DataTable";
import { Legend } from "./Line";
import { treemapModel } from "./model";
import type { Palette } from "./options";

/** Parts of a whole as areas. The list below has every value, so no mouse is needed. */
export function Treemap({ visual, data }: { visual: Visual; data: VisualData }) {
  const tiles = useMemo(() => treemapModel(visual, data), [visual, data]);
  const option = useCallback((c: Palette) => (tiles ? treemapOption(tiles, c) : {}), [tiles]);
  if (!tiles) return <DataTable visual={visual} data={data} />;
  const items = tiles.map((t) => ({ name: t.name, text: t.text + " · " + t.share }));
  return (
    <>
      <Chart label={visual.title} option={option} />
      {items.length <= 6 ? (
        <Legend items={items} />
      ) : (
        <ul className="wrap mt-2 gap-x-5 text-xs">
          {items.map((item, i) => (
            <li key={i} className="row">
              {item.name}
              <b className="font-semibold">{item.text}</b>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
