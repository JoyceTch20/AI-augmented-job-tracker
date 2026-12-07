"use client";

import Link from "next/link";

import { RunsPanel } from "@/components/runs-panel";
import { Badge, Card } from "@/components/ui/card";
import { useApprovals, useMe } from "@/lib/api/hooks";

const UPCOMING = [
  { title: "Profile & CV", phase: "Phase 1", text: "Upload your CV and validate the extracted facts." },
  { title: "Job discovery", phase: "Phase 2", text: "Daily search on official sources and company career pages." },
  { title: "Matching", phase: "Phase 3", text: "An explained compatibility score for every job." },
  { title: "Tailored documents", phase: "Phase 4", text: "CVs and letters built only from your validated facts." },
];

export default function DashboardPage() {
  const me = useMe();
  const pending = useApprovals("pending");
  const count = pending.data?.length ?? 0;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Welcome{me.data ? `, ${me.data.display_name}` : ""}</h1>

      <Card>
        <h2 className="font-medium">Needs your attention</h2>
        {pending.isPending ? (
          <p className="mt-2 text-sm text-slate-500">Loading…</p>
        ) : count === 0 ? (
          <p className="mt-2 text-sm text-slate-600">Nothing is waiting for you. No action is taken without your approval.</p>
        ) : (
          <p className="mt-2 text-sm">
            <Link href="/approvals" className="font-medium text-brand-700 underline">
              {count} approval{count > 1 ? "s" : ""} waiting
            </Link>
          </p>
        )}
      </Card>

      <RunsPanel />

      <section aria-labelledby="upcoming">
        <h2 id="upcoming" className="mb-3 font-medium">Coming next</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          {UPCOMING.map((item) => (
            <Card key={item.title}>
              <div className="flex items-center justify-between">
                <h3 className="font-medium">{item.title}</h3>
                <Badge>{item.phase}</Badge>
              </div>
              <p className="mt-2 text-sm text-slate-600">{item.text}</p>
            </Card>
          ))}
        </div>
      </section>
    </div>
  );
}
