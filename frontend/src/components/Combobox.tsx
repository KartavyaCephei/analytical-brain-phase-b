import { Check, ChevronDown, X } from "lucide-react";
import { useId, useRef, useState, type KeyboardEvent } from "react";
import type { FieldControl } from "./FormField";
import { borderFor } from "./inputStyles";

export type ComboboxOption = {
  value: string;
  /** Shown instead of the value (defaults to the value). */
  label?: string;
  /** Small grey text after the label, e.g. "3,360 rows". */
  detail?: string;
  disabled?: boolean;
  /** Why a disabled option can't be chosen (shown in the list and read out). */
  reason?: string;
};

type CommonProps = {
  /** From <FormField> when the combobox has a visible label. */
  control?: FieldControl;
  /** The accessible name when there is no visible label (also names the list). */
  label?: string;
  options: readonly ComboboxOption[];
  placeholder?: string;
  /** Values are still loading: the list says so. */
  loading?: boolean;
  /** Typed text that is not in the list can be used (default true). */
  allowFreeText?: boolean;
  invalid?: boolean;
  /** Extra ids for aria-describedby (e.g. a row's error). */
  describedBy?: string;
  className?: string;
  disabled?: boolean;
};

type SingleProps = CommonProps & { multiple?: false; value: string; onChange: (value: string) => void };
type MultiProps = CommonProps & { multiple: true; value: readonly string[]; onChange: (values: string[]) => void };

export type ComboboxProps = SingleProps | MultiProps;

function labelOf(options: readonly ComboboxOption[], value: string): string {
  return options.find((o) => o.value === value)?.label ?? value;
}

/**
 * A text box with a pick list (ARIA 1.2 combobox): arrows move through the list, Enter
 * picks, Esc closes the list. Free text can be typed when the list doesn't have the value.
 * With `multiple`, picked values show as chips; Backspace in the empty box removes the last.
 */
