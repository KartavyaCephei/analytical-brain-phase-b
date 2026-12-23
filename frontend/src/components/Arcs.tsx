/**
 * Soft geometric arcs: the product's decoration (quarter and half circles in slate,
 * terracotta, olive and sand). Purely decorative and always aria-hidden. Each shape
 * unfolds from its own corner when the page opens.
 */

/** Right side of a dark feature panel (sign-in, "You're ready"). */
export function PanelArcs() {
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
      <span className="absolute -top-10 -right-10 size-72 origin-top-right animate-arc rounded-bl-full bg-slate/80" />
      <span className="absolute top-40 right-40 h-56 w-28 origin-right animate-arc rounded-l-full bg-sand/80 delay-2" />
      <span className="absolute right-0 bottom-0 h-64 w-52 origin-bottom-right animate-arc rounded-tl-full bg-terracotta delay-3" />
      <span className="absolute right-36 bottom-0 h-32 w-32 origin-bottom animate-arc rounded-t-full bg-olive/80 delay-4" />
      <span className="absolute top-24 right-16 size-64 animate-fade rounded-full border border-ink-text/15 delay-5" />
    </div>
  );
}
