export function Select({ options, value, set, label }: { options: string[]; value: string; set: (s: string) => void; label: string }) {
  return (
    <select
      aria-label={label}
      className="max-w-full"
      value={value}
      onChange={(e) => {
        set(e.target.value);
      }}
    >
      {options.map((x) => (
        <option key={x}>{x}</option>
      ))}
    </select>
  );
}

/** Two or more choices beside each other. */
export function Seg({ options, value, set, label }: { options: string[]; value: number; set: (n: number) => void; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map((x, i) => (
        <button
          key={x}
          type="button"
          aria-pressed={value === i}
          className={value === i ? "chosen" : ""}
          onClick={() => {
            set(i);
          }}
        >
          {x}
        </button>
      ))}
    </div>
  );
}
