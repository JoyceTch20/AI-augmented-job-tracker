import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export const CSRF_COOKIE = "cp_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export type Me = components["schemas"]["MeOut"];
export type Approval = components["schemas"]["ApprovalOut"];
export type Policy = components["schemas"]["PolicyOut"];
export type PolicyMode = components["schemas"]["PolicyMode"];
export type AuditEntry = components["schemas"]["AuditOut"];
export type Run = components["schemas"]["RunOut"];
export type RunStatus = components["schemas"]["RunStatus"];
export type UserSession = components["schemas"]["SessionOut"];

/** RFC 9457 problem returned by the API for every error. */
export type Problem = { status: number; title: string; code: string; detail?: string };

export function readCookie(name: string, cookies: string = typeof document === "undefined" ? "" : document.cookie) {
  for (const part of cookies.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return undefined;
}

/** Echo the CSRF cookie in a header on unsafe requests (synchronizer token checked by the API). */
export const csrfMiddleware: Middleware = {
  onRequest({ request }) {
    if (UNSAFE_METHODS.has(request.method)) {
      const token = readCookie(CSRF_COOKIE);
      if (token) request.headers.set(CSRF_HEADER, token);
    }
    return request;
  },
};

export class ApiError extends Error {
  constructor(readonly problem: Problem) {
    super(problem.detail || problem.title);
  }
}

const baseUrl = typeof window === "undefined" ? "http://localhost" : window.location.origin;

/** All calls go to same-origin /api/v1/*, proxied by the Next.js BFF to the FastAPI backend. */
export const api = createClient<paths>({ baseUrl, credentials: "same-origin" });
api.use(csrfMiddleware);

export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || !result.response.ok) {
    const p = (result.error ?? {}) as Partial<Problem>;
    throw new ApiError({
      status: result.response.status,
      title: p.title ?? result.response.statusText,
      code: p.code ?? `HTTP_${result.response.status}`,
      detail: p.detail,
    });
  }
  return result.data as T;
}
