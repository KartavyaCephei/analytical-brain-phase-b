export type Confidence = "high" | "medium" | "low";

const BADGES: Record<Confidence, { label: string; tone: string }> = {
  high: { label: "High confidence", tone: "border-ok-border text-ok" },
  medium: { label: "Medium confidence", tone: "border-warn-border text-warn" },
  low: { label: "Low confidence", tone: "border-border-strong text-muted" },
};

/** Spec 5.1: High (green), Medium (amber), Low (grey) outline. Never a raw number. */
export function ConfidenceBadge({ confidence }: { confidence: Confidence }) {
  const { label, tone } = BADGES[confidence];
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full border bg-surface px-2 py-0.5 text-xs font-medium ${tone}`}>
      {label}
    </span>
  );
}
