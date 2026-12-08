"use client";

import { ApprovalCard } from "@/components/approval-card";
import { InboxList, useInbox } from "@/components/inbox";
import { Card } from "@/components/ui/card";
import { ApiError } from "@/lib/api/client";
import { useApprovals, useDecideApproval } from "@/lib/api/hooks";

export default function InboxPage() {
  const inbox = useInbox();
  const approvals = useApprovals();
  const decide = useDecideApproval();
  const work = inbox.items.filter((i) => i.kind !== "approval");

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Inbox</h1>
        <p className="text-sm text-slate-600">
          What is waiting for you: documents to review, applications to send, interviews coming up, and approvals.
        </p>
      </div>

      <Card>
        <h2 className="font-medium">To do</h2>
        {inbox.pending ? (
          <p className="mt-2 text-sm text-slate-500">Loading…</p>
        ) : work.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">Nothing to do right now.</p>
        ) : (
          <InboxList items={work} />
        )}
      </Card>

      <section id="approvals" aria-labelledby="approvals-title" className="space-y-3">
        <h2 id="approvals-title" className="font-medium">
          Approvals
        </h2>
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
      </section>
    </div>
  );
}
