import { useId, type ReactNode } from "react";

export type FieldControl = {
  id: string;
  /** Pass to the control: help and error text are read out with it. */
  describedBy: string | undefined;
  invalid: boolean;
};

type FormFieldProps = {
  label: string;
  required?: boolean;
  help?: ReactNode;
  error?: string | null | undefined;
  className?: string;
  children: (control: FieldControl) => ReactNode;
};

/** Label, control, help text and an inline error that is announced to screen readers. */
export function FormField({ label, required = false, help, error, className = "", children }: FormFieldProps) {
  const id = useId();
  const helpId = `${id}-help`;
  const errorId = `${id}-error`;
  const hasError = error !== undefined && error !== null && error !== "";
  const describedBy =
    [help !== undefined ? helpId : null, hasError ? errorId : null].filter(Boolean).join(" ") || undefined;

  return (
    <div className={`flex flex-col gap-1.5 ${className}`}>
      <label htmlFor={id} className="text-sm font-medium text-text-2">
        {label}
        {required && (
          <span className="text-err" aria-hidden="true">
            {" "}
            *
          </span>
        )}
        {required && <span className="sr-only"> (required)</span>}
      </label>
      {children({ id, describedBy, invalid: hasError })}
      {help !== undefined && (
        <p id={helpId} className="text-xs text-muted">
          {help}
        </p>
      )}
      <p id={errorId} aria-live="polite" className="text-sm text-err empty:hidden">
        {hasError ? error : ""}
      </p>
    </div>
  );
}
