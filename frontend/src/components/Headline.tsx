const DELAYS = ["", "delay-1", "delay-2", "delay-3", "delay-4", "delay-5", "delay-6"] as const;

type HeadlineProps = {
  text: string;
  /** h1 for page titles, h2 for section or panel headlines. */
  as?: "h1" | "h2";
  className?: string;
  /** "ink" on charcoal panels. */
  tone?: "page" | "ink";
};

/**
 * A bold headline whose words slide up one after another; the last word (of three or more) is set in
 * italic terracotta serif ("Set up your *analytics*"). The accessible name is the
 * plain text.
 */
export function Headline({ text, as: Tag = "h1", className = "", tone = "page" }: HeadlineProps) {
  const words = text.split(" ");
  const colour = tone === "ink" ? "text-ink-text" : "text-text";
  return (
    <Tag aria-label={text} className={`font-bold tracking-[-0.035em] text-balance ${colour} ${className}`}>
      {words.map((word, i) => {
        const last = i === words.length - 1 && words.length >= 3;
        return (
          <span key={`${String(i)}-${word}`}>
            <span className="inline-block overflow-hidden pb-[0.12em] align-bottom">
              <span
                className={`inline-block animate-word ${DELAYS[Math.min(i, DELAYS.length - 1)] ?? ""} ${
                  last ? "pr-[0.06em] font-serif font-normal tracking-[-0.01em] text-terracotta italic" : ""
                }`}
              >
                {word}
              </span>
            </span>
            {i < words.length - 1 ? " " : ""}
          </span>
        );
      })}
    </Tag>
  );
}
