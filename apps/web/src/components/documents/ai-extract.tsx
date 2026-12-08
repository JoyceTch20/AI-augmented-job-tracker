"use client";

import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  isActive,
  latestRuns,
  RUN_ERRORS,
  useAiStatus,
  useConsent,
  useExtractionRuns,
  useStartExtraction,
  type AiStatus,
  type ExtractionRun,
} from "@/lib/api/ai";
import { describeError } from "@/lib/api/client";
import type { DocumentItem } from "@/lib/api/documents";

const usd = (n: number) => `$${n.toFixed(2)}`;

/** Consent to send CV text to the AI provider, and this month's AI spending. */
export function AiPanel() {
  const status = useAiStatus();
  const consent = useConsent();
  const s = status.data;
  if (!s) return null;

  if (!s.configured) {
    return (
      <p className="rounded-md bg-slate-50 p-3 text-sm text-slate-600">
        Reading CVs with AI is off on this server (no AI provider key is configured). You can still add your experience
        by hand.
      </p>
    );
  }

  if (!s.consent) {
    return (
      <Card className="space-y-3" role="region" aria-labelledby="ai-notice">
        <h2 id="ai-notice" className="text-lg font-semibold">
          Fill your profile from your CV with AI
        </h2>
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">
          <li>
            When you click “Find facts with AI” on a CV, its text is sent to Anthropic, the provider of the Claude
            model, to list your experience, education, projects, skills, certifications and languages.
          </li>
          <li>Only that CV’s text is sent, and only when you ask. Nothing is sent in the background.</li>
          <li>
            The results are suggestions, each with the passage of your CV it comes from. Nothing is added to your
            profile until you accept it.
          </li>
          <li>You can withdraw this agreement at any time here.</li>
        </ul>
        {consent.error !== null && (
          <p role="alert" className="text-sm text-red-700">
            {describeError(consent.error)}
          </p>
        )}
        <Button
          disabled={consent.isPending}
          onClick={() => consent.mutate({ agree: true, noticeVersion: s.notice_version })}
        >
          I agree
        </Button>
      </Card>
    );
  }

  return <ConsentLine status={s} onWithdraw={() => consent.mutate({ agree: false, noticeVersion: s.notice_version })} />;
}

function ConsentLine({ status: s, onWithdraw }: { status: AiStatus; onWithdraw: () => void }) {
  return (
    <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-600">
      <span>
        AI reading is on · {usd(s.spent_usd)} of {usd(s.budget_usd)} used this month
      </span>
      <Button size="sm" variant="ghost" onClick={onWithdraw}>
        Withdraw agreement
      </Button>
    </p>
  );
}

export function runMessage(run: ExtractionRun): string {
  if (run.status === "queued" || run.status === "running") return "Reading your CV…";
  if (run.status === "failed") return RUN_ERRORS[run.error ?? "internal"] ?? "Something went wrong. Try again.";
  if (run.proposed_count === 0) return "Nothing new found: your profile already has what this CV says.";
  const n = run.proposed_count;
  return `Found ${n} ${n === 1 ? "fact" : "facts"} to review.`;
}

/** "Find facts with AI" for a CV whose text is ready, with the latest run's outcome. */
export function ExtractAction({ document: d }: { document: DocumentItem }) {
  const status = useAiStatus();
  const runs = useExtractionRuns();
  const start = useStartExtraction();
  const run = latestRuns(runs.data).get(d.id);
  const s = status.data;
  if (d.kind !== "cv" || d.current?.text_status !== "done" || !s?.configured) return null;

  const busy = isActive(run) || start.isPending;
  return (
    <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3 text-sm">
      <Button
        size="sm"
        variant="secondary"
        disabled={busy || !s.consent}
        title={s.consent ? undefined : "Agree to the AI notice above first"}
        onClick={() => start.mutate(d.id)}
      >
        {busy ? "Reading…" : run ? "Find facts again" : "Find facts with AI"}
      </Button>
      {run && (
        <span role="status" className={run.status === "failed" ? "text-red-700" : "text-slate-600"}>
          {runMessage(run)}
          {run.status === "done" && run.proposed_count > 0 && (
            <>
              {" "}
              <Link href="/experience#suggestions" className="text-brand-700 underline">
                Review them
              </Link>
            </>
          )}
        </span>
      )}
      {start.error !== null && (
        <span role="alert" className="text-red-700">
          {describeError(start.error)}
        </span>
      )}
    </div>
  );
}
