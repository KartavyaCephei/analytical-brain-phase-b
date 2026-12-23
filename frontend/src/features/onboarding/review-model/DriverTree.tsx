import { percent } from "./charts/driverSummary";
import { formatPct } from "./format";

type Branch = { key: string; label: string; kind: "part" | "factor" | "outside"; share: number | null };

type DriverTreeProps = {
  metric: string;
  parts: readonly string[];
  factors: readonly { name: string; share: number }[];
  outside: readonly string[];
};

const ROW = 30;
const ROOT_W = 168;
const LEAF_X = 330;
const DELAYS = ["delay-1", "delay-2", "delay-3", "delay-4", "delay-5", "delay-6", "delay-7", "delay-8"] as const;

function clip(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/**
 * What drives a number, as a branching structure: the metric at the root, then what
 * it is made of (graphite), what usually explains it (bronze, thicker = bigger share)
 * and outside factors (dashed). Branches grow in one after another. Decorative: the
 * lines beside it say the same in words.
 */
export function DriverTree({ metric, parts, factors, outside }: DriverTreeProps) {
  const branches: Branch[] = [
    ...parts.map((p) => ({ key: `p-${p}`, label: p, kind: "part" as const, share: null })),
    ...factors.map((f) => ({ key: `f-${f.name}`, label: f.name, kind: "factor" as const, share: f.share })),
    ...outside.map((o) => ({ key: `o-${o}`, label: o, kind: "outside" as const, share: null })),
  ];
  if (branches.length === 0) return null;

  const height = Math.max(branches.length * ROW + 12, 72);
  const rootY = height / 2;
  const maxShare = Math.max(...factors.map((f) => f.share), 0.0001);

  return (
    <svg aria-hidden="true" focusable="false" viewBox={`0 0 560 ${String(height)}`} className="block h-auto w-full">
      {/* Root: the metric */}
      <g className="animate-rise">
        <rect x={1} y={rootY - 17} width={ROOT_W} height={34} rx={5} className="fill-brand" />
        <text x={14} y={rootY + 4} className="fill-surface text-[12px] font-medium">
          {clip(metric, 22)}
        </text>
      </g>
      {branches.map((b, i) => {
        const y = 6 + i * ROW + ROW / 2;
        const midX = (ROOT_W + LEAF_X) / 2;
        const d = `M ${String(ROOT_W)} ${String(rootY)} C ${String(midX)} ${String(rootY)}, ${String(midX)} ${String(y)}, ${String(LEAF_X - 10)} ${String(y)}`;
        const weight = b.kind === "factor" && b.share !== null ? 1 + (b.share / maxShare) * 4 : 1.25;
        const stroke = b.kind === "factor" ? "stroke-terracotta" : b.kind === "part" ? "stroke-brand" : "stroke-faint";
        const delay = DELAYS[i % DELAYS.length] ?? "";
        return (
          <g key={b.key}>
            <path
              d={d}
              pathLength={1}
              fill="none"
              strokeWidth={weight}
              strokeLinecap="round"
              className={`${stroke} draw-in ${delay} ${b.kind === "outside" ? "opacity-70" : ""}`}
            />
            <g className={`animate-fade ${delay}`}>
              <circle
                cx={LEAF_X - 4}
                cy={y}
                r={4}
                className={b.kind === "factor" ? "fill-terracotta" : b.kind === "part" ? "fill-brand" : "fill-surface stroke-faint"}
                strokeDasharray={b.kind === "outside" ? "2 2" : undefined}
              />
              <text x={LEAF_X + 8} y={y + 4} className="fill-text text-[12px]">
                {clip(b.label, 26)}
              </text>
              {b.share !== null && (
                <text x={552} y={y + 4} textAnchor="end" className="fill-muted text-[11px] tabular-nums">
                  {formatPct(percent(b.share))}
                </text>
              )}
            </g>
          </g>
        );
      })}
    </svg>
  );
}
