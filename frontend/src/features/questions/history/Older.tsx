import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { errorText } from "../../../api/errors";
import { addOlder, fetchOlder } from "../ask/chats";

/** Above the first question of an old chat: the next 10 older ones come when it is scrolled into view (CNV-6). */
export function Older({ id, before }: { id: string; before: number }) {
  const place = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<{ busy: boolean; problem: string }>({ busy: false, problem: "" });
  const running = useRef(false);
  const load = async () => {
    if (running.current) return;
    running.current = true;
    setState({ busy: true, problem: "" });
    try {
      const page = await fetchOlder(id, before);
      // Keep the reading position: the distance to the end of the page stays the same.
      const root = document.documentElement;
      const toEnd = root.scrollHeight - window.scrollY;
      flushSync(() => {
        addOlder(id, before, page);
      });
      window.scrollTo(0, root.scrollHeight - toEnd);
    } catch (error) {
      setState({ busy: false, problem: errorText(error) });
      running.current = false;
    }
  };
  const latest = useRef(load);
  useEffect(() => {
    latest.current = load;
  });
  useEffect(() => {
    const el = place.current;
    if (!el) return;
    const watch = new IntersectionObserver((seen) => {
      if (seen.some((s) => s.isIntersecting)) void latest.current();
    });
    watch.observe(el);
    return () => {
      watch.disconnect();
    };
  }, []);
  return (
    <div ref={place} className="noprint mb-6 flex flex-col items-center gap-2">
      {state.problem && (
        <p role="alert" className="sub">
          {state.problem}
        </p>
      )}
      <button type="button" className="btn text-xs" disabled={state.busy} onClick={() => void load()}>
        {state.busy ? "Loading older questions…" : "Show older questions"}
      </button>
    </div>
  );
}
