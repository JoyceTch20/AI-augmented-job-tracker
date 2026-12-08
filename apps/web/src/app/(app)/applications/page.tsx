"use client";

import Link from "next/link";

import { Badge, Card } from "@/components/ui/card";
import { STATUS_LABELS, STATUS_TONES, useDrafts } from "@/lib/api/applications";
import { describeError } from "@/lib/api/client";

export default function ApplicationsPage() {
  const drafts = useDrafts();
  const live = drafts.data?.filter((d) => d.status !== "discarded") ?? [];
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">CVs and letters</h1>
        <p className="text-sm text-slate-600">
          CVs and cover letters prepared for a job from the background you confirmed. Each one waits for your review;
          approving it freezes those exact versions. Nothing is sent from here.
        </p>
      </div>
      {drafts.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {drafts.error && <p className="text-sm text-red-700">{describeError(drafts.error)}</p>}
      {drafts.data && live.length === 0 && (
        <Card>
          <p className="text-sm text-slate-600">
            No CV or letter yet. Open a job in{" "}
            <Link href="/jobs" className="text-brand-700 underline">
              Jobs
            </Link>{" "}
            and choose “Prepare application”.
          </p>
        </Card>
      )}
      {live.length > 0 && (
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
          {live.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-3 p-4">
              <Link href={`/applications/${d.id}`} className="font-medium text-brand-700 underline">
                {d.job_title}
              </Link>
              <span className="text-sm text-slate-600">{d.company}</span>
              <span className="text-xs text-slate-500">
                {d.language.toUpperCase()} · {d.template} · {d.max_pages} page{d.max_pages > 1 ? "s" : ""}
              </span>
              <Badge tone={STATUS_TONES[d.status]} className="ml-auto">
                {STATUS_LABELS[d.status]}
              </Badge>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
