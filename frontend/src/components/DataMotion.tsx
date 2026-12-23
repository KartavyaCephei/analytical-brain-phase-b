import { useContext, useEffect, useRef } from "react";
import { MotionPaused } from "./motion";

const threads = Array.from({ length: 29 }, (_, i) => i - 14);
const rotate = (degrees: number) => `rotate(${String(degrees)})`;

function thread(offset: number, phase: number, landscape: boolean) {
  const y = 100 + offset * 5;
  const a = phase + offset * .15;
  const crest = Math.sin(a);
  if (landscape) {
    const h = 97 + offset * 3.25;
    return ["M0", h, "Q70", 57 + crest * 33, "150", h, "T300", h,
      "C370", h, 390, 35 + crest * 40, 464, 54 + offset * 2, "S560", h, 640, h].join(" ");
  }
  return ["M0", y, "C110", y, 128, 100 + 120 * crest, 250, 100 - offset * 3,
    "C360", 100 - offset * 3, 397, 100 + 110 * Math.cos(a), 510, 100 + offset * 3.6, "H640"].join(" ");
}

/** The weave's phase is decorative and independent of the server's progress. */
function Weave({ landscape }: { landscape: boolean }) {
  const group = useRef<SVGGElement>(null);
  const paused = useContext(MotionPaused);
  const phase = useRef(3.8);
  useEffect(() => {
    const node = group.current;
    if (!node || paused || typeof window.matchMedia !== "function" || typeof IntersectionObserver !== "function") return;
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const lines = Array.from(node.querySelectorAll("path"));
    let visible = true;
    let previous = 0;
    let frame = 0;
    const draw = (time: number) => {
      if (time - previous >= 32) {
        phase.current += Math.min(60, time - previous) * .00068;
        previous = time;
        lines.forEach((line, i) => { line.setAttribute("d", thread(i - 14, phase.current, landscape)); });
      }
      frame = requestAnimationFrame(draw);
    };
    const sync = () => {
      cancelAnimationFrame(frame);
      if (visible && !media.matches) frame = requestAnimationFrame(draw);
    };
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry?.isIntersecting === true;
      sync();
    });
    observer.observe(node);
    media.addEventListener("change", sync);
    return () => {
      observer.disconnect();
      media.removeEventListener("change", sync);
      cancelAnimationFrame(frame);
    };
  }, [paused, landscape]);
  return (
    <g ref={group}>
      {threads.map((i) => (
        <path key={i} d={thread(i, 3.8, landscape)} strokeWidth={i === 0 ? 3 : 1} strokeOpacity={i === 0 ? 1 : .42} />
      ))}
    </g>
  );
}

function Tables() {
  return (
    <g>
      <path d="M45 135H600M45 162H600" strokeDasharray="3 8" opacity=".4" />
      {[0, 1, 2].map((i) => (
        <g key={i} transform={`translate(${String(35 + i * 174)} ${String(80 - i * 12)}) skewY(-12)`}>
          <g data-loop="" className={i === 1 ? "animate-float [animation-direction:alternate-reverse]" : "animate-float"}>
            {[16, 8, 0].map((d) => (
              <rect key={d} x={d} y={d} width="140" height="96" rx="5" className="fill-page" strokeOpacity={d ? .5 : 1} />
            ))}
            <path d="M0 22H140V5Q140 0 135 0H5Q0 0 0 5Z" className="fill-brand-soft" />
            <path d="M0 47H140M0 71H140M35 22V96M88 22V96" opacity=".55" />
            <path d="M8 11H39" strokeWidth="4" strokeLinecap="round" />
            <rect x="36" y={i === 1 ? 48 : 23} width="51" height="22" fill="currentColor" opacity=".24" />
          </g>
        </g>
      ))}
    </g>
  );
}

export function Loom({ scene, signal, className }: { scene: string; signal: string | number; className: string }) {
  return (
    <div aria-hidden="true" data-motion="loom" data-scene={scene} className={className}>
      <svg className="size-full text-brand" viewBox="0 0 640 200" fill="none" stroke="currentColor">
        {scene === "choose-data" ? <g key={signal} className="animate-rise"><Tables /></g> : (
          <>
            <Weave landscape={scene === "ready"} />
            {scene === "working" ? (
              <g data-loop="" className="animate-scan">
                <path d="M20 10V190" strokeWidth="2" />
                <circle cx="20" cy="100" r="6" fill="currentColor" />
              </g>
            ) : scene === "ready" ? (
              <g data-loop="" className="animate-float">
                <circle cx="464" cy="43" r="23" strokeOpacity=".5" />
                <circle cx="464" cy="43" r="15" className="fill-brand-soft" />
              </g>
            ) : (
              <g data-loop="" className="animate-current" strokeDasharray="75 25">
                {Array.from({ length: 6 }, (_, i) => (
                  <line key={i} x1={524 + i * 21} x2={524 + i * 21} y1="48" y2="152" strokeDashoffset={i * 9} />
                ))}
              </g>
            )}
            <path key={signal} className="draw-in" pathLength="1" d="M0 100H640" opacity=".18" />
          </>
        )}
      </svg>
    </div>
  );
}

export type Reading = {
  value: string;
  label: string;
  state?: "aligned" | "apart" | "busy" | "idle";
  position?: number;
};

