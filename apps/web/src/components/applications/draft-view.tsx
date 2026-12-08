"use client";

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import {
  diffLines,
  issuesByPath,
  move,
  pdfPath,
  removeAt,
  STATUS_LABELS,
  STATUS_TONES,
  useApprove,
  useDraft,
  useDraftAction,
  usePdfBlob,
  useSaveCv,
  useSaveLetter,
  useVersion,
  useVersions,
  type CvContent,
  type CvVersion,
  type DocKind,
  type DraftDetail,
  type DraftIssue,
  type LetterContent,
  type LetterVersion,
  type Line,
} from "@/lib/api/applications";
import { describeError } from "@/lib/api/client";
import { cn } from "@/lib/utils";

const SOURCE_LABELS = { fact: "Your background", profile: "Your profile", posting: "The job ad" } as const;

export function DraftView({ id }: { id: string }) {
  const draft = useDraft(id);
  const [tab, setTab] = useState<DocKind>("cv");
  if (draft.isPending) return <p className="text-sm text-slate-500">Loading…</p>;
  if (draft.error) return <p className="text-sm text-red-700">{describeError(draft.error)}</p>;
  const d = draft.data;
  const { cv, letter } = d;

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-xl font-semibold">
          {d.job_title} <span className="font-normal text-slate-500">at {d.company}</span>
        </h1>
        <Badge tone={STATUS_TONES[d.status]}>{STATUS_LABELS[d.status]}</Badge>
        <Link href="/applications" className="ml-auto text-sm text-brand-700 underline">
          All applications
        </Link>
      </header>
      <StatusNotice draft={d} />
      {cv && letter && (
        <>
          <ApprovalBar draft={d} cv={cv} letter={letter} />
          <div role="tablist" aria-label="Documents" className="flex gap-1 border-b border-slate-200">
            {(["cv", "letter"] as const).map((k) => (
              <button
                key={k}
                role="tab"
                aria-selected={tab === k}
                onClick={() => setTab(k)}
                className={cn(
                  "-mb-px border-b-2 px-4 py-2 text-sm",
                  tab === k ? "border-brand-600 font-medium text-brand-700" : "border-transparent text-slate-600",
                )}
              >
                {k === "cv" ? "CV" : "Cover letter"}
                <IssueCount version={k === "cv" ? cv : letter} />
              </button>
            ))}
          </div>
          <div role="tabpanel" className="grid gap-4 lg:grid-cols-2">
            {tab === "cv" ? (
              <CvEditor key={cv.id} draft={d} version={cv} />
            ) : (
              <LetterEditor key={letter.id} draft={d} version={letter} />
            )}
            <div className="space-y-4">
              <PdfPreview draftId={d.id} version={tab === "cv" ? cv : letter} />
              <VersionHistory key={(tab === "cv" ? cv : letter).id} draftId={d.id} kind={tab} current={tab === "cv" ? cv : letter} />
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function IssueCount({ version }: { version: CvVersion | LetterVersion }) {
  if (version.errors > 0) return <Badge tone="danger" className="ml-2">{version.errors}</Badge>;
  if (version.warnings > 0) return <Badge tone="warn" className="ml-2">{version.warnings}</Badge>;
  return null;
}

function StatusNotice({ draft }: { draft: DraftDetail }) {
  const retry = useDraftAction(draft.id, "retry");
  const reopen = useDraftAction(draft.id, "reopen");
  if (draft.status === "building") {
    return <p role="status" className="rounded-md bg-brand-50 p-3 text-sm">Preparing your CV and cover letter…</p>;
  }
  if (draft.status === "failed") {
    return (
      <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md bg-red-50 p-3 text-sm text-red-800">
        The documents could not be prepared{draft.error ? ` (${draft.error})` : ""}.
        <Button size="sm" variant="secondary" onClick={() => retry.mutate()} disabled={retry.isPending}>
          Try again
        </Button>
        {retry.error && <span>{describeError(retry.error)}</span>}
      </div>
    );
  }
  if (draft.status === "approved") {
    return (
      <div role="status" className="flex flex-wrap items-center gap-3 rounded-md bg-emerald-50 p-3 text-sm text-emerald-900">
        Approved{draft.approved_at ? ` on ${new Date(draft.approved_at).toLocaleString()}` : ""}. These exact versions are
        frozen. Nothing has been sent.
        <Button size="sm" variant="secondary" onClick={() => reopen.mutate()} disabled={reopen.isPending}>
          Edit again
        </Button>
        {reopen.error && <span>{describeError(reopen.error)}</span>}
      </div>
    );
  }
  if (draft.status === "discarded") {
    return <p className="rounded-md bg-slate-100 p-3 text-sm">This draft was discarded.</p>;
  }
  return null;
}

/** Approve exactly what is shown: the API checks the hashes we echo against the latest versions. */
function ApprovalBar({ draft, cv, letter }: { draft: DraftDetail; cv: CvVersion; letter: LetterVersion }) {
  const approve = useApprove(draft.id);
  const discard = useDraftAction(draft.id, "discard");
  const [ack, setAck] = useState(false);
  if (draft.status !== "review") return null;
  const errors = cv.errors + letter.errors;
  const warnings = cv.warnings + letter.warnings;
  const rendering = cv.render_status === "pending" || letter.render_status === "pending";
  const renderFailed = cv.render_status === "failed" || letter.render_status === "failed";
  const blocked = errors > 0 || rendering || renderFailed || (warnings > 0 && !ack);
  const reason =
    errors > 0
      ? `Fix ${errors} problem${errors > 1 ? "s" : ""} before approving.`
      : rendering
        ? "Waiting for the PDFs…"
        : renderFailed
          ? "A PDF could not be produced."
          : null;

  return (
    <Card className="flex flex-wrap items-center gap-3 p-4">
      {warnings > 0 && errors === 0 && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
          I checked the {warnings} warning{warnings > 1 ? "s" : ""} and the documents are accurate.
        </label>
      )}
      {reason && <span className="text-sm text-slate-600">{reason}</span>}
      <Button
        className="ml-auto"
        disabled={blocked || approve.isPending}
        onClick={() =>
          approve.mutate({
            cv_sha256: cv.content_sha256,
            letter_sha256: letter.content_sha256,
            acknowledge_warnings: ack,
          })
        }
      >
        Approve CV and letter
      </Button>
      <Button
        variant="danger"
        disabled={discard.isPending}
        onClick={() => {
          if (window.confirm("Discard this draft? Its versions are kept in the history.")) discard.mutate();
        }}
      >
        Discard
      </Button>
      {(approve.error ?? discard.error) && (
        <p role="alert" className="w-full text-sm text-red-700">
          {describeError(approve.error ?? discard.error)}
        </p>
      )}
    </Card>
  );
}

// --- editors -------------------------------------------------------------------------------------

function IssueList({ issues }: { issues: DraftIssue[] | undefined }) {
  if (!issues || issues.length === 0) return null;
  return (
    <ul className="mt-1 space-y-1">
      {issues.map((issue, i) => (
        <li
          key={`${issue.code}-${i}`}
          className={cn("text-xs", issue.severity === "error" ? "text-red-700" : "text-amber-800")}
        >
          {issue.severity === "error" ? "Error" : "Warning"}: {issue.message}
        </li>
      ))}
    </ul>
  );
}

function LineEditor({
  label,
  line,
  issues,
  readOnly,
  onChange,
  controls,
}: {
  label: string;
  line: Line;
  issues: DraftIssue[] | undefined;
  readOnly: boolean;
  onChange: (line: Line) => void;
  controls?: ReactNode;
}) {
  const kinds = [...new Set(line.sources.map((s) => s.kind))];
  return (
    <div className="space-y-1">
      <Textarea
        aria-label={label}
        value={line.text}
        readOnly={readOnly}
        rows={Math.max(2, Math.ceil(line.text.length / 70))}
        onChange={(e) => onChange({ ...line, text: e.target.value })}
        className={cn(issues?.some((i) => i.severity === "error") && "border-red-400")}
      />
      <div className="flex flex-wrap items-center gap-1 text-xs">
        {line.kind === "courtesy" ? (
          <Badge>Standard wording</Badge>
        ) : (
          kinds.map((k) => (
            <Badge key={k} tone="info" title={line.sources.map((s) => s.ref).join(", ")}>
              {SOURCE_LABELS[k]}
            </Badge>
          ))
        )}
        {line.origin === "edited" && <Badge tone="warn">Your wording</Badge>}
        {controls && <span className="ml-auto flex gap-1">{controls}</span>}
      </div>
      <IssueList issues={issues} />
    </div>
  );
}

function ItemControls({
  index,
  count,
  disabled,
  what,
  onMove,
  onRemove,
}: {
  index: number;
  count: number;
  disabled: boolean;
  what: string;
  onMove: (to: number) => void;
  onRemove: () => void;
}) {
  return (
    <>
      <Button size="sm" variant="ghost" aria-label={`Move ${what} up`} disabled={disabled || index === 0} onClick={() => onMove(index - 1)}>
        ↑
      </Button>
      <Button
        size="sm"
        variant="ghost"
        aria-label={`Move ${what} down`}
        disabled={disabled || index === count - 1}
        onClick={() => onMove(index + 1)}
      >
        ↓
      </Button>
      <Button size="sm" variant="ghost" aria-label={`Remove ${what}`} disabled={disabled} onClick={onRemove}>
        ✕
      </Button>
    </>
  );
}

function useDocument<T>(initial: T) {
  const [content, setContent] = useState<T>(initial);
  const dirty = useMemo(() => JSON.stringify(content) !== JSON.stringify(initial), [content, initial]);
  return { content, setContent, dirty, reset: () => setContent(initial) };
}

function SaveBar({
  dirty,
  pending,
  error,
  onSave,
  onReset,
  version,
}: {
  dirty: boolean;
  pending: boolean;
  error: unknown;
  onSave: () => void;
  onReset: () => void;
  version: CvVersion | LetterVersion;
}) {
  const docIssues = version.issues.filter((i) => !i.path || !/\[\d+\]|summary|greeting|closing/.test(i.path));
  return (
    <div className="sticky top-0 z-10 space-y-2 rounded-md border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span>
          Version {version.number}
          {version.edited ? " (edited by you)" : ""}
        </span>
        {dirty && <span className="text-amber-800">Unsaved changes: save to check them again.</span>}
        <span className="ml-auto flex gap-2">
          <Button size="sm" variant="secondary" disabled={!dirty || pending} onClick={onReset}>
            Undo changes
          </Button>
          <Button size="sm" disabled={!dirty || pending} onClick={onSave}>
            Save as new version
          </Button>
        </span>
      </div>
      {error !== null && error !== undefined && (
        <p role="alert" className="text-sm text-red-700">
          {describeError(error)}
        </p>
      )}
      {!dirty && <IssueList issues={docIssues} />}
    </div>
  );
}

function CvEditor({ draft, version }: { draft: DraftDetail; version: CvVersion }) {
  const doc = useDocument<CvContent>(version.content);
  const save = useSaveCv(draft.id);
  const readOnly = draft.status !== "review";
  const issues = doc.dirty ? new Map<string, DraftIssue[]>() : issuesByPath(version.issues);
  const c = doc.content;
  const set = (patch: Partial<CvContent>) => doc.setContent({ ...c, ...patch });

  return (
    <section aria-label="CV content" className="space-y-4">
      {!readOnly && (
        <SaveBar
          dirty={doc.dirty}
          pending={save.isPending}
          error={save.error}
          onSave={() => save.mutate(c)}
          onReset={doc.reset}
          version={version}
        />
      )}
      <Card className="space-y-1 p-4">
        <h2 className="font-semibold">{c.identity.name}</h2>
        <p className="text-xs text-slate-500">
          {[c.identity.headline, c.identity.location, c.identity.email, c.identity.phone].filter(Boolean).join(" · ")}
        </p>
        <p className="text-xs text-slate-500">Name and contact details come from your profile.</p>
      </Card>
      {c.summary && (
        <Card className="space-y-2 p-4">
          <h3 className="text-sm font-semibold">Summary</h3>
          <LineEditor
            label="Summary"
            line={c.summary}
            issues={issues.get("summary")}
            readOnly={readOnly}
            onChange={(summary) => set({ summary })}
            controls={
              !readOnly && (
                <Button size="sm" variant="ghost" aria-label="Remove summary" onClick={() => set({ summary: null })}>
                  ✕
                </Button>
              )
            }
          />
        </Card>
      )}
      <Card className="space-y-4 p-4">
        <h3 className="text-sm font-semibold">Experience</h3>
        {c.experiences.length === 0 && <p className="text-sm text-slate-500">None selected.</p>}
        {c.experiences.map((exp, i) => (
          <div key={exp.fact_id} className="space-y-2 border-t border-slate-100 pt-3 first:border-0 first:pt-0">
            <div className="flex items-baseline gap-2">
              <p className="text-sm font-medium">
                {exp.title} · {exp.company}
              </p>
              {!readOnly && (
                <span className="ml-auto flex gap-1">
                  <ItemControls
                    index={i}
                    count={c.experiences.length}
                    disabled={readOnly}
                    what={`${exp.title} at ${exp.company}`}
                    onMove={(to) => set({ experiences: move(c.experiences, i, to) })}
                    onRemove={() => set({ experiences: removeAt(c.experiences, i) })}
                  />
                </span>
              )}
            </div>
            {exp.bullets.map((b, j) => (
              <LineEditor
                key={j}
                label={`${exp.title} at ${exp.company}, point ${j + 1}`}
                line={b}
                issues={issues.get(`experiences[${i}].bullets[${j}]`)}
                readOnly={readOnly}
                onChange={(line) =>
                  set({
                    experiences: c.experiences.map((e, k) =>
                      k === i ? { ...e, bullets: e.bullets.map((x, m) => (m === j ? line : x)) } : e,
                    ),
                  })
                }
                controls={
                  !readOnly && (
                    <ItemControls
                      index={j}
                      count={exp.bullets.length}
                      disabled={readOnly}
                      what={`${exp.company} point ${j + 1}`}
                      onMove={(to) =>
                        set({ experiences: c.experiences.map((e, k) => (k === i ? { ...e, bullets: move(e.bullets, j, to) } : e)) })
                      }
                      onRemove={() =>
                        set({ experiences: c.experiences.map((e, k) => (k === i ? { ...e, bullets: removeAt(e.bullets, j) } : e)) })
                      }
                    />
                  )
                }
              />
            ))}
          </div>
        ))}
      </Card>
      {c.projects.length > 0 && (
        <Card className="space-y-4 p-4">
          <h3 className="text-sm font-semibold">Projects</h3>
          {c.projects.map((p, i) => (
            <div key={p.fact_id} className="space-y-2">
              <div className="flex items-baseline gap-2">
                <p className="text-sm font-medium">{p.name}</p>
                {!readOnly && (
                  <span className="ml-auto flex gap-1">
                    <ItemControls
                      index={i}
                      count={c.projects.length}
                      disabled={readOnly}
                      what={p.name}
                      onMove={(to) => set({ projects: move(c.projects, i, to) })}
                      onRemove={() => set({ projects: removeAt(c.projects, i) })}
                    />
                  </span>
                )}
              </div>
              {p.bullets.map((b, j) => (
                <LineEditor
                  key={j}
                  label={`${p.name} point ${j + 1}`}
                  line={b}
                  issues={issues.get(`projects[${i}].bullets[${j}]`)}
                  readOnly={readOnly}
                  onChange={(line) =>
                    set({
                      projects: c.projects.map((x, k) =>
                        k === i ? { ...x, bullets: x.bullets.map((y, m) => (m === j ? line : y)) } : x,
                      ),
                    })
                  }
                />
              ))}
            </div>
          ))}
        </Card>
      )}
      <Card className="space-y-3 p-4">
        <h3 className="text-sm font-semibold">Skills</h3>
        {c.skills.map((group, g) => (
          <div key={group.label}>
            <p className="text-xs text-slate-500">{group.label}</p>
            <ul className="mt-1 flex flex-wrap gap-1">
              {group.skills.map((s, k) => (
                <li key={s.fact_id} className="flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-sm">
                  {s.name}
                  {!readOnly && (
                    <button
                      aria-label={`Remove ${s.name}`}
                      className="text-slate-500 hover:text-red-700"
                      onClick={() =>
                        set({ skills: c.skills.map((x, i) => (i === g ? { ...x, skills: removeAt(x.skills, k) } : x)) })
                      }
                    >
                      ✕
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </Card>
      {c.education.length > 0 && (
        <Card className="space-y-2 p-4">
          <h3 className="text-sm font-semibold">Education</h3>
          {c.education.map((e, i) => (
            <div key={e.fact_id} className="flex items-baseline gap-2 text-sm">
              {[e.degree, e.field, e.institution].filter(Boolean).join(", ")}
              {!readOnly && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto"
                  aria-label={`Remove ${e.institution}`}
                  onClick={() => set({ education: removeAt(c.education, i) })}
                >
                  ✕
                </Button>
              )}
            </div>
          ))}
        </Card>
      )}
    </section>
  );
}

function LetterEditor({ draft, version }: { draft: DraftDetail; version: LetterVersion }) {
  const doc = useDocument<LetterContent>(version.content);
  const save = useSaveLetter(draft.id);
  const readOnly = draft.status !== "review";
  const issues = doc.dirty ? new Map<string, DraftIssue[]>() : issuesByPath(version.issues);
  const c = doc.content;
  const set = (patch: Partial<LetterContent>) => doc.setContent({ ...c, ...patch });

  return (
    <section aria-label="Cover letter content" className="space-y-4">
      {!readOnly && (
        <SaveBar
          dirty={doc.dirty}
          pending={save.isPending}
          error={save.error}
          onSave={() => save.mutate(c)}
          onReset={doc.reset}
          version={version}
        />
      )}
      <Card className="space-y-3 p-4">
        <p className="text-xs text-slate-500">
          {c.date} · {c.job_title} · {c.company}
        </p>
        <LineEditor
          label="Greeting"
          line={c.greeting}
          issues={issues.get("greeting")}
          readOnly={readOnly}
          onChange={(greeting) => set({ greeting })}
        />
        {c.paragraphs.map((para, i) => (
          <div key={i} className="space-y-2 border-t border-slate-100 pt-3">
            <div className="flex items-baseline">
              <p className="text-xs text-slate-500">Paragraph {i + 1}</p>
              {!readOnly && (
                <span className="ml-auto flex gap-1">
                  <ItemControls
                    index={i}
                    count={c.paragraphs.length}
                    disabled={readOnly}
                    what={`paragraph ${i + 1}`}
                    onMove={(to) => set({ paragraphs: move(c.paragraphs, i, to) })}
                    onRemove={() => set({ paragraphs: removeAt(c.paragraphs, i) })}
                  />
                </span>
              )}
            </div>
            {para.map((line, j) => (
              <LineEditor
                key={j}
                label={`Paragraph ${i + 1}, sentence ${j + 1}`}
                line={line}
                issues={issues.get(`paragraphs[${i}][${j}]`)}
                readOnly={readOnly}
                onChange={(l) =>
                  set({ paragraphs: c.paragraphs.map((p, k) => (k === i ? p.map((x, m) => (m === j ? l : x)) : p)) })
                }
                controls={
                  !readOnly && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Remove paragraph ${i + 1}, sentence ${j + 1}`}
                      onClick={() =>
                        set({ paragraphs: c.paragraphs.map((p, k) => (k === i ? removeAt(p, j) : p)).filter((p) => p.length > 0) })
                      }
                    >
                      ✕
                    </Button>
                  )
                }
              />
            ))}
          </div>
        ))}
        <div className="border-t border-slate-100 pt-3">
          <LineEditor
            label="Closing"
            line={c.closing}
            issues={issues.get("closing")}
            readOnly={readOnly}
            onChange={(closing) => set({ closing })}
          />
          <p className="mt-2 text-sm">{c.signature}</p>
        </div>
      </Card>
    </section>
  );
}

// --- preview and history ---------------------------------------------------------------------------

function PdfPreview({ draftId, version }: { draftId: string; version: CvVersion | LetterVersion }) {
  const ready = version.render_status === "ready";
  const pdf = usePdfBlob(draftId, ready ? version.id : null);
  const title = version.kind === "cv" ? "CV preview" : "Cover letter preview";
  return (
    <Card className="space-y-2 p-3">
      <div className="flex items-center gap-2 text-sm">
        <span className="font-medium">PDF</span>
        {version.pdf_pages ? <span className="text-slate-500">{version.pdf_pages} page{version.pdf_pages > 1 ? "s" : ""}</span> : null}
        {ready && (
          <a className="ml-auto text-brand-700 underline" href={pdfPath(draftId, version.id, true)}>
            Download
          </a>
        )}
      </div>
      {version.render_status === "pending" && <p className="text-sm text-slate-500">Producing the PDF…</p>}
      {version.render_status === "failed" && (
        <p role="alert" className="text-sm text-red-700">
          The PDF could not be produced ({version.render_error ?? "unknown error"}). Save again to retry.
        </p>
      )}
      {pdf.error && <p className="text-sm text-red-700">{pdf.error}</p>}
      {pdf.url && <iframe title={title} src={pdf.url} className="h-[75vh] w-full rounded border border-slate-200" />}
    </Card>
  );
}

function VersionHistory({ draftId, kind, current }: { draftId: string; kind: DocKind; current: CvVersion | LetterVersion }) {
  const versions = useVersions(draftId, kind);
  const [selected, setSelected] = useState<string | null>(null);
  const other = useVersion(draftId, selected);
  const changes = other.data && other.data.kind === kind ? diffLines(other.data.content, current.content) : null;

  if (!versions.data || versions.data.length < 2) return null;
  return (
    <Card className="space-y-2 p-3">
      <h3 className="text-sm font-medium">History</h3>
      <ul className="space-y-1 text-sm">
        {versions.data.map((v) => (
          <li key={v.id} className="flex items-center gap-2">
            <span>
              Version {v.number}
              {v.edited ? " (your edit)" : ""}
            </span>
            <span className="text-xs text-slate-500">{new Date(v.created_at).toLocaleString()}</span>
            {v.errors > 0 && <Badge tone="danger">{v.errors} errors</Badge>}
            {v.id === current.id ? (
              <Badge className="ml-auto">Current</Badge>
            ) : (
              <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setSelected(v.id)}>
                Compare
              </Button>
            )}
          </li>
        ))}
      </ul>
      {changes && (
        <div aria-label="Changes since the selected version" className="space-y-1 border-t border-slate-100 pt-2 text-sm">
          {changes.length === 0 && <p className="text-slate-500">No text changes (order or selection only).</p>}
          {changes.map((ch, i) => (
            <div key={i}>
              {ch.before !== undefined && <p className="bg-red-50 px-2 text-red-800 line-through">{ch.before}</p>}
              {ch.after !== undefined && <p className="bg-emerald-50 px-2 text-emerald-900">{ch.after}</p>}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
