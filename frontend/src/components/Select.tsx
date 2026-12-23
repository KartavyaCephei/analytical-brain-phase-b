import { Combobox } from "./Combobox";
import type { FieldControl } from "./FormField";

export type SelectOption = { value: string; label: string; disabled?: boolean };

type SelectProps = {
  /** From <FormField>; otherwise give `id` (with a <label>) or `aria-label`. */
  control?: FieldControl;
  id?: string;
  "aria-label"?: string;
  "aria-describedby"?: string | undefined;
  "aria-invalid"?: boolean | undefined;
  options: readonly SelectOption[];
  placeholder?: string | undefined;
  value: string;
  onChange?: (event: { target: { value: string } }) => void;
  disabled?: boolean | undefined;
  className?: string;
};

/** A pick-one dropdown: typing narrows the choices, only a listed choice can be kept. */
export function Select({ control, id, options, placeholder, value, onChange, disabled, className = "", ...aria }: SelectProps) {
  const field = control ?? (id === undefined ? undefined : { id, describedBy: aria["aria-describedby"], invalid: aria["aria-invalid"] === true });
  return (
    <Combobox
      {...(field === undefined ? {} : { control: field })}
      {...(aria["aria-label"] === undefined ? {} : { label: aria["aria-label"] })}
      {...(placeholder === undefined ? {} : { placeholder })}
      {...(disabled === undefined ? {} : { disabled })}
      allowFreeText={false}
      className={className}
      options={options}
      value={value}
      onChange={(next) => {
        if (next !== value) onChange?.({ target: { value: next } });
      }}
    />
  );
}
