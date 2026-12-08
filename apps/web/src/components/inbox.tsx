"use client";

import Link from "next/link";

import { useDrafts } from "@/lib/api/applications";
import { useApprovals } from "@/lib/api/hooks";
import { APP_STATUS_LABELS, INTERVIEW_KIND_LABELS, useApplications, useUpcomingInterviews } from "@/lib/api/tracking";

export type InboxItem = {
  key: string;
  kind: "review" | "apply" | "interview" | "approval";
  title: string;
  detail: string;
  href: string;
  at: string;
};

const KIND_LABELS: Record<InboxItem["kind"], string> = {
  review: "Review",
  apply: "Apply",
  interview: "Interview",
  approval: "Approve",
};

/** Everything waiting for you, oldest first (interviews by date). */
export function useInbox() {
  const drafts = useDrafts();
  const apps = useApplications({ status: ["ready_to_apply", "manual_action_required"] });
  const upcoming = useUpcomingInterviews();
  const approvals = useApprovals("pending");
  const items: InboxItem[] = [];
  for (const d of drafts.data ?? []) {
    if (d.status === "review") {
      items.push({
        key: `draft-${d.id}`,
        kind: "review",
        title: `CV and letter for ${d.job_title}`,
        detail: `${d.company}: check, edit and approve`,
        href: `/applications/${d.id}`,
        at: d.updated_at,
      });
    }
  }
  for (const a of apps.data ?? []) {
    items.push({
      key: `app-${a.id}`,
      kind: "apply",
      title: `${a.job.title} at ${a.job.company}`,
      detail: `${APP_STATUS_LABELS[a.status]}: apply, then mark it as submitted`,
      href: `/pipeline/${a.id}`,
      at: a.status_changed_at,
    });
  }
  for (const u of upcoming.data ?? []) {
    items.push({
      key: `iv-${u.interview.id}`,
      kind: "interview",
      title: `${INTERVIEW_KIND_LABELS[u.interview.kind]} interview: ${u.job.company}`,
      detail: new Date(u.interview.scheduled_at).toLocaleString(undefined, { dateStyle: "full", timeStyle: "short" }),
      href: `/pipeline/${u.application_id}`,
      at: u.interview.scheduled_at,
    });
  }
  for (const a of approvals.data ?? []) {
    items.push({
      key: `approval-${a.id}`,
      kind: "approval",
      title: `Approval: ${a.action}`,
      detail: "Nothing is sent until you approve",
      href: "/approvals#approvals",
      at: a.created_at,
    });
  }
  const pending = drafts.isPending || apps.isPending || upcoming.isPending || approvals.isPending;
  return { items, pending };
}

export function InboxList({ items, limit }: { items: InboxItem[]; limit?: number }) {
  const shown = limit ? items.slice(0, limit) : items;
  return (
    <ul className="divide-y divide-slate-100">
      {shown.map((item) => (
        <li key={item.key} className="flex flex-wrap items-center gap-3 py-2 text-sm">
          <span className="w-20 shrink-0 text-xs font-medium tracking-wide text-slate-500 uppercase">
            {KIND_LABELS[item.kind]}
          </span>
          <Link href={item.href} className="font-medium text-brand-700 underline">
            {item.title}
          </Link>
          <span className="text-slate-600">{item.detail}</span>
        </li>
      ))}
    </ul>
  );
}
