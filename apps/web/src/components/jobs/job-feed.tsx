"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { PreparePanel } from "@/components/applications/prepare-panel";
import { MatchPanel } from "@/components/jobs/match-panel";
import { TrackPanel } from "@/components/tracking/track-panel";
import { describeError } from "@/lib/api/client";
import {
  PAGE_SIZE,
  REMOTE_LABELS,
  safeHref,
  SOURCE_LABELS,
  useJob,
  useJobs,
  useUpdateJob,
  type Decision,
  type JobFilters,
  type JobSummary,
  type RemoteMode,
  type SourceKind,
} from "@/lib/api/jobs";
import {
  scoreText,
  scoreTone,
  useMatchingConfig,
  useSetPreset,
  type PostingSort,
  type Preset,
} from "@/lib/api/matching";
import { cn } from "@/lib/utils";

const VIEWS: { label: string; filters: JobFilters }[] = [
  { label: "To review", filters: { decision: "new" } },
  { label: "Shortlisted", filters: { decision: "shortlisted" } },
  { label: "Starred", filters: { starred: true } },
  { label: "Dismissed", filters: { decision: "dismissed" } },
  { label: "All", filters: {} },
];

export function JobFeed({ selected, onSelect }: { selected: string | null; onSelect: (id: string | null) => void }) {
  const [view, setView] = useState(0);
  const [q, setQ] = useState("");
  const [source, setSource] = useState<SourceKind | "">("");
  const [remote, setRemote] = useState<RemoteMode | "">("");
  const [includeClosed, setIncludeClosed] = useState(false);
  const [sort, setSort] = useState<PostingSort>("score");
  const [offset, setOffset] = useState(0);
  const filters: JobFilters = {
    ...VIEWS[view]?.filters,
    q: q.trim() || undefined,
    source: source || undefined,
    remote: remote || undefined,
    include_closed: includeClosed || undefined,
    sort,
  };
  const jobs = useJobs(filters, offset);
  const reset = () => setOffset(0);

  return (
    <section className="space-y-4" aria-labelledby="feed-title">
      <h2 id="feed-title" className="text-lg font-semibold">
        Jobs
      </h2>
      <div role="tablist" aria-label="Job lists" className="flex flex-wrap gap-1">
        {VIEWS.map((v, i) => (
          <Button
            key={v.label}
            role="tab"
            aria-selected={view === i}
            size="sm"
            variant={view === i ? "secondary" : "ghost"}
            onClick={() => {
              setView(i);
              reset();
            }}
          >
            {v.label}
          </Button>
        ))}
      </div>
      <div className="grid gap-3 sm:grid-cols-[1fr_9rem_9rem_11rem_auto] sm:items-end">
        <div className="space-y-1">
          <Label htmlFor="job-q">Search title, company or text</Label>
          <Input
            id="job-q"
            type="search"
            maxLength={200}
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              reset();
            }}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="job-source">Found on</Label>
          <Select
            id="job-source"
            value={source}
            onChange={(e) => {
              setSource(e.target.value as SourceKind | "");
              reset();
            }}
          >
            <option value="">Anywhere</option>
            {(Object.keys(SOURCE_LABELS) as SourceKind[]).map((k) => (
              <option key={k} value={k}>
                {SOURCE_LABELS[k]}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="job-remote">Work mode</Label>
          <Select
            id="job-remote"
            value={remote}
            onChange={(e) => {
              setRemote(e.target.value as RemoteMode | "");
              reset();
            }}
          >
            <option value="">Any</option>
            {(Object.keys(REMOTE_LABELS) as RemoteMode[]).map((k) => (
              <option key={k} value={k}>
                {REMOTE_LABELS[k]}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="job-sort">Order</Label>
          <Select
            id="job-sort"
            value={sort}
            onChange={(e) => {
              setSort(e.target.value as PostingSort);
              reset();
            }}
          >
            <option value="score">Best compatibility</option>
            <option value="recent">Newest</option>
          </Select>
        </div>
        <label className="flex h-10 items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={includeClosed}
            onChange={(e) => {
              setIncludeClosed(e.target.checked);
              reset();
            }}
          />
          Show closed
        </label>
      </div>
      <PresetPicker />
      {jobs.error && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {describeError(jobs.error)}
        </p>
      )}
      {jobs.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {jobs.data?.length === 0 && <p className="text-sm text-slate-500">No jobs here.</p>}
      <ul className="space-y-3">
        {jobs.data?.map((job) => (
          <li key={job.id}>
            <JobCard job={job} open={selected === job.id} onToggle={() => onSelect(selected === job.id ? null : job.id)} />
          </li>
        ))}
      </ul>
      {(offset > 0 || jobs.data?.length === PAGE_SIZE) && (
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            Previous
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={jobs.data?.length !== PAGE_SIZE}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next
          </Button>
        </div>
      )}
    </section>
  );
}

/** "Acme · Paris · Hybrid · Greenhouse" */
export function jobMeta(job: JobSummary): string {
  const parts = [job.company];
  if (job.location) parts.push(job.location);
  if (job.remote !== "unknown") parts.push(REMOTE_LABELS[job.remote]);
  if (job.employment_type) parts.push(job.employment_type);
  const sources = [...new Set(job.sources.map((s) => SOURCE_LABELS[s.source]))];
  parts.push(sources.join(", "));
  return parts.join(" · ");
}

const DECISION_LABELS: Record<Decision, string> = { new: "To review", shortlisted: "Shortlisted", dismissed: "Dismissed" };

function JobCard({ job, open, onToggle }: { job: JobSummary; open: boolean; onToggle: () => void }) {
  const update = useUpdateJob();
  const decide = (decision: Decision) => update.mutate({ id: job.id, decision });
  return (
    <Card className={cn("space-y-3", job.status === "closed" && "opacity-70")}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            className="text-left font-medium text-brand-700 hover:underline"
          >
            {job.title}
          </button>
          <p className="text-sm text-slate-600">{jobMeta(job)}</p>
          <div className="flex flex-wrap gap-1">
            {scoreText(job.match_score, job.match_confidence) && (
              <Badge tone={scoreTone(job.match_score)}>{scoreText(job.match_score, job.match_confidence)}</Badge>
            )}
            {job.decision !== "new" && (
              <Badge tone={job.decision === "shortlisted" ? "ok" : "neutral"}>{DECISION_LABELS[job.decision]}</Badge>
            )}
            {job.status === "closed" && <Badge tone="warn">No longer listed</Badge>}
            {job.sources.length > 1 && <Badge tone="info">Seen in {job.sources.length} places</Badge>}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="ghost"
            aria-pressed={job.starred}
            aria-label={job.starred ? "Unstar" : "Star"}
            disabled={update.isPending}
            onClick={() => update.mutate({ id: job.id, starred: !job.starred })}
          >
            {job.starred ? "★" : "☆"}
          </Button>
          {job.decision !== "shortlisted" && (
            <Button size="sm" variant="secondary" disabled={update.isPending} onClick={() => decide("shortlisted")}>
              Shortlist
            </Button>
          )}
          {job.decision !== "dismissed" && (
            <Button size="sm" variant="ghost" disabled={update.isPending} onClick={() => decide("dismissed")}>
              Dismiss
            </Button>
          )}
          {job.decision !== "new" && (
            <Button size="sm" variant="ghost" disabled={update.isPending} onClick={() => decide("new")}>
              Back to review
            </Button>
          )}
        </div>
      </div>
      {update.error && (
        <p role="alert" className="text-sm text-red-700">
          {describeError(update.error)}
        </p>
      )}
      {open && <JobDetail id={job.id} />}
    </Card>
  );
}

function JobDetail({ id }: { id: string }) {
  const job = useJob(id);
  if (job.isPending) return <p className="text-sm text-slate-500">Loading…</p>;
  if (job.error) return <p className="text-sm text-red-700">{describeError(job.error)}</p>;
  const apply = safeHref(job.data.apply_url);
  return (
    <div className="space-y-3 border-t border-slate-100 pt-3">
      <MatchPanel jobId={id} />
      <TrackPanel jobId={id} />
      <PreparePanel jobId={id} />
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
        <span>First seen {new Date(job.data.first_seen_at).toLocaleDateString()}</span>
        {job.data.posted_at && <span>Posted {new Date(job.data.posted_at).toLocaleDateString()}</span>}
        {job.data.sources.map((s, i) => {
          const href = safeHref(s.source_url);
          return href ? (
            <a key={i} href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-brand-700 underline">
              {SOURCE_LABELS[s.source]} page
            </a>
          ) : (
            <span key={i}>{SOURCE_LABELS[s.source]}</span>
          );
        })}
      </div>
      {/* Plain text only: descriptions come from third-party pages and are never rendered as HTML. */}
      <div className="max-h-[32rem] overflow-y-auto text-sm leading-relaxed whitespace-pre-wrap text-slate-800">
        {job.data.description}
      </div>
      {apply && (
        <p className="text-sm">
          <a href={apply} target="_blank" rel="noopener noreferrer nofollow" className="text-brand-700 underline">
            Open the job page
          </a>{" "}
          <span className="text-slate-500">(applications are never sent without your approval)</span>
        </p>
      )}
    </div>
  );
}

/** How the compatibility score weighs skills against your preferences. */
function PresetPicker() {
  const config = useMatchingConfig();
  const setPreset = useSetPreset();
  if (!config.data) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
      <Label htmlFor="match-preset">Compatibility weighs</Label>
      <Select
        id="match-preset"
        className="w-auto"
        value={config.data.preset}
        disabled={setPreset.isPending}
        onChange={(e) => setPreset.mutate(e.target.value as Preset)}
      >
        {config.data.presets.map((p) => (
          <option key={p.name} value={p.name}>
            {p.label}
          </option>
        ))}
      </Select>
      {setPreset.error && (
        <span role="alert" className="text-red-700">
          {describeError(setPreset.error)}
        </span>
      )}
    </div>
  );
}
