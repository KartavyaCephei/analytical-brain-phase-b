/** The product wordmark: a serif name with a terracotta full stop, and a small caps line under it. */
export function Wordmark({ tone = "ink" }: { tone?: "ink" | "page" }) {
  const name = tone === "ink" ? "text-ink-text" : "text-text";
  const line = tone === "ink" ? "text-ink-muted" : "text-muted";
  return (
    <span className="flex flex-col">
      <span className={`font-serif text-[26px] leading-none tracking-[-0.01em] ${name}`}>
        Analytics<span className="text-terracotta">.</span>
      </span>
      <span className={`mt-2 text-[10px] font-semibold tracking-[0.22em] uppercase ${line}`}>Onboarding studio</span>
    </span>
  );
}
