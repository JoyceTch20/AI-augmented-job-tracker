"use client";

import type { Revision } from "@/lib/api/knowledge";

const OPS: Record<string, string> = {
  create: "Created",
  update: "Changed",
  validate: "Confirmed",
  delete: "Deleted",
};

export function actorLabel(actor: string): string {
  if (actor === "user") return "you";
  if (actor === "system") return "CareerPilot";
  return actor.startsWith("agent:") ? `assistant (${actor.slice(6).replaceAll("_", " ")})` : actor;
}

/** The fields whose value differs between two snapshots. */
export function changedFields(before: Record<string, unknown> | null, after: Record<string, unknown> | null): string[] {
  const names = new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})]);
  return [...names].filter((n) => JSON.stringify(before?.[n] ?? null) !== JSON.stringify(after?.[n] ?? null)).sort();
}

export function HistoryList({ revisions }: { revisions: Revision[] }) {
  if (revisions.length === 0) return <p className="text-sm text-slate-500">No changes recorded yet.</p>;
  return (
    <ol className="space-y-2 text-sm">
      {revisions.map((r) => {
        const fields = r.op === "update" ? changedFields(r.before, r.after) : [];
        return (
          <li key={r.id} className="border-l-2 border-slate-200 pl-3">
            <span className="font-medium">{OPS[r.op] ?? r.op}</span> by {actorLabel(r.actor)}
            <span className="text-slate-500"> · {new Date(r.created_at).toLocaleString()}</span>
            {fields.length > 0 && <div className="text-xs text-slate-600">Fields: {fields.join(", ")}</div>}
            {r.reason && <div className="text-xs text-slate-500">{r.reason}</div>}
          </li>
        );
      })}
    </ol>
  );
}
