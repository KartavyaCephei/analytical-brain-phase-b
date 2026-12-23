/**
 * Where to go after signing in: only an address on this site (a path starting with one
 * "/"), never another site or the sign-in page itself. Anything else opens onboarding.
 */
export function safeNextPath(raw: string | null): string {
  if (raw === null || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\")) return "/";
  let url: URL;
  try {
    url = new URL(raw, window.location.origin);
  } catch {
    return "/";
  }
  // Browsers drop tabs and newlines, so "/\t/evil.example" would become "//evil.example".
  if (url.origin !== window.location.origin) return "/";
  if (url.pathname === "/sign-in" || url.pathname.startsWith("/invite")) return "/";
  return `${url.pathname}${url.search}${url.hash}`;
}

/** The sign-in page address that comes back to `path` (pathname + search) afterwards. */
export function signInPath(path: string): string {
  return path === "/" ? "/sign-in" : `/sign-in?next=${encodeURIComponent(path)}`;
}
