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
export type Schemas = components["schemas"];

/** One invalid field, as the API reports it (`loc` is the path, e.g. ["body", "end_ym"]). */
export type FieldError = { loc: (string | number)[]; msg: string; type: string };

/** RFC 9457 problem returned by the API for every error. */
export type Problem = { status: number; title: string; code: string; detail?: string; errors?: FieldError[] };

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
      errors: p.errors,
    });
  }
  return result.data as T;
}

/**
 * For routes whose path is chosen at run time (per-kind fact routes) or with multipart bodies,
 * where the typed client cannot help: same CSRF and error handling, typed by the caller.
 */
export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers = new Headers({ accept: "application/json" });
  const token = readCookie(CSRF_COOKIE);
  if (token && UNSAFE_METHODS.has(method)) headers.set(CSRF_HEADER, token);
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers.set("content-type", "application/json");
    payload = JSON.stringify(body);
  }
  const response = await fetch(path, { method, headers, body: payload, credentials: "same-origin" });
  const data: unknown = response.status === 204 ? undefined : await response.json().catch(() => undefined);
  return unwrap<T>({ data: data as T, error: response.ok ? undefined : (data ?? {}), response });
}

/** Plain wording for the validation messages users can actually trigger from a form. */
export function friendlyMessage(e: FieldError): string {
  if (e.type === "string_pattern_mismatch") return "has the wrong format";
  if (e.type === "missing") return "is required";
  if (e.type === "string_too_short") return "cannot be empty";
  if (e.type === "url_parsing" || e.type === "url_scheme") return "must be a full web address (https://…)";
  if (e.type === "value_error" && e.msg.startsWith("Value error, ")) return e.msg.slice("Value error, ".length);
  return e.msg.charAt(0).toLowerCase() + e.msg.slice(1);
}

/**
 * A readable message for an error, with field details when the API gave them. `labels` maps
 * field names to what the form calls them.
 */
export function describeError(error: unknown, labels: Record<string, string> = {}): string {
  if (!(error instanceof ApiError)) return "Something went wrong. Please retry.";
  const fields = (error.problem.errors ?? []).map((e) => {
    const path = e.loc.filter((part) => part !== "body");
    const name = path.length > 0 ? String(path[0]) : "";
    const where = labels[name] ?? path.join(".");
    return where ? `${where} ${friendlyMessage(e)}` : friendlyMessage(e);
  });
  return fields.length === 0 ? error.message : `Please check: ${fields.join("; ")}.`;
}
