/**
 * Backend-for-frontend proxy: the browser only talks to this origin, so session cookies stay
 * first-party and httpOnly. Only /api/v1/* is forwarded, with an explicit header allowlist.
 */
import type { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

const FORWARD_REQUEST_HEADERS = [
  "accept",
  "content-type",
  "cookie",
  "x-csrf-token",
  "x-request-id",
  "user-agent",
  "last-event-id", // SSE resume
  // Client IP for the API's per-IP rate limits. Only meaningful when the edge proxy in front of
  // this app overwrites it; the API trusts it only from this app (uvicorn --forwarded-allow-ips).
  "x-forwarded-for",
];
const DROP_RESPONSE_HEADERS = new Set(["content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"]);

type Context = { params: Promise<{ path: string[] }> };

export function buildTargetUrl(segments: string[], search: string, apiBase: string): URL | null {
  if (segments.length === 0 || segments.some((s) => s === "" || s === "." || s === "..")) return null;
  const target = new URL(`/api/${segments.map(encodeURIComponent).join("/")}${search}`, apiBase);
  return target.pathname.startsWith("/api/v1/") ? target : null;
}

async function proxy(request: NextRequest, context: Context): Promise<Response> {
  const { path } = await context.params;
  const apiBase = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
  const target = buildTargetUrl(path, request.nextUrl.search, apiBase);
  if (!target) return new Response(null, { status: 404 });

  const headers = new Headers();
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const hasBody = !["GET", "HEAD"].includes(request.method);

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? await request.arrayBuffer() : undefined,
      redirect: "manual",
      cache: "no-store",
      signal: request.signal, // a closed browser tab also closes the upstream (SSE) request
    });
  } catch {
    return Response.json(
      { type: "about:blank", title: "API unavailable", status: 502, code: "API_UNAVAILABLE" },
      { status: 502, headers: { "content-type": "application/problem+json" } },
    );
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, key) => {
    if (!DROP_RESPONSE_HEADERS.has(key)) responseHeaders.set(key, value);
  });
  for (const cookie of upstream.headers.getSetCookie()) responseHeaders.append("set-cookie", cookie);
  const body = upstream.status === 204 || upstream.status === 304 ? null : upstream.body;
  return new Response(body, { status: upstream.status, headers: responseHeaders });
}

export { proxy as DELETE, proxy as GET, proxy as PATCH, proxy as POST, proxy as PUT };
