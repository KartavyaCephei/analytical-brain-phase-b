import { CopyButton } from "./CopyButton";

type CodeBlockProps = { code: string; title: string; copyLabel: string };

export function CodeBlock({ code, title, copyLabel }: CodeBlockProps) {
  return (
    <div className="overflow-hidden rounded-card border border-border bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border bg-subtle px-3 py-1.5">
        <span className="text-xs font-medium text-muted">{title}</span>
        <CopyButton text={code} label={copyLabel} />
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-text-2">
        <code>{code}</code>
      </pre>
    </div>
  );
}
