"use client";

import Link from "next/link";
import { useState } from "react";

import { PipelineBoard, StatsPanel } from "@/components/tracking/pipeline";
import { Card } from "@/components/ui/card";
import { describeError } from "@/lib/api/client";
import { useApplications, useStats } from "@/lib/api/tracking";

export default function PipelinePage() {
  const apps = useApplications();
  const stats = useStats();
  const [showClosed, setShowClosed] = useState(false);
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const shown = (apps.data ?? []).filter(
    (a) => !q || a.job.title.toLowerCase().includes(q) || a.job.company.toLowerCase().includes(q),
  );

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Applications</h1>
        <p className="text-sm text-slate-600">
          Every job you are pursuing, from shortlist to outcome. You move them yourself; preparing a CV and letter
          moves them through the document stages.
        </p>
      </div>
      {apps.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {apps.error && <p className="text-sm text-red-700">{describeError(apps.error)}</p>}
      {apps.data && apps.data.length === 0 && (
        <Card className="text-sm text-slate-600">
          Nothing tracked yet. Open a job in{" "}
          <Link href="/jobs" className="text-brand-700 underline">
            Jobs
          </Link>{" "}
          and choose “Track this job” or “Prepare application”.
        </Card>
      )}
      {apps.data && apps.data.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-sm">
              <span className="sr-only">Search applications</span>
              <input
                type="search"
                placeholder="Search title or company"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="h-9 w-64 rounded-md border border-slate-300 px-3"
              />
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
              Show closed
            </label>
          </div>
          <PipelineBoard apps={shown} showClosed={showClosed} />
        </>
      )}
      {stats.data && stats.data.total > 0 && <StatsPanel stats={stats.data} />}
    </div>
  );
}
