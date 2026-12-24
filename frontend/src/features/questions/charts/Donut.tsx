import { useCallback } from "react";
import { Chart } from "./Chart";
import { cellText, rawNumber, seriesOf, type Visual, type VisualData } from "./data";
import { escapeHtml, tooltip, type Option, type Palette } from "./options";
import { Legend } from "./Line";

/** Shares of a whole. The share is the text of the server, never calculated here. */
export function Donut({ visual, data }: { visual: Visual; data: VisualData }) {
  const column = seriesOf(visual, data)[0]?.column ?? 1;
  const option = useCallback(
    (c: Palette): Option => ({
      tooltip: {
        ...tooltip(c),
        trigger: "item",
        formatter: ({ dataIndex: row }: { dataIndex: number }) =>
          escapeHtml(cellText(data, row, 0) + ": " + cellText(data, row, column)),
      },
      series: [
        {
          type: "pie",
          radius: ["48%", "78%"],
          itemStyle: { borderWidth: 3, borderColor: c.surface },
          label: { show: false },
          data: data.rows.map((_, row) => ({ name: cellText(data, row, 0), value: rawNumber(data, row, column) ?? 0 })),
        },
      ],
    }),
    [column, data],
  );
  return (
    <>
      <Chart label={visual.title} height={220} option={option} />
      <Legend
        items={data.rows.map((_, row) => ({
          name: cellText(data, row, 0),
          text: [cellText(data, row, column), data.share_text?.[row]].filter(Boolean).join(" · "),
        }))}
      />
    </>
  );
}
