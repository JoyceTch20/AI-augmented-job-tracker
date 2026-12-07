/**
 * Route protection rules shared by the server-side proxy and the client.
 *
 * The proxy only checks that a session cookie exists (an optimistic check, no API call); the
 * API still authenticates every request, so a forged or expired cookie gets nothing but a 401.
 */
export const SESSION_COOKIE = "cp_session";
export const DEFAULT_NEXT_PATH = "/dashboard";

const PROTECTED_PREFIXES = ["/dashboard", "/approvals", "/settings", "/runs"];
const GUEST_ONLY = ["/login", "/register"];
const SAFE_PATH = /^\/[A-Za-z0-9/_-]{0,200}$/;

/** Same-site absolute paths only, mirroring the API rule: never an open redirect. */
export function safeNextPath(raw: string | null | undefined): string {
  return raw && SAFE_PATH.test(raw) && !raw.includes("//") ? raw : DEFAULT_NEXT_PATH;
}

function matches(pathname: string, prefix: string) {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/** Where to send a page request, or null to let it through. */
export function authRedirect(pathname: string, hasSession: boolean): string | null {
  if (!hasSession && PROTECTED_PREFIXES.some((p) => matches(pathname, p))) {
    const next = safeNextPath(pathname);
    return next === DEFAULT_NEXT_PATH ? "/login" : `/login?next=${encodeURIComponent(next)}`;
  }
  if (hasSession && GUEST_ONLY.some((p) => matches(pathname, p))) return DEFAULT_NEXT_PATH;
  return null;
}
