"use client";

import { Badge } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import type { Policy, PolicyMode } from "@/lib/api/client";

const MODE_LABELS: Record<PolicyMode, string> = {
  deny: "Never",
  ask_each_time: "Ask me each time",
  allow: "Allow automatically",
};

type Props = {
  policies: Policy[];
  onChange: (action: string, mode: PolicyMode) => void;
  disabled?: boolean;
};

export function PermissionsTable({ policies, onChange, disabled = false }: Props) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full text-left text-sm">
        <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
          <tr>
            <th scope="col" className="px-4 py-3">Action</th>
            <th scope="col" className="px-4 py-3">Level</th>
            <th scope="col" className="px-4 py-3">When CareerPilot wants to do this</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {policies.map((p) => (
            <tr key={p.action}>
              <td className="px-4 py-3">
                <div className="font-medium">{p.description}</div>
                <div className="mt-1 flex flex-wrap gap-1">
                  <code className="text-xs text-slate-500">{p.action}</code>
                  {!p.implemented && <Badge>not available yet</Badge>}
                  {p.required_integration && <Badge tone="info">needs {p.required_integration}</Badge>}
                </div>
              </td>
              <td className="px-4 py-3">
                <Badge tone={p.level === "send" ? "warn" : "neutral"}>{p.level}</Badge>
              </td>
              <td className="px-4 py-3">
                <Select
                  aria-label={`Permission for ${p.action}`}
                  value={p.mode}
                  disabled={disabled}
                  onChange={(e) => onChange(p.action, e.target.value as PolicyMode)}
                >
                  {(Object.keys(MODE_LABELS) as PolicyMode[]).map((mode) => (
                    <option key={mode} value={mode} disabled={mode === "allow" && !p.user_can_allow}>
                      {MODE_LABELS[mode]}
                      {mode === "allow" && !p.user_can_allow ? " (always asks)" : ""}
                    </option>
                  ))}
                </Select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
