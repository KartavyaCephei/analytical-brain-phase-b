/** Shared look of text inputs and selects (design tokens only). */
export const inputClass =
  "h-11 w-full rounded-xl border bg-surface px-3.5 text-sm text-text placeholder:text-faint transition-colors duration-150 hover:border-text-2/40 focus:border-brand focus:outline-none focus-visible:outline-2 focus-visible:outline-brand disabled:bg-subtle disabled:text-muted";

export function borderFor(invalid: boolean): string {
  return invalid ? "border-err" : "border-border-strong";
}
