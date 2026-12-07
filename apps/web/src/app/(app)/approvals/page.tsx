"use client";

import { ApprovalCard } from "@/components/approval-card";
import { Card } from "@/components/ui/card";
import { ApiError } from "@/lib/api/client";
import { useApprovals, useDecideApproval } from "@/lib/api/hooks";

export default function ApprovalsPage() {
  const approvals = useApprovals();
  const decide = useDecideApproval();

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Approvals</h1>
      <p className="text-sm text-slate-600">
        Every email, message or application is shown here before anything is sent. You approve one action at a
        time, and the content cannot change after you approve it.
      </p>
      {decide.error instanceof ApiError && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {decide.error.message}
        </p>
      )}
      {approvals.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {approvals.data?.length === 0 && <Card className="text-sm text-slate-600">No approval requests yet.</Card>}
      {approvals.data?.map((a) => (
        <ApprovalCard
          key={a.id}
          approval={a}
          busy={decide.isPending}
          onDecide={(decision) => decide.mutate({ approval: a, decision })}
        />
      ))}
    </div>
  );
}
