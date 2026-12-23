import { Eye, EyeOff } from "lucide-react";
import { useState, type InputHTMLAttributes } from "react";
import type { FieldControl } from "./FormField";
import { borderFor, inputClass } from "./inputStyles";

type PasswordInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "type"> & {
  control: FieldControl;
};

export function PasswordInput({ control, disabled, ...rest }: PasswordInputProps) {
  const [visible, setVisible] = useState(false);
  const Icon = visible ? EyeOff : Eye;
  return (
    <div className="relative">
      <input
        id={control.id}
        type={visible ? "text" : "password"}
        aria-describedby={control.describedBy}
        aria-invalid={control.invalid || undefined}
        autoComplete="new-password"
        spellCheck={false}
        disabled={disabled}
        className={`${inputClass} ${borderFor(control.invalid)} pr-10`}
        {...rest}
      />
      <button
        type="button"
        onClick={() => {
          setVisible((v) => !v);
        }}
        disabled={disabled}
        aria-label={visible ? "Hide password" : "Show password"}
        className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-card text-muted transition-colors duration-150 hover:text-text"
      >
        <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
      </button>
    </div>
  );
}
