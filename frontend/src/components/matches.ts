/** True when every typed word appears somewhere in the item's words. */
export function matches(query: string, ...texts: (string | null | undefined)[]): boolean {
  const haystack = texts.join(" ").toLowerCase();
  return query.toLowerCase().split(/\s+/).every((word) => haystack.includes(word));
}
