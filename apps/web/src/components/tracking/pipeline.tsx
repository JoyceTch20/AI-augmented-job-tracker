"use client";

import Link from "next/link";

import { Badge, Card } from "@/components/ui/card";
import {
  APP_STATUS_LABELS,
  APP_STATUS_TONES,
  byStatus,
  daysSince,
  PIPELINE,
  type Application,
  type AppStatus,
  type Stats,
} from "@/lib/api/tracking";

export function StatusBadge({ status }: { status: AppStatus }) {
  return <Badge tone={APP_STATUS_TONES[status]}>{APP_STATUS_LABELS[status]}</Badge>;
}

/** The pipeline as columns, one per status; empty end columns are folded away. */
export function PipelineBoard({ apps, showClosed }: { apps: Application[]; showClosed: boolean }) {
  const columns = byStatus(apps).filter(
    ([status, items]) => items.length > 0 || (!["manual_action_required", "rejected", "closed", "documents_generated"].includes(status)),
  );
  const visible = showClosed ? columns : columns.filter(([s]) => s !== "closed");
  return (
    <div className="flex gap-3 overflow-x-auto pb-2" role="list" aria-label="Pipeline">
      {visible.map(([status, items]) => (
        <section
          key={status}
          role="listitem"
          aria-label={`${APP_STATUS_LABELS[status]}: ${items.length}`}
          className="flex w-60 shrink-0 flex-col gap-2 rounded-lg bg-slate-50 p-2"
        >
          <h3 className="flex items-center justify-between px-1 text-sm font-medium text-slate-700">
            {APP_STATUS_LABELS[status]}
            <span className="text-xs text-slate-500">{items.length}</span>
          </h3>
          {items.map((a) => (
            <AppCard key={a.id} app={a} />
          ))}
        </section>
      ))}
    </div>
  );
}

function AppCard({ app }: { app: Application }) {
  const days = daysSince(app.status_changed_at);
  return (
    <Link
      href={`/pipeline/${app.id}`}
      className="block rounded-md border border-slate-200 bg-white p-3 text-sm shadow-xs hover:border-brand-300 focus-visible:outline-2 focus-visible:outline-brand-500"
    >
      <span className="block font-medium text-slate-900">{app.job.title}</span>
      <span className="block text-slate-600">{app.job.company}</span>
      <span className="mt-1 block text-xs text-slate-500">
        {days === 0 ? "Today" : `${days} day${days > 1 ? "s" : ""} in this stage`}
        {!app.job.open && " · posting closed"}
      </span>
    </Link>
  );
}

/** Funnel, response rate and time in stage, each with the counts it is computed from. */
export function StatsPanel({ stats }: { stats: Stats }) {
  const top = stats.funnel[0]?.count ?? 0;
  const rate = stats.response_rate === null ? "—" : `${Math.round(stats.response_rate * 100)}%`;
  return (
    <div className="grid gap-4 md:grid-cols-[2fr_1fr]">
      <Card>
        <h2 className="font-medium">Funnel</h2>
        <p className="text-xs text-slate-500">Applications that reached each stage, from their history.</p>
        <dl className="mt-3 space-y-2">
          {stats.funnel.map((f) => (
            <div key={f.status} className="grid grid-cols-[8rem_1fr_2rem] items-center gap-2 text-sm">
              <dt className="text-slate-600">{APP_STATUS_LABELS[f.status]}</dt>
              <div className="h-2 rounded bg-slate-100" aria-hidden>
                <div
                  className="h-2 rounded bg-brand-500"
                  style={{ width: top ? `${Math.max(2, (f.count / top) * 100)}%` : "0%" }}
                />
              </div>
              <dd className="text-right tabular-nums">{f.count}</dd>
            </div>
          ))}
        </dl>
      </Card>
      <Card className="space-y-3">
        <div>
          <h2 className="font-medium">Response rate</h2>
          <p className="text-2xl font-semibold tabular-nums">{rate}</p>
          <p className="text-xs text-slate-500">
            {stats.responded} of {stats.submitted} applications sent got an answer (interview, offer or rejection).
          </p>
        </div>
        {stats.time_in_stage.length > 0 && (
          <div>
            <h3 className="text-sm font-medium">Median time in stage</h3>
            <ul className="mt-1 space-y-0.5 text-sm">
              {stats.time_in_stage
                .filter((t) => PIPELINE.includes(t.status))
                .map((t) => (
                  <li key={t.status} className="flex justify-between gap-2">
                    <span className="text-slate-600">{APP_STATUS_LABELS[t.status]}</span>
                    <span className="tabular-nums">
                      {t.median_days} d <span className="text-xs text-slate-400">({t.samples})</span>
                    </span>
                  </li>
                ))}
            </ul>
          </div>
        )}
      </Card>
    </div>
  );
}
