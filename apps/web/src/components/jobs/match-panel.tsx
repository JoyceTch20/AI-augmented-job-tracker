"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/card";
import { describeError } from "@/lib/api/client";
import {
  CONFIDENCE_TEXT,
  groupSkills,
  scoreTone,
  SKILL_STATUS_LABELS,
  useMatch,
  type Match,
  type MatchDimension,
  type SkillMatch,
} from "@/lib/api/matching";
import { cn } from "@/lib/utils";

const SKILL_TONES = { matched: "ok", transferable: "info", missing: "warn" } as const;

/** Why this job fits or not: score, flags, skills and each dimension with its reason. */
export function MatchPanel({ jobId }: { jobId: string }) {
  const match = useMatch(jobId);
  if (match.isPending) return <p className="text-sm text-slate-500">Comparing with your profile…</p>;
  if (match.error) return <p className="text-sm text-red-700">{describeError(match.error)}</p>;
  return <MatchBreakdown match={match.data} />;
}

export function MatchBreakdown({ match: m }: { match: Match }) {
  const skills = groupSkills(m.skills);

  return (
    <section aria-label="Compatibility with your profile" className="space-y-3 rounded-md bg-slate-50 p-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        {m.score === null ? (
          <h3 className="font-medium">Not scored yet</h3>
        ) : (
          <h3 className="font-medium">
            <Badge tone={scoreTone(m.score)} className="mr-2 text-sm">
              {Math.round(m.score)}%
            </Badge>
            compatible with your profile
          </h3>
        )}
        {m.score !== null && (
          <span className="text-xs text-slate-500">
            Confidence {m.confidence_label}: {CONFIDENCE_TEXT[m.confidence_label]}
          </span>
        )}
      </div>
      <p className="text-sm text-slate-700">{m.explanation}</p>
      {m.score === null && (
        <p className="text-sm text-slate-600">
          Add or confirm your skills, experience or education in{" "}
          <Link href="/profile" className="text-brand-700 underline">
            your profile
          </Link>{" "}
          to get a score. Only facts you entered or confirmed are used.
        </p>
      )}

      {m.eligibility.length > 0 && (
        <ul aria-label="Things to check" className="space-y-1">
          {m.eligibility.map((flag) => (
            <li
              key={flag.code + flag.message}
              className={cn(
                "rounded px-2 py-1 text-sm",
                flag.severity === "warning" ? "bg-amber-50 text-amber-900" : "bg-white text-slate-700",
              )}
            >
              {flag.severity === "warning" ? "⚠ " : ""}
              {flag.message}
            </li>
          ))}
          <li className="text-xs text-slate-500">These are for you to check; they do not change the score.</li>
        </ul>
      )}

      {m.skills.length > 0 && (
        <div className="space-y-2">
          <SkillList title="Required skills" skills={skills.required} />
          <SkillList title="Nice to have" skills={skills.preferred} />
        </div>
      )}

      {m.dimensions.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm font-medium text-slate-700">How the score is made</summary>
          <ul className="mt-2 space-y-2">
            {m.dimensions.map((d) => (
              <DimensionRow key={d.dimension} d={d} />
            ))}
          </ul>
          {m.not_counted.length > 0 && (
            <p className="mt-2 text-xs text-slate-500">
              Not counted because it is unknown: {m.not_counted.join(", ")}. Unknown parts lower the confidence, not
              the score.
            </p>
          )}
          <p className="mt-2 text-xs text-slate-500">
            The score compares this job with your profile. It is not a chance of being hired.
          </p>
        </details>
      )}
    </section>
  );
}

function SkillList({ title, skills }: { title: string; skills: SkillMatch[] }) {
  if (!skills.length) return null;
  return (
    <div className="space-y-1">
      <h4 className="text-xs font-medium tracking-wide text-slate-500 uppercase">{title}</h4>
      <ul className="flex flex-wrap gap-1">
        {skills.map((s) => (
          <li key={s.requirement}>
            <Badge
              tone={SKILL_TONES[s.status]}
              title={
                s.status === "transferable" && s.via
                  ? `Close: you have ${s.via}`
                  : `${SKILL_STATUS_LABELS[s.status]}${s.evidence_fact_ids.length ? " (from your profile)" : ""}`
              }
            >
              {s.status === "matched" ? "✓ " : s.status === "missing" ? "✗ " : "≈ "}
              {s.requirement}
              {s.status === "transferable" && s.via ? ` (you have ${s.via})` : ""}
              <span className="sr-only"> — {SKILL_STATUS_LABELS[s.status]}</span>
            </Badge>
          </li>
        ))}
      </ul>
    </div>
  );
}

function DimensionRow({ d }: { d: MatchDimension }) {
  const pct = d.value === null ? null : Math.round(d.value * 100);
  return (
    <li className="space-y-1 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-slate-700">{d.label}</span>
        <span className="text-xs text-slate-500">
          {pct === null ? "unknown" : `${pct}%`} · weight {d.weight}
        </span>
      </div>
      <div
        className="h-1.5 rounded bg-slate-200"
        role="meter"
        aria-label={d.label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct ?? undefined}
      >
        {pct !== null && <div className="h-1.5 rounded bg-brand-600" style={{ width: `${pct}%` }} />}
      </div>
      <p className="text-xs text-slate-600">{d.rationale}</p>
    </li>
  );
}