/** Decorative instrument. The number always comes from the screen, never a timer. */
export function Observatory({ scene, value, label, state, position = 0 }: Reading & { scene: string }) {
  const spread = state === "apart";
  const aligned = state === "aligned";
  return (
    <div data-motion="observatory" data-scene={scene} aria-hidden="true" className="@container relative aspect-square w-full text-brand">
      <svg viewBox="-180 -180 360 360" className="size-full motion-safe:animate-fade" fill="none">
        <g stroke="currentColor" strokeOpacity=".64">
          {Array.from({ length: 90 }, (_, i) => (
            <line key={i} x1="157" x2={i % 5 === 0 ? 165 : 160} transform={`rotate(${String(4 * i)})`} />
          ))}
        </g>
        <g key={state} className="motion-safe:animate-settle">
          <g data-loop="" className={state === "busy" ? "animate-orbit [animation-duration:10s]" : "animate-orbit"}>
            {Array.from({ length: 22 }, (_, i) => (
              <ellipse key={i} rx={spread ? 125 : 146} ry={aligned ? 111 + i * 1.5 : 66 + i * 1.3}
                stroke="currentColor" className="text-brand" strokeOpacity={i % 6 === 0 ? .8 : .34}
                transform={`rotate(${String(i * 8.18)}) translate(${String(spread ? 21 : 0)} 0)`} />
            ))}
          </g>
        </g>
        <g stroke="currentColor" strokeWidth="1.6" className="fill-page">
          {scene === "connect" && [0, 120, 240].map((angle) => (
            <g key={angle} transform={rotate(angle)}>
              <g transform={`translate(0 -133) ${rotate(-angle)}`}>
                <circle r="19" />
                <path d="M-9 -6V6A9 4 0 0 0 9 6V-6M-9 0A9 4 0 0 0 9 0" />
                <ellipse cy="-6" rx="9" ry="4" />
              </g>
            </g>
          ))}
          {scene === "check-understanding" && (
            <g data-loop="" className="animate-orbit [animation-direction:reverse] [animation-duration:23s]">
              {[0, 68, 190, 230].map((angle) => (
                <circle key={angle} transform={rotate(angle)} cx="121" r={angle === 0 ? 7 : 4} />
              ))}
            </g>
          )}
          {scene === "confirm-logic" && (
            <g transform="translate(0 -101)">
              <path d="M0 24V0L-49 -30M0 0L49 -30M0 0V-45" fill="none" strokeWidth="5" className="stroke-page" />
              <path data-loop="" className="animate-current" d="M0 24V0L-49 -30M0 0L49 -30M0 0V-45" fill="none" strokeDasharray="7 3" />
              <circle r="8" fill="currentColor" /><circle cx="-49" cy="-30" r="6" /><circle cx="49" cy="-30" r="6" /><circle cy="-45" r="6" />
            </g>
          )}
          {scene === "check-numbers" && (
            <g transform="translate(0 67)" fill="none" strokeWidth="3">
              <g data-loop="" className="animate-tide">
                <path d="M-72 0Q-36 -46 0 0T72 0" />
                <path d="M-72 0Q-36 -46 0 0T72 0" transform={aligned ? "scale(1 1)" : spread ? "scale(1 -1)" : "scale(1 -.55)"} strokeDasharray="5 4" />
              </g>
            </g>
          )}
        </g>
        <g className="motion-safe:transition-transform motion-safe:duration-700"
          transform={`rotate(${String(aligned ? -90 : 128 + position * 360)})`}>
          <circle cx="146" cy="0" r="6" fill="currentColor" />
        </g>
      </svg>
      <div key={value + label} className="absolute inset-0 flex animate-rise flex-col items-center justify-center text-center">
        <span className="text-[clamp(11px,7cqw,18px)] font-medium tracking-tight tabular-nums">{value}</span>
        <span className="text-xs text-muted @max-[160px]:hidden">{label}</span>
      </div>
    </div>
  );
}

export function BuilderMotion({ metric, signal }: { metric: boolean; signal: number }) {
  const route = metric ? "M8 8C60 8 62 30 100 30H142M8 52C60 52 62 30 100 30M8 30H100" :
    "M8 30H64Q74 30 74 20V18Q74 8 84 8H142M62 30Q74 30 74 42Q74 52 84 52H142";
  return (
    <svg aria-hidden="true" data-scene={metric ? "metric" : "rule"} viewBox="0 0 150 60"
      className="h-12 w-28 shrink-0 text-brand max-sm:hidden" fill="none" stroke="currentColor" strokeWidth="1.7">
      <path d={route} opacity=".28" />
      <path key={signal} data-loop="" className="animate-current" d={route} strokeDasharray="14 11" />
      {(metric ? [8, 30, 52] : [30]).map((y) => <circle key={y} cx="8" cy={y} r="5" className="fill-page" />)}
      {metric ? <circle cx="142" cy="30" r="7" fill="currentColor" /> : (
        <>
          <path d="M60 30L74 16L88 30L74 44Z" className="fill-brand-soft" />
          <circle cx="142" cy="8" r="5" fill="currentColor" /><circle cx="142" cy="52" r="5" />
        </>
      )}
    </svg>
  );
}
