"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import type { Approval } from "@/lib/api/client";

type Props = {
  approval: Approval;
  onDecide: (decision: "approve" | "reject") => void;
  busy?: boolean;
};

type EmailPreview = { from: unknown; to: unknown; subject: unknown; body: unknown; attachments: string[] };

/** An email approval shows the email itself; the payload, not the preview, is what gets sent. */
function emailPreview(approval: Approval): EmailPreview | null {
  const p = approval.payload as Record<string, unknown>;
  if (approval.preview?.kind !== "email" || typeof p.body !== "string") return null;
  const files = Array.isArray(p.attachments) ? p.attachments : [];
  return {
    from: p.from,
    to: p.to,
    subject: p.subject,
    body: p.body,
    attachments: files.map((a) => String((a as Record<string, unknown>).filename ?? "")),
  };
}

export function ApprovalCard({ approval, onDecide, busy = false }: Props) {
  const [confirming, setConfirming] = useState(false);
  const isPending = approval.status === "pending";
  const tone = approval.status === "pending" ? "warn" : approval.status === "executed" ? "ok" : "neutral";
  const email = emailPreview(approval);

  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-mono text-sm font-medium">{approval.action}</h2>
        <Badge tone={tone}>{approval.status}</Badge>
      </div>
      <p className="mt-1 text-xs text-slate-500">
        Requested {new Date(approval.created_at).toLocaleString()} · expires{" "}
        {new Date(approval.expires_at).toLocaleString()}
      </p>
      {email ? (
        <>
          <h3 className="mt-4 text-sm font-medium">{String(approval.preview.summary ?? "Exactly this email")}</h3>
          <dl className="mt-2 grid grid-cols-[6rem_1fr] gap-x-2 gap-y-1 text-sm">
            <dt className="text-slate-500">From</dt>
            <dd>{String(email.from)}</dd>
            <dt className="text-slate-500">To</dt>
            <dd>
              {String(email.to)} <span className="text-xs text-amber-800">(not verified)</span>
            </dd>
            <dt className="text-slate-500">Subject</dt>
            <dd>{String(email.subject)}</dd>
            <dt className="text-slate-500">Attached</dt>
            <dd>{email.attachments.length > 0 ? email.attachments.join(", ") : "Nothing"}</dd>
          </dl>
          <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-slate-100 p-3 text-sm whitespace-pre-wrap">
            {String(email.body)}
          </pre>
          <details className="mt-2 text-xs">
            <summary className="cursor-pointer text-slate-500">Exact data that will be used</summary>
            <pre className="mt-1 max-h-72 overflow-auto rounded-md bg-slate-100 p-3">
              {JSON.stringify(approval.payload, null, 2)}
            </pre>
          </details>
        </>
      ) : (
        <>
          <h3 className="mt-4 text-sm font-medium">Exactly what will be executed</h3>
          <pre className="mt-1 max-h-72 overflow-auto rounded-md bg-slate-100 p-3 text-xs">
            {JSON.stringify(approval.payload, null, 2)}
          </pre>
        </>
      )}
      <p className="mt-1 text-[11px] break-all text-slate-400">Content fingerprint: {approval.payload_sha256}</p>

      {isPending &&
        (confirming ? (
          <div className="mt-4 flex flex-wrap items-center gap-2 rounded-md bg-amber-50 p-3">
            <span className="text-sm">Approve this exact action?</span>
            <Button size="sm" onClick={() => onDecide("approve")} disabled={busy}>
              Yes, approve
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setConfirming(false)} disabled={busy}>
              Cancel
            </Button>
          </div>
        ) : (
          <div className="mt-4 flex gap-2">
            <Button size="sm" variant="secondary" onClick={() => setConfirming(true)} disabled={busy}>
              Approve…
            </Button>
            <Button size="sm" variant="danger" onClick={() => onDecide("reject")} disabled={busy}>
              Reject
            </Button>
          </div>
        ))}
    </Card>
  );
}
