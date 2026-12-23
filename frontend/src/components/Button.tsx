import type { LucideIcon } from "lucide-react";
import type { ButtonHTMLAttributes } from "react";
import { Spinner } from "./Spinner";

type Variant = "primary" | "secondary" | "ghost";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  /** Shows a spinner, disables the button and replaces the label (e.g. "Saving…"). */
  loading?: boolean;
  loadingLabel?: string;
  icon?: LucideIcon;
  iconAfter?: LucideIcon;
};

const VARIANTS: Record<Variant, string> = {
  primary:
    "bg-brand text-surface shadow-card hover:bg-brand-hover hover:shadow-lift active:bg-brand-hover disabled:bg-brand/35 disabled:shadow-none",
  secondary:
    "border border-border-strong bg-surface text-text-2 hover:border-text-2/40 hover:bg-subtle active:bg-hover disabled:text-faint disabled:hover:border-border-strong disabled:hover:bg-surface",
  ghost: "text-brand-text hover:bg-brand-soft active:bg-brand-soft disabled:text-faint",
};

export function Button({
  variant = "primary",
  loading = false,
  loadingLabel,
  icon: Icon,
  iconAfter: IconAfter,
  disabled,
  children,
  className = "",
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled === true || loading}
      aria-busy={loading || undefined}
      className={`group/button inline-flex h-10 items-center justify-center gap-2 rounded-full px-5 text-sm font-medium whitespace-nowrap transition-[background-color,border-color,color,transform] duration-150 enabled:active:scale-[0.98] disabled:cursor-not-allowed ${VARIANTS[variant]} ${className}`}
      {...rest}
    >
      {loading ? (
        <Spinner />
      ) : (
        Icon !== undefined && <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
      )}
      {loading && loadingLabel !== undefined ? loadingLabel : children}
      {!loading && IconAfter !== undefined && (
        <IconAfter
          aria-hidden="true"
          className="size-4 transition-transform duration-200 group-enabled/button:group-hover/button:translate-x-0.5"
          strokeWidth={1.75}
        />
      )}
    </button>
  );
}
