"use client";

import Link from "next/link";

import { Card } from "@/components/ui/card";
import { useDocuments } from "@/lib/api/documents";
import { useBoards, useJobs } from "@/lib/api/jobs";
import { useFacts, usePreferences, useProfile, useSuggestions } from "@/lib/api/knowledge";

export type Step = { id: string; label: string; href: string; done: boolean; hint: string };

type Inputs = {
  hasName: boolean;
  hasCv: boolean;
  facts: number;
  pendingSuggestions: number;
  hasTargets: boolean;
  hasJobSource: boolean;
};

/** The onboarding checklist, from what the user has already done. Exported for tests. */
export function onboardingSteps(i: Inputs): Step[] {
  return [
    { id: "profile", label: "Fill in your profile", href: "/profile", done: i.hasName, hint: "Your name and headline." },
    { id: "cv", label: "Upload your CV", href: "/documents", done: i.hasCv, hint: "PDF, Word or LaTeX." },
    {
      id: "facts",
      label: i.pendingSuggestions > 0 ? `Review ${i.pendingSuggestions} suggested facts` : "Add your experience",
      href: i.pendingSuggestions > 0 ? "/experience#suggestions" : "/experience",
      done: i.facts > 0 && i.pendingSuggestions === 0,
      hint: "Accept what is right, fix what is not: only validated facts are used later.",
    },
    {
      id: "preferences",
      label: "Say what you are looking for",
      href: "/profile#preferences",
      done: i.hasTargets,
      hint: "Target job titles, places and contract types.",
    },
    {
      id: "jobs",
      label: "Follow the companies you like",
      href: "/jobs",
      done: i.hasJobSource,
      hint: "Their job boards are read daily; you can also add a job from a link.",
    },
  ];
}

export function GettingStarted() {
  const profile = useProfile();
  const preferences = usePreferences();
  const documents = useDocuments();
  const facts = useFacts();
  const suggestions = useSuggestions();
  const boards = useBoards();
  const jobs = useJobs({ include_closed: true });
  const loaded = [profile, preferences, documents, facts, suggestions, boards, jobs].every((q) => q.data);
  if (!loaded || !profile.data || !preferences.data || !documents.data || !facts.data || !suggestions.data) return null;

  const steps = onboardingSteps({
    hasName: !!(profile.data.first_name || profile.data.headline),
    hasCv: documents.data.some((d) => d.kind === "cv"),
    facts: Object.values(facts.data).reduce((n, list) => n + list.length, 0),
    pendingSuggestions: suggestions.data.length,
    hasTargets: (preferences.data.target_titles ?? []).length > 0,
    hasJobSource: (boards.data?.length ?? 0) > 0 || (jobs.data?.length ?? 0) > 0,
  });
  const done = steps.filter((s) => s.done).length;
  if (done === steps.length) return null;

  return (
    <Card>
      <h2 className="font-medium">
        Getting started <span className="text-sm font-normal text-slate-500">({done} of {steps.length} done)</span>
      </h2>
      <ol className="mt-3 space-y-2">
        {steps.map((step) => (
          <li key={step.id} className="flex items-start gap-3 text-sm">
            <span
              aria-hidden
              className={
                step.done
                  ? "mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-emerald-700"
                  : "mt-0.5 h-5 w-5 shrink-0 rounded-full border border-slate-300"
              }
            >
              {step.done ? "✓" : ""}
            </span>
            <span>
              {step.done ? (
                <span className="text-slate-500 line-through">{step.label}</span>
              ) : (
                <Link href={step.href} className="font-medium text-brand-700 underline">
                  {step.label}
                </Link>
              )}
              <span className="sr-only">{step.done ? " (done)" : " (to do)"}</span>
              {!step.done && <span className="block text-slate-600">{step.hint}</span>}
            </span>
          </li>
        ))}
      </ol>
    </Card>
  );
}
