import { useCallback, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../../api/client";
import type { Extras } from "../../../api/later";
import { SlotBlock } from "../boards/BlockBody";
import { features } from "../shell/features";
import { useBlock } from "./useBlock";

type Item = Extras["blocks"][number];

function ExtraBlock({ item }: { item: Item }) {
  const slot = useBlock(item.view_id);
  return <SlotBlock title={item.title} slot={slot} />;
}

/** Closed; the block is run only when it is opened for the first time (Q-3). */
function Later({ item }: { item: Item }) {
  const [opened, open] = useState(false);
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open) open(true);
      }}
    >
      <summary className="font-medium">{item.title}</summary>
      {opened && <ExtraBlock item={item} />}
    </details>
  );
}

/** A list that fails or is empty shows nothing: the answer is not touched. */
function Blocks({ turnId, cardId }: { turnId: string; cardId: string }) {
  const { data } = useQuery({
    queryKey: ["extras", turnId, cardId],
    queryFn: () => api.extras(turnId, cardId),
    retry: false,
    staleTime: Infinity,
  });
  return data?.blocks.map((item) =>
    item.load === "now" ? <ExtraBlock key={item.view_id} item={item} /> : <Later key={item.view_id} item={item} />,
  );
}

/**
 * Extra blocks under a data answer (SAV-12). They are loaded when their place comes into view. Under an answer of an
 * old chat (`old`) only after a click, because opening an old chat runs no warehouse query (D-1, CNV-5).
 */
export function ExtraBlocks({ turnId, cardId, old = false }: { turnId: string; cardId: string; old?: boolean }) {
  const [seen, see] = useState(false);
  // A ref callback: it observes before the effects of the page run.
  const place = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const watch = new IntersectionObserver((entries) => {
      if (entries.some((x) => x.isIntersecting)) {
        see(true);
        watch.disconnect();
      }
    });
    watch.observe(el);
    return () => {
      watch.disconnect();
    };
  }, []);
  if (!features.views) return null;
  if (old && !seen)
    return (
      <button type="button" className="btn noprint" onClick={() => { see(true); }}>
        Show more about this
      </button>
    );
  return (
    <div ref={place} className={"noprint min-w-0 " + (seen ? "space-y-4" : "h-px")}>
      {seen && <Blocks turnId={turnId} cardId={cardId} />}
    </div>
  );
}
