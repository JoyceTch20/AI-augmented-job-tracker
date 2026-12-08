"use client";

import Link from "next/link";

import { StatusBadge } from "@/components/tracking/pipeline";
import { Button } from "@/components/ui/button";
import { describeError } from "@/lib/api/client";
import { useApplications, useTrackJob } from "@/lib/api/tracking";

/** On a job: its application status, or a button to start tracking it. */
export function TrackPanel({ jobId }: { jobId: string }) {
  const apps = useApplications({ jobId });
  const track = useTrackJob();
  if (apps.isPending) return null;
  const app = apps.data?.[0];
  if (app) {
    return (
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <StatusBadge status={app.status} />
        <Link href={`/pipeline/${app.id}`} className="font-medium text-brand-700 underline">
          Open the application
        </Link>
      </p>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="secondary" disabled={track.isPending} onClick={() => track.mutate(jobId)}>
        Track this job
      </Button>
      <span className="text-xs text-slate-500">Adds it to your applications, so you can follow it to an outcome.</span>
      {track.error && <p role="alert" className="text-sm text-red-700">{describeError(track.error)}</p>}
    </div>
  );
}