export function Combobox(props: ComboboxProps) {
  const { control, label, options, placeholder, loading = false, allowFreeText = true, invalid, describedBy, className = "", disabled = false } = props;
  const ownId = useId();
  const inputId = control?.id ?? `${ownId}-input`;
  const listId = `${ownId}-list`;
  const inputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  // Multi: the text being typed. Single without free text: the text while typing.
  const [query, setQuery] = useState<string | null>(null);
  // What was typed since the list opened: the list is narrowed to it.
  const [filterText, setFilterText] = useState<string | null>(null);

  const picked: readonly string[] = props.multiple === true ? props.value : [];
  const shownText = props.multiple === true ? (query ?? "") : (query ?? labelOf(options, props.value));
  const filter = (filterText ?? "").trim().toLowerCase();
  const visible = filter === "" ? options : options.filter((o) => (o.label ?? o.value).toLowerCase().includes(filter));
  const isInvalid = invalid === true || control?.invalid === true;
  const described = [control?.describedBy, describedBy].filter(Boolean).join(" ") || undefined;

  const close = () => {
    setOpen(false);
    setActive(-1);
    setFilterText(null);
  };

  // A pick list: opening it marks the text, so the first letter typed starts a new search.
  const reveal = () => {
    if (disabled) return;
    setOpen(true);
    if (!allowFreeText && props.multiple !== true) inputRef.current?.select();
  };

  const choose = (option: ComboboxOption) => {
    if (option.disabled === true) return;
    if (props.multiple === true) {
      const next = props.value.includes(option.value)
        ? props.value.filter((v) => v !== option.value)
        : [...props.value, option.value];
      props.onChange(next);
      setQuery(null);
      setFilterText(null);
      inputRef.current?.focus();
      return;
    }
    props.onChange(option.value);
    setQuery(null);
    close();
  };

  const addTyped = () => {
    const text = (query ?? "").trim();
    if (props.multiple !== true || text === "" || !allowFreeText) return;
    if (!props.value.includes(text)) props.onChange([...props.value, text]);
    setQuery(null);
    setFilterText(null);
  };

  const remove = (value: string) => {
    if (props.multiple !== true) return;
    props.onChange(props.value.filter((v) => v !== value));
    inputRef.current?.focus();
  };

  const move = (step: number) => {
    if (visible.length === 0) return;
    setActive((current) => {
      const start = current < 0 && step < 0 ? visible.length : current;
      return (start + step + visible.length) % visible.length;
    });
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    switch (event.key) {
      case "ArrowDown":
      case "ArrowUp": {
        event.preventDefault();
        if (!open) {
          setOpen(true);
          setActive(visible.length > 0 ? (event.key === "ArrowDown" ? 0 : visible.length - 1) : -1);
        } else {
          move(event.key === "ArrowDown" ? 1 : -1);
        }
        return;
      }
      case "Enter": {
        const option = open && active >= 0 ? visible[active] : undefined;
        if (option !== undefined) {
          event.preventDefault();
          choose(option);
        } else if (props.multiple === true && (query ?? "").trim() !== "") {
          event.preventDefault();
          addTyped();
        } else if (open) {
          event.preventDefault();
          close();
        }
        return;
      }
      case "Escape":
        if (open) {
          event.preventDefault();
          event.stopPropagation();
          close();
        }
        return;
      case "Backspace": {
        const last = picked[picked.length - 1];
        if (props.multiple === true && (query ?? "") === "" && last !== undefined) remove(last);
        return;
      }
      default:
        return;
    }
  };

  const onType = (text: string) => {
    setOpen(true);
    // In a pick list Enter takes the first match.
    setActive(allowFreeText ? -1 : 0);
    setFilterText(text);
    if (props.multiple !== true && allowFreeText) {
      props.onChange(text);
      setQuery(null);
      return;
    }
    setQuery(text);
  };

  const activeId = open && active >= 0 && active < visible.length ? `${ownId}-opt-${String(active)}` : undefined;
  const typed = (query ?? (props.multiple === true ? "" : props.value)).trim();

  return (
    <div className={`relative ${className}`}>
      <div
        className={`flex min-h-10 w-full flex-wrap items-center gap-1.5 rounded-xl border py-1 pr-9 pl-2 text-sm shadow-sm transition duration-150 focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15 ${disabled ? "cursor-not-allowed bg-hover text-faint" : "cursor-pointer bg-surface hover:border-border-strong"} ${borderFor(isInvalid)}`}
        onMouseDown={(event) => {
          if (event.target !== inputRef.current) {
            event.preventDefault();
            inputRef.current?.focus();
            reveal();
          }
        }}
      >
        {picked.map((value) => (
          <span
            key={value}
            className="inline-flex max-w-full items-center gap-1 rounded-card border border-border bg-subtle py-0.5 pr-1 pl-2 text-xs text-text"
          >
            <span className="truncate">{labelOf(options, value)}</span>
            <button
              type="button"
              aria-label={`Remove ${labelOf(options, value)}`}
              onClick={() => {
                remove(value);
              }}
              className="rounded p-0.5 text-muted hover:bg-hover hover:text-text focus-visible:outline-2 focus-visible:outline-brand"
            >
              <X aria-hidden="true" className="size-3" strokeWidth={2} />
            </button>
          </span>
        ))}
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          data-value={props.multiple === true ? undefined : props.value}
          disabled={disabled}
          role="combobox"
          aria-label={label}
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeId}
          aria-describedby={described}
          aria-invalid={isInvalid || undefined}
          autoComplete="off"
          value={shownText}
          placeholder={picked.length === 0 ? placeholder : undefined}
          onChange={(event) => {
            onType(event.target.value);
          }}
          onClick={reveal}
          onKeyDown={onKeyDown}
          onBlur={() => {
            close();
            if (props.multiple !== true) setQuery(null);
          }}
          className="h-8 min-w-[4rem] flex-1 cursor-pointer truncate bg-transparent px-1 text-text placeholder:text-faint focus:cursor-text focus:outline-none disabled:cursor-not-allowed disabled:text-faint"
        />
      </div>
      <ChevronDown
        aria-hidden="true"
        className={`pointer-events-none absolute top-3 right-3 size-4 transition-transform ${open ? "rotate-180 text-brand" : "text-muted"}`}
        strokeWidth={1.75}
      />
      <div
        hidden={!open}
        className="absolute z-20 mt-2 w-full min-w-[14rem] animate-rise overflow-hidden rounded-xl border border-border bg-surface shadow-xl"
      >
      <ul
        id={listId}
        role="listbox"
        aria-label={label}
        aria-labelledby={label === undefined ? inputId : undefined}
        aria-multiselectable={props.multiple === true || undefined}
        className="max-h-64 overflow-y-auto p-1.5"
      >
        {open && visible.map((option, index) => {
          const selected = props.multiple === true ? props.value.includes(option.value) : props.value === option.value;
          return (
            <li
              key={option.value}
              id={`${ownId}-opt-${String(index)}`}
              role="option"
              data-value={option.value}
              aria-selected={selected}
              aria-disabled={option.disabled === true || undefined}
              onMouseDown={(event) => {
                event.preventDefault();
              }}
              onClick={() => {
                choose(option);
              }}
              onMouseEnter={() => {
                setActive(index);
              }}
              className={`flex cursor-pointer items-start gap-2 rounded-lg px-2.5 py-2 text-sm ${index === active ? "bg-hover" : ""} ${selected ? "bg-brand-soft font-medium" : ""} ${option.disabled === true ? "cursor-not-allowed text-faint" : "text-text"}`}
            >
              <Check
                aria-hidden="true"
                className={`mt-0.5 size-4 shrink-0 text-brand ${selected ? "" : "invisible"}`}
                strokeWidth={2}
              />
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="flex items-baseline justify-between gap-3">
                  <span className="truncate">{option.label ?? option.value}</span>
                  {option.detail !== undefined && (
                    <span className="shrink-0 text-xs text-muted tabular-nums">{option.detail}</span>
                  )}
                </span>
                {option.disabled === true && option.reason !== undefined && (
                  <span className="text-xs text-muted">{option.reason}</span>
                )}
              </span>
            </li>
          );
        })}
      </ul>
        {filter !== "" && visible.length > 0 && (
          <p className="border-t border-border px-3 py-1.5 text-xs text-muted tabular-nums">{`${String(visible.length)} of ${String(options.length)}`}</p>
        )}
        {loading && <p className="px-3 py-2 text-sm text-muted">Loading values…</p>}
        {!loading && visible.length === 0 && (
          <p className="px-3 py-2 text-sm text-muted">
            {allowFreeText && typed !== ""
              ? props.multiple === true
                ? `No matching values. Press Enter to use “${typed}”.`
                : `No matching values. “${typed}” will be used as typed.`
              : "No matching values."}
          </p>
        )}
      </div>
    </div>
  );
}
