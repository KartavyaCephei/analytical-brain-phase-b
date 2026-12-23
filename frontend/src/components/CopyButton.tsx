import { Check, Copy } from "lucide-react";
import { useEffect, useState } from "react";

type CopyButtonProps = { text: string; label: string };

/** Copies text to the clipboard and confirms with "Copied" for two seconds. */
export function CopyButton({ text, label }: CopyButtonProps) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => {
      setCopied(false);
    }, 2000);
    return () => {
      window.clearTimeout(timer);
    };
  }, [copied]);

  const Icon = copied ? Check : Copy;
  return (
    <button
      type="button"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard.writeText(text).then(() => {
          setCopied(true);
        });
      }}
      className="inline-flex h-8 items-center gap-1.5 rounded-card border border-border-strong bg-surface px-2.5 text-xs font-medium text-text-2 transition-colors duration-150 hover:bg-hover"
    >
      <Icon aria-hidden="true" className={`size-3.5 ${copied ? "text-ok" : ""}`} strokeWidth={1.75} />
      <span aria-live="polite">{copied ? "Copied" : "Copy"}</span>
    </button>
  );
}
