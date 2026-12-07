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

export function ApprovalCard({ approval, onDecide, busy = false }: Props) {
  const [confirming, setConfirming] = useState(false);
  const isPending = approval.status === "pending";
  const tone = approval.status === "pending" ? "warn" : approval.status === "executed" ? "ok" : "neutral";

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
      <h3 className="mt-4 text-sm font-medium">Exactly what will be executed</h3>
      <pre className="mt-1 max-h-72 overflow-auto rounded-md bg-slate-100 p-3 text-xs">
        {JSON.stringify(approval.payload, null, 2)}
      </pre>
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
