"use client";

import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/card";
import { Label, Select } from "@/components/ui/input";
import {
  STATUS_LABELS,
  STATUS_TONES,
  useCvTemplates,
  useDrafts,
  useStartDraft,
  type CvTemplate,
  type StartOptions,
} from "@/lib/api/applications";
import { ApiError, describeError } from "@/lib/api/client";

/** On a job: open its application draft, or prepare one (CV and cover letter from your background). */
export function PreparePanel({ jobId }: { jobId: string }) {
  const drafts = useDrafts(jobId);
  const templates = useCvTemplates();
  const start = useStartDraft(jobId);
  const [options, setOptions] = useState<StartOptions>({
    language: "en",
    template: "classic",
    max_pages: 1,
    replace: false,
  });

  if (drafts.isPending) return null;
  const current = drafts.data?.find((d) => d.status !== "discarded");
  if (current) {
    return (
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <Badge tone={STATUS_TONES[current.status]}>{STATUS_LABELS[current.status]}</Badge>
        <Link href={`/applications/${current.id}`} className="font-medium text-brand-700 underline">
          Open the application draft
        </Link>
      </p>
    );
  }

  const exists = start.error instanceof ApiError && start.error.problem.code === "DRAFT_EXISTS";
  return (
    <form
      aria-label="Prepare an application"
      className="flex flex-wrap items-end gap-3 rounded-md border border-slate-200 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        start.mutate({ ...options, replace: exists });
      }}
    >
      <div>
        <Label htmlFor={`lang-${jobId}`}>Language</Label>
        <Select
          id={`lang-${jobId}`}
          value={options.language}
          onChange={(e) => setOptions({ ...options, language: e.target.value as "en" | "fr" })}
        >
          <option value="en">English</option>
          <option value="fr">French</option>
        </Select>
      </div>
      <div>
        <Label htmlFor={`tpl-${jobId}`}>CV style</Label>
        <Select
          id={`tpl-${jobId}`}
          value={options.template}
          onChange={(e) => setOptions({ ...options, template: e.target.value as CvTemplate })}
        >
          {(templates.data ?? [{ name: "classic", label: "Classic" }]).map((t) => (
            <option key={t.name} value={t.name}>
              {t.label}
            </option>
          ))}
        </Select>
      </div>
      <div>
        <Label htmlFor={`pages-${jobId}`}>Length</Label>
        <Select
          id={`pages-${jobId}`}
          value={options.max_pages}
          onChange={(e) => setOptions({ ...options, max_pages: Number(e.target.value) as 1 | 2 })}
        >
          <option value={1}>1 page</option>
          <option value={2}>2 pages</option>
        </Select>
      </div>
      <Button type="submit" size="sm" disabled={start.isPending}>
        {exists ? "Replace the existing draft" : "Prepare application"}
      </Button>
      <p className="w-full text-xs text-slate-500">
        Uses only the background you confirmed. Nothing is sent anywhere: you review and approve the documents first.
      </p>
      {start.error && !exists && (
        <p role="alert" className="w-full text-sm text-red-700">
          {describeError(start.error)}
        </p>
      )}
      {exists && (
        <p role="alert" className="w-full text-sm text-amber-800">
          This job already has a draft. Preparing again discards it and builds a new one.
        </p>
      )}
      {start.isSuccess && (
        <p role="status" className="w-full text-sm text-emerald-800">
          Preparing… <Link href={`/applications/${start.data.id}`} className="underline">Open the draft</Link>
        </p>
      )}
    </form>
  );
}
