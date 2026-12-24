import { CircleAlert, CircleCheck } from "lucide-react";
import type { ReactNode } from "react";
import type { Tone } from "../charts/data";

/** Better or worse, said with an icon and words, not only with colour (UI-5). */
export function ToneText({ tone, children }: { tone: Tone | null | undefined; children: ReactNode }) {
  if (tone !== "better" && tone !== "worse") return <>{children}</>;
  const Icon = tone === "better" ? CircleCheck : CircleAlert;
  return (
    <span className={"inline-flex items-center gap-1 font-semibold " + (tone === "better" ? "text-ok" : "text-err")}>
      <Icon size={14} aria-hidden="true" />
      <span className="sr-only">{tone === "better" ? "Better:" : "Worse:"}</span>
      {children}
    </span>
  );
}
