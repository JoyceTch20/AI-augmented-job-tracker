"use client";

import { Badge } from "@/components/ui/card";
import { useAuditTrail } from "@/lib/api/hooks";

export default function ActivityPage() {
  const audit = useAuditTrail();
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Activity log</h1>
      <p className="text-sm text-slate-600">
        Everything done on your account, by you or by CareerPilot. This log cannot be edited.
      </p>
      {audit.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {audit.data && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
              <tr>
                <th scope="col" className="px-4 py-3">When</th>
                <th scope="col" className="px-4 py-3">Who</th>
                <th scope="col" className="px-4 py-3">What</th>
                <th scope="col" className="px-4 py-3">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {audit.data.map((e) => (
                <tr key={e.id}>
                  <td className="px-4 py-2 whitespace-nowrap">{new Date(e.created_at).toLocaleString()}</td>
                  <td className="px-4 py-2">{e.actor}</td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {e.action}
                    {e.target_id ? ` · ${e.target_id}` : ""}
                  </td>
                  <td className="px-4 py-2">
                    <Badge tone={e.outcome === "success" || e.outcome === "allow" ? "ok" : e.outcome === "failure" || e.outcome === "deny" ? "danger" : "neutral"}>
                      {e.outcome}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
