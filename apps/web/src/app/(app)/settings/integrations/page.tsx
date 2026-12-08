"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import { useIntegrations } from "@/lib/api/account";
import { describeError } from "@/lib/api/client";
import { useAiStatus } from "@/lib/api/ai";
import { GMAIL_CONNECT_URL, GMAIL_ERRORS, useDisconnectGmail, useGmail } from "@/lib/api/outreach";

const STATE_LABELS: Record<string, { label: string; tone: "ok" | "warn" | "neutral" }> = {
  connected: { label: "Connected", tone: "ok" },
  configured: { label: "Ready", tone: "ok" },
  not_connected: { label: "Not connected", tone: "neutral" },
  not_configured: { label: "Not set up", tone: "warn" },
  planned: { label: "Coming later", tone: "neutral" },
  expired: { label: "Reconnect needed", tone: "warn" },
};

/** Connect or disconnect Gmail. Connecting leaves for Google's consent screen and comes back. */
function GmailCard() {
  const gmail = useGmail();
  const disconnect = useDisconnectGmail();
  // Google sends the browser back here with ?gmail=connected or ?gmail_error=CODE.
  const params = useSearchParams();
  const error = params.get("gmail_error");
  const result =
    params.get("gmail") === "connected"
      ? { ok: true, text: "Gmail is connected." }
      : error
        ? { ok: false, text: GMAIL_ERRORS[error] ?? `Gmail was not connected (${error}).` }
        : null;

  if (!gmail.data?.enabled) return null;
  const g = gmail.data;
  return (
    <Card className="space-y-2">
      <h2 className="font-medium">Gmail</h2>
      {result && (
        <p role="status" className={`text-sm ${result.ok ? "text-green-800" : "text-red-700"}`}>
          {result.text}
        </p>
      )}
      <p className="text-sm text-slate-600">
        CareerPilot asks Google only to create drafts and send email, never to read your mailbox. A draft lands in
        your Gmail drafts; an email is sent only after you approve that exact email.
      </p>
      {g.connected ? (
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm">
            Connected as <strong>{g.account_email}</strong>
          </span>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => disconnect.mutate()}
            disabled={disconnect.isPending}
          >
            Disconnect
          </Button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          {g.status === "expired" && (
            <span className="text-sm text-amber-800">Google withdrew access for {g.account_email}.</span>
          )}
          <a
            href={GMAIL_CONNECT_URL}
            className="inline-flex h-9 items-center rounded-md bg-brand-600 px-4 text-sm font-medium text-white"
          >
            {g.status === "expired" ? "Reconnect Gmail" : "Connect Gmail"}
          </a>
        </div>
      )}
      {disconnect.error && <p className="text-sm text-red-700">{describeError(disconnect.error)}</p>}
    </Card>
  );
}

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
      <Suspense fallback={null}>
        <GmailCard />
      </Suspense>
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
