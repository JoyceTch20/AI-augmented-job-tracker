"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import type { Run, RunStatus } from "@/lib/api/client";
import { useCancelRun, useRuns, useStartDemoRun } from "@/lib/api/hooks";

const STATUS: Record<RunStatus, { label: string; tone: "neutral" | "warn" | "danger" | "ok" | "info" }> = {
  queued: { label: "Queued", tone: "neutral" },
  running: { label: "Running", tone: "info" },
  waiting_user: { label: "Waiting for you", tone: "warn" },
  succeeded: { label: "Done", tone: "ok" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};
const ACTIVE: ReadonlySet<RunStatus> = new Set(["queued", "running", "waiting_user"]);

export function RunsPanel() {
  const runs = useRuns();
  const start = useStartDemoRun();
  const cancel = useCancelRun();
  const [message, setMessage] = useState("Hello from CareerPilot");

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    start.mutate(message);
  }

  return (
    <Card>
      <h2 className="font-medium">Try the approval workflow</h2>
      <p className="mt-1 text-sm text-slate-600">
        A demo task that prepares a message, then stops and waits for your approval. Nothing is sent anywhere.
      </p>
      <form className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-end" onSubmit={onSubmit}>
        <div className="flex-1 space-y-1">
          <Label htmlFor="demo-message">Message</Label>
          <Input id="demo-message" value={message} maxLength={500} onChange={(e) => setMessage(e.target.value)} />
        </div>
        <Button type="submit" disabled={start.isPending}>{start.isPending ? "Starting…" : "Start"}</Button>
      </form>
      {start.isError && (
        <p role="alert" className="mt-2 text-sm text-red-700">{start.error.message}</p>
      )}

      <h3 className="mt-6 text-sm font-medium text-slate-700">Recent tasks</h3>
      {runs.isPending && <p className="mt-2 text-sm text-slate-500">Loading…</p>}
      {runs.data?.length === 0 && <p className="mt-2 text-sm text-slate-500">No tasks yet.</p>}
      <ul className="mt-2 divide-y divide-slate-100" aria-live="polite">
        {runs.data?.slice(0, 8).map((run) => (
          <RunRow key={run.id} run={run} onCancel={() => cancel.mutate(run.id)} cancelling={cancel.isPending} />
        ))}
      </ul>
    </Card>
  );
}

export function RunRow({ run, onCancel, cancelling }: { run: Run; onCancel: () => void; cancelling: boolean }) {
  const status = STATUS[run.status];
  const output = run.output as { decision?: string; result?: { echo?: string } | null } | null;
  const echo = output?.result?.echo;
  return (
    <li className="flex flex-wrap items-center gap-3 py-2 text-sm">
      <Badge tone={status.tone}>{status.label}</Badge>
      <span className="min-w-0 flex-1 truncate text-slate-700">
        {String((run.input as { message?: string }).message ?? run.workflow)}
        {echo !== undefined && <span className="text-slate-500"> · approved, echoed “{echo}” (not sent)</span>}
        {output?.decision === "reject" && <span className="text-slate-500"> · you declined it</span>}
      </span>
      <time className="text-xs text-slate-500" dateTime={run.created_at}>{new Date(run.created_at).toLocaleTimeString()}</time>
      {run.status === "waiting_user" && (
        <Link href="/approvals" className="font-medium text-brand-700 underline">Review</Link>
      )}
      {ACTIVE.has(run.status) && (
        <Button variant="ghost" size="sm" onClick={onCancel} disabled={cancelling}>Cancel</Button>
      )}
    </li>
  );
}
