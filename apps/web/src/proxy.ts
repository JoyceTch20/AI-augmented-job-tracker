import { NextResponse, type NextRequest } from "next/server";

import { authRedirect, SESSION_COOKIE } from "@/lib/auth-paths";

/** Redirect before rendering: signed-out visitors never see app pages flash, and vice versa. */
export function proxy(request: NextRequest) {
  const target = authRedirect(request.nextUrl.pathname, request.cookies.has(SESSION_COOKIE));
  return target ? NextResponse.redirect(new URL(target, request.url)) : NextResponse.next();
}

export const config = {
  // Pages only: never the /api proxy (no body buffering, no interference with OAuth callbacks).
  matcher: ["/dashboard/:path*", "/approvals/:path*", "/settings/:path*", "/runs/:path*", "/login", "/register"],
};
