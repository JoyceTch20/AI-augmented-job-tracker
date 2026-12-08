"use client";

import Link from "next/link";

import { GettingStarted } from "@/components/getting-started";
import { InboxList, useInbox } from "@/components/inbox";
import { RunsPanel } from "@/components/runs-panel";
import { StatusBadge } from "@/components/tracking/pipeline";
import { Card } from "@/components/ui/card";
import { useIntegrations } from "@/lib/api/account";
import { useMe } from "@/lib/api/hooks";
import { PIPELINE, useApplications, useStats } from "@/lib/api/tracking";

function Tile({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-sm text-slate-600">{label}</p>
      <p className="text-2xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
    </Card>
  );
}

const STATE_DOTS: Record<string, string> = {
  connected: "bg-emerald-500",
  configured: "bg-emerald-500",
  planned: "bg-slate-300",
  not_connected: "bg-slate-300",
  not_configured: "bg-amber-500",
};

export default function DashboardPage() {
  const me = useMe();
  const inbox = useInbox();
  const stats = useStats();
  const open = useApplications({ open: true });
  const integrations = useIntegrations();
  const s = stats.data;
  const counts = PIPELINE.map((status) => [status, (open.data ?? []).filter((a) => a.status === status).length] as const).filter(
    ([, n]) => n > 0,
  );

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Welcome{me.data ? `, ${me.data.display_name}` : ""}</h1>

      <GettingStarted />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile label="Open applications" value={s?.open ?? "…"} />
        <Tile label="Applied" value={s?.submitted ?? "…"} />
        <Tile
          label="Response rate"
          value={s ? (s.response_rate === null ? "—" : `${Math.round(s.response_rate * 100)}%`) : "…"}
          hint={s ? `${s.responded} answers out of ${s.submitted} sent` : undefined}
        />
        <Tile label="Waiting for you" value={inbox.pending ? "…" : inbox.items.length} />
      </div>

      <Card>
        <div className="flex items-center justify-between">
          <h2 className="font-medium">Needs your attention</h2>
          <Link href="/approvals" className="text-sm text-brand-700 underline">
            Open the inbox
          </Link>
        </div>
        {inbox.pending ? (
          <p className="mt-2 text-sm text-slate-500">Loading…</p>
        ) : inbox.items.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">Nothing is waiting for you. No action is taken without your approval.</p>
        ) : (
          <InboxList items={inbox.items} limit={6} />
        )}
      </Card>

      <Card>
        <div className="flex items-center justify-between">
          <h2 className="font-medium">Pipeline</h2>
          <Link href="/pipeline" className="text-sm text-brand-700 underline">
            Open applications
          </Link>
        </div>
        {counts.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">
            No open applications. Find jobs in{" "}
            <Link href="/jobs" className="text-brand-700 underline">
              Jobs
            </Link>
            .
          </p>
        ) : (
          <ul className="mt-2 flex flex-wrap gap-3">
            {counts.map(([status, n]) => (
              <li key={status} className="flex items-center gap-2 text-sm">
                <StatusBadge status={status} />
                <span className="tabular-nums">{n}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <RunsPanel />

      <Card>
        <div className="flex items-center justify-between">
          <h2 className="font-medium">Integrations</h2>
          <Link href="/settings/integrations" className="text-sm text-brand-700 underline">
            Details
          </Link>
        </div>
        <ul className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-sm">
          {integrations.data?.map((i) => (
            <li key={i.key} className="flex items-center gap-2">
              <span aria-hidden className={`size-2 rounded-full ${STATE_DOTS[i.state] ?? "bg-slate-300"}`} />
              {i.name}
              <span className="sr-only">: {i.state.replace("_", " ")}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
