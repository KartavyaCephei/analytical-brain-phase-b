import { Search } from "lucide-react";
import { inputClass } from "./inputStyles";

/** The search box above a long list, with "3 of 40" while something is typed. */
export function ListSearch({ label, value, onChange, shown, total }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  shown: number;
  total: number;
}) {
  return (
    <div className="flex flex-col gap-1">
      <div className="relative max-w-sm">
        <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted" strokeWidth={1.75} />
        <input
          type="search"
          aria-label={label}
          placeholder={`${label}…`}
          autoComplete="off"
          value={value}
          className={`${inputClass} rounded-xl border-border-strong pl-9 shadow-sm`}
          onChange={(e) => {
            onChange(e.target.value);
          }}
        />
      </div>
      {value.trim() !== "" && (
        <p role="status" className="text-xs text-muted tabular-nums">
          {shown === 0 ? `Nothing matches “${value.trim()}”.` : `${String(shown)} of ${String(total)}`}
        </p>
      )}
    </div>
  );
}
