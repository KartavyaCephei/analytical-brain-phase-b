import type { InputHTMLAttributes } from "react";
import type { FieldControl } from "./FormField";
import { borderFor, inputClass } from "./inputStyles";

type TextInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "id"> & { control: FieldControl };


export function TextInput({ control, className = "", ...rest }: TextInputProps) {
  return (
    <input
      id={control.id}
      aria-describedby={control.describedBy}
      aria-invalid={control.invalid || undefined}
      className={`${inputClass} ${borderFor(control.invalid)} ${className}`}
      {...rest}
    />
  );
}
