"use client";

import Link from "next/link";
import { useState } from "react";

import { BoardsPanel } from "@/components/jobs/boards-panel";
import { ImportPanel } from "@/components/jobs/import-panel";
import { JobFeed } from "@/components/jobs/job-feed";
import { useRefreshScoresOnMount } from "@/lib/api/matching";

export default function JobsPage() {
  const [selected, setSelected] = useState<string | null>(null);
  useRefreshScoresOnMount();
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Jobs</h1>
        <p className="text-sm text-slate-600">
          Roles found on the boards you follow or added by you, with duplicates merged. Set your target roles in{" "}
          <Link href="/profile#preferences" className="text-brand-700 underline">
            your preferences
          </Link>{" "}
          to filter what is kept. Each job gets a compatibility score from the facts you entered or confirmed; it
          compares the job with your profile and is not a chance of being hired.
        </p>
      </div>
      <BoardsPanel />
      <ImportPanel onImported={(job) => setSelected(job.id)} />
      <JobFeed selected={selected} onSelect={setSelected} />
    </div>
  );
}
