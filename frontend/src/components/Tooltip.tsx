import { useId, type ReactNode } from "react";

type TooltipProps = {
  content: string;
  /** Render the trigger; pass the id to its aria-describedby so the hint is read out. */
  children: (describedBy: string) => ReactNode;
};

/** A short hint shown on hover or keyboard focus (also for disabled buttons). */
export function Tooltip({ content, children }: TooltipProps) {
  const id = useId();
  return (
    <span className="group relative inline-flex">
      {children(id)}
      <span
        id={id}
        role="tooltip"
        className="pointer-events-none invisible absolute bottom-full left-1/2 z-10 mb-2 w-max max-w-64 -translate-x-1/2 rounded-card bg-text px-2.5 py-1.5 text-xs text-white opacity-0 transition-opacity duration-150 group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100"
      >
        {content}
      </span>
    </span>
  );
}
