"use client";

import { Badge, Card } from "@/components/ui/card";
import { useIntegrations } from "@/lib/api/account";
import { describeError } from "@/lib/api/client";
import { useAiStatus } from "@/lib/api/ai";

const STATE_LABELS: Record<string, { label: string; tone: "ok" | "warn" | "neutral" }> = {
  connected: { label: "Connected", tone: "ok" },
  configured: { label: "Ready", tone: "ok" },
  not_connected: { label: "Not connected", tone: "neutral" },
  not_configured: { label: "Not set up", tone: "warn" },
  planned: { label: "Coming later", tone: "neutral" },
};

export default function IntegrationsPage() {
  const integrations = useIntegrations();
  const ai = useAiStatus();
  const spent = ai.data?.spent_usd ?? 0;
  const budget = ai.data?.budget_usd ?? 0;
  const share = budget > 0 ? Math.min(100, (spent / budget) * 100) : 0;

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Integrations and usage</h1>
        <p className="text-sm text-slate-600">What CareerPilot is connected to, and what it has used this month.</p>
      </div>
      {integrations.error && <p className="text-sm text-red-700">{describeError(integrations.error)}</p>}
      <Card>
        <ul className="divide-y divide-slate-100">
          {integrations.data?.map((i) => {
            const state = STATE_LABELS[i.state] ?? { label: i.state, tone: "neutral" as const };
            return (
              <li key={i.key} className="flex flex-wrap items-center gap-3 py-3">
                <span className="w-56 font-medium">{i.name}</span>
                <Badge tone={state.tone}>{state.label}</Badge>
                <span className="text-sm text-slate-600">{i.detail}</span>
              </li>
            );
          })}
        </ul>
      </Card>
      <Card className="space-y-2">
        <h2 className="font-medium">AI usage this month</h2>
        {ai.data && !ai.data.configured ? (
          <p className="text-sm text-slate-600">No AI provider is set up on this server, so nothing is spent.</p>
        ) : (
          <>
            <p className="text-sm">
              <span className="text-lg font-semibold tabular-nums">${spent.toFixed(2)}</span> of ${budget.toFixed(2)} monthly
              budget
            </p>
            <div className="h-2 rounded bg-slate-100" role="img" aria-label={`${Math.round(share)}% of the monthly budget used`}>
              <div className="h-2 rounded bg-brand-500" style={{ width: `${share}%` }} />
            </div>
          </>
        )}
        <p className="text-xs text-slate-500">
          CVs, letters and matching use no AI and cost nothing. Only reading an uploaded CV calls an AI model.
        </p>
      </Card>
    </div>
  );
}
