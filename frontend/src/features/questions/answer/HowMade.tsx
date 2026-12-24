import type { Card } from "./types";

/** "How this was calculated" (ASK-110, case 17). `how_made.definitions` holds internal keys and is not read here. */
export function HowMade({ card }: { card: Card }) {
  const how = card.how_made;
  const lists: { title: string; items: string[] }[] = [
    { title: "Business rules", items: card.rules ?? [] },
    { title: "Filters", items: how?.filters_applied ?? [] },
    { title: "Dates", items: how?.date_ranges ?? [] },
  ];
  const shown = lists.filter((l) => l.items.length > 0);
  const definitions = card.definitions ?? [];
  if (shown.length === 0 && definitions.length === 0) return null;
  return (
    <details className="sub min-w-0 flex-1 basis-full" open={(card.rules?.length ?? 0) > 0}>
      <summary className="font-medium">How this was calculated</summary>
      <div className="mt-3 space-y-3">
        {definitions.length > 0 && (
          <section>
            <h3>Definitions</h3>
            <dl className="mt-1 space-y-1">
              {definitions.map((d) => (
                <div key={d.name}>
                  <dt className="inline font-medium text-text">{d.name}: </dt>
                  <dd className="inline">{d.text}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}
        {shown.map((l) => (
          <section key={l.title}>
            <h3>{l.title}</h3>
            <ul className="mt-1 list-disc space-y-1 pl-5">
              {l.items.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </details>
  );
}
