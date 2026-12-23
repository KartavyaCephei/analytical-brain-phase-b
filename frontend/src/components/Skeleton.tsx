export function Skeleton({ className = "" }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={`animate-shimmer rounded-card bg-linear-to-r from-hover via-surface to-hover bg-size-[200%_100%] ${className}`}
    />
  );
}
