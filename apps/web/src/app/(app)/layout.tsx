"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, type ReactNode } from "react";

import { useInbox } from "@/components/inbox";
import { ReauthProvider } from "@/components/reauth";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/client";
import { useActivityStream, type StreamState } from "@/lib/api/events";
import { useLogout, useMe } from "@/lib/api/hooks";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/profile", label: "Profile" },
  { href: "/experience", label: "Background" },
  { href: "/documents", label: "Documents" },
  { href: "/jobs", label: "Jobs" },
  { href: "/pipeline", label: "Applications" },
  { href: "/applications", label: "CVs and letters" },
  { href: "/approvals", label: "Inbox" },
  { href: "/settings/permissions", label: "Permissions" },
  { href: "/settings/integrations", label: "Integrations & usage" },
  { href: "/settings/privacy", label: "Your data" },
  { href: "/settings/activity", label: "Activity log" },
  { href: "/settings/sessions", label: "Sessions" },
];

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <ReauthProvider>
      <Shell>{children}</Shell>
    </ReauthProvider>
  );
}

function Shell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const me = useMe();
  const inbox = useInbox();
  const logout = useLogout();
  const stream = useActivityStream();
  const unauthenticated = me.error instanceof ApiError && me.error.problem.status === 401;

  useEffect(() => {
    if (unauthenticated) router.replace("/login");
  }, [unauthenticated, router]);

  if (me.isPending || unauthenticated) {
    return <div className="p-8 text-sm text-slate-500">Loading…</div>;
  }
  if (me.isError) {
    return (
      <div role="alert" className="p-8 text-sm text-red-700">
        The service is unavailable right now. Please retry in a moment.
      </div>
    );
  }

  const pendingCount = inbox.items.length;
  return (
    <div className="min-h-screen md:grid md:grid-cols-[14rem_1fr]">
      <aside className="border-b border-slate-200 bg-white md:min-h-screen md:border-r md:border-b-0">
        <div className="px-4 py-4 text-lg font-semibold text-brand-700">CareerPilot</div>
        <nav aria-label="Main" className="flex gap-1 overflow-x-auto px-2 pb-2 md:flex-col">
          {NAV.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              aria-current={pathname === item.href || pathname.startsWith(`${item.href}/`) ? "page" : undefined}
              className={cn(
                "flex items-center justify-between rounded-md px-3 py-2 text-sm whitespace-nowrap text-slate-700 hover:bg-slate-100",
                (pathname === item.href || pathname.startsWith(`${item.href}/`)) && "bg-brand-50 font-medium text-brand-700",
              )}
            >
              {item.label}
              {item.href === "/approvals" && pendingCount > 0 && (
                <span className="ml-2 rounded-full bg-amber-500 px-2 text-xs font-semibold text-white">
                  {pendingCount}
                </span>
              )}
            </Link>
          ))}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-col">
        <header className="flex items-center justify-end gap-3 border-b border-slate-200 bg-white px-6 py-3 text-sm">
          <LiveIndicator state={stream.state} />
          <span className="text-slate-600">{me.data.display_name}</span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => logout.mutate(undefined, { onSettled: () => router.replace("/login") })}
          >
            Sign out
          </Button>
        </header>
        <main className="mx-auto w-full max-w-5xl p-6">
          <Suspense fallback={null}>
            <ReauthNotice />
          </Suspense>
          {children}
        </main>
      </div>
    </div>
  );
}

function LiveIndicator({ state }: { state: StreamState }) {
  const live = state === "open";
  return (
    <span className="mr-auto flex items-center gap-2 text-xs text-slate-500" role="status">
      <span aria-hidden className={cn("size-2 rounded-full", live ? "bg-emerald-500" : "bg-slate-300")} />
      {live ? "Live" : state === "connecting" ? "Connecting…" : "Reconnecting…"}
    </span>
  );
}

const REAUTH_ERRORS: Record<string, string> = {
  REAUTH_FAILED: "That Google account is not the one linked to CareerPilot, or the sign-in was not recent.",
  OAUTH_DENIED: "Confirmation was cancelled.",
};

/** Result of a "Confirm with Google" round trip (the page reloads, so the action is redone). */
function ReauthNotice() {
  const params = useSearchParams();
  if (params.get("reauth") === "ok") {
    return (
      <p role="status" className="mb-4 rounded-md bg-emerald-50 p-3 text-sm text-emerald-800">
        Identity confirmed. You can make your change now.
      </p>
    );
  }
  const error = params.get("reauth_error");
  if (!error) return null;
  return (
    <p role="alert" className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-700">
      {REAUTH_ERRORS[error] ?? "We could not confirm your identity. Please try again."}
    </p>
  );
}
