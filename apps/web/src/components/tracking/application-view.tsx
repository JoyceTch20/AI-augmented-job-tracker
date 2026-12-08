"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { OutreachPanel } from "@/components/outreach/outreach-panel";
import { StatusBadge } from "@/components/tracking/pipeline";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { pdfPath } from "@/lib/api/applications";
import { describeError } from "@/lib/api/client";
import { useUploadDocument } from "@/lib/api/documents";
import { safeHref } from "@/lib/api/jobs";
import {
  ACTOR_LABELS,
  APP_STATUS_LABELS,
  CLOSE_REASON_LABELS,
  INTERVIEW_KIND_LABELS,
  OUTCOME_LABELS,
  PIPELINE,
  fromLocalInput,
  toLocalInput,
  useAddInterview,
  useAddNote,
  useDeleteInterview,
  useDeleteNote,
  useMoveStatus,
  usePackage,
  useSubmit,
  useUpdateInterview,
  useUpdateNote,
  type ApplicationDetail,
  type AppStatus,
  type CloseReason,
  type Interview,
  type InterviewKind,
  type InterviewOutcome,
  type Note,
} from "@/lib/api/tracking";

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

export function ApplicationView({ app }: { app: ApplicationDetail }) {
  const apply = safeHref(app.job.apply_url);
  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <p className="text-sm">
          <Link href="/pipeline" className="text-brand-700 underline">
            Applications
          </Link>
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{app.job.title}</h1>
          <StatusBadge status={app.status} />
        </div>
        <p className="text-slate-600">
          {app.job.company}
          {app.job.location ? ` · ${app.job.location}` : ""}
          {!app.job.open && " · the posting is no longer listed"}
        </p>
        <p className="text-xs text-slate-500">
          Tracked since {day(app.created_at)}
          {app.submitted_at && ` · applied on ${day(app.submitted_at)}`}
          {app.close_reason && ` · closed: ${CLOSE_REASON_LABELS[app.close_reason]}`}
          {apply && (
            <>
              {" · "}
              <a href={apply} target="_blank" rel="noopener noreferrer nofollow" className="text-brand-700 underline">
                Apply link
              </a>
            </>
          )}
        </p>
      </header>

      <StatusActions app={app} />
      {(app.can_submit || app.submitted_at) && <PackagePanel app={app} />}
      {app.can_submit && <SubmissionForm app={app} />}
      {app.submitted_at && <SubmissionSummary app={app} />}
      <OutreachPanel appId={app.id} />
      <Interviews app={app} />
      <Notes app={app} />
      <History app={app} />
    </div>
  );
}

// --- status -------------------------------------------------------------------------------

function StatusActions({ app }: { app: ApplicationDetail }) {
  const move = useMoveStatus(app.id);
  const [closing, setClosing] = useState(false);
  const [reason, setReason] = useState<CloseReason>("not_applying");
  const [forcing, setForcing] = useState(false);
  const [target, setTarget] = useState<AppStatus>("qualified");
  const [why, setWhy] = useState("");
  const simple = app.next_moves.filter((s) => s !== "closed");

  return (
    <Card className="space-y-3">
      <h2 className="font-medium">Status</h2>
      <div className="flex flex-wrap gap-2">
        {simple.map((s) => (
          <Button key={s} size="sm" variant="secondary" disabled={move.isPending} onClick={() => move.mutate({ status: s, force: false })}>
            Mark as {APP_STATUS_LABELS[s].toLowerCase()}
          </Button>
        ))}
        {app.next_moves.includes("closed") && (
          <Button size="sm" variant="ghost" onClick={() => setClosing((v) => !v)} aria-expanded={closing}>
            Close…
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => setForcing((v) => !v)} aria-expanded={forcing}>
          Correct the status…
        </Button>
      </div>
      {app.next_moves.length === 0 && !forcing && (
        <p className="text-sm text-slate-600">This application is closed. Use “Correct the status” to reopen it.</p>
      )}
      {closing && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            move.mutate({ status: "closed", close_reason: reason, force: false }, { onSuccess: () => setClosing(false) });
          }}
        >
          <div>
            <Label htmlFor="close-reason">Why is it closed?</Label>
            <Select id="close-reason" value={reason} onChange={(e) => setReason(e.target.value as CloseReason)}>
              {Object.entries(CLOSE_REASON_LABELS).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </Select>
          </div>
          <Button type="submit" size="sm" disabled={move.isPending}>
            Close the application
          </Button>
        </form>
      )}
      {forcing && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            move.mutate(
              {
                status: target,
                force: true,
                reason: why,
                close_reason: target === "closed" ? "other" : null,
              },
              { onSuccess: () => { setForcing(false); setWhy(""); } },
            );
          }}
        >
          <div>
            <Label htmlFor="force-status">Set the status to</Label>
            <Select id="force-status" value={target} onChange={(e) => setTarget(e.target.value as AppStatus)}>
              {PIPELINE.filter((s) => s !== app.status).map((s) => (
                <option key={s} value={s}>
                  {APP_STATUS_LABELS[s]}
                </option>
              ))}
            </Select>
          </div>
          <div className="min-w-60 flex-1">
            <Label htmlFor="force-reason">Reason (kept in the history)</Label>
            <Input id="force-reason" value={why} required minLength={3} maxLength={500} onChange={(e) => setWhy(e.target.value)} />
          </div>
          <Button type="submit" size="sm" disabled={move.isPending}>
            Change status
          </Button>
        </form>
      )}
      {move.error && (
        <p role="alert" className="text-sm text-red-700">
          {describeError(move.error)}
        </p>
      )}
    </Card>
  );
}

// --- package ------------------------------------------------------------------------------

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      aria-label={`Copy ${label}`}
      onClick={() =>
        void navigator.clipboard?.writeText(text).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        })
      }
    >
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

function PackagePanel({ app }: { app: ApplicationDetail }) {
  const pkg = usePackage(app.id);
  if (pkg.isPending) return <Card className="text-sm text-slate-500">Loading the application package…</Card>;
  if (pkg.error) return <Card className="text-sm text-red-700">{describeError(pkg.error)}</Card>;
  const p = pkg.data;
  const web = safeHref(p.method.url);
  const mail = p.method.url?.startsWith("mailto:") ? p.method.url.slice(7) : null;
  return (
    <Card className="space-y-4">
      <div>
        <h2 className="font-medium">Application package</h2>
        <p className="text-sm text-slate-600">
          Everything to apply yourself. CareerPilot does not submit anything for you.
        </p>
      </div>
      <section aria-labelledby="pkg-check">
        <h3 id="pkg-check" className="text-sm font-medium">
          Checklist
        </h3>
        <ul className="mt-1 space-y-1 text-sm">
          {p.checklist.map((c) => (
            <li key={c.key} className="flex gap-2">
              <span aria-hidden className={c.done ? "text-emerald-600" : "text-slate-400"}>
                {c.done ? "✓" : "○"}
              </span>
              <span>
                {c.label}
                <span className="sr-only">{c.done ? " (done)" : " (to do)"}</span>
              </span>
            </li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="pkg-how">
        <h3 id="pkg-how" className="text-sm font-medium">
          How to apply
        </h3>
        <p className="text-xs text-slate-500">{p.method.reason}</p>
        <ol className="mt-1 list-decimal space-y-0.5 pl-5 text-sm">
          {p.instructions.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ol>
        {web && (
          <a href={web} target="_blank" rel="noopener noreferrer nofollow" className="mt-2 inline-block text-sm font-medium text-brand-700 underline">
            Open the application page
          </a>
        )}
        {mail && <p className="mt-2 text-sm">Send to: <span className="font-mono">{mail}</span> <CopyButton text={mail} label="email address" /></p>}
      </section>
      <section aria-labelledby="pkg-docs">
        <h3 id="pkg-docs" className="text-sm font-medium">
          Documents
        </h3>
        {p.draft && (p.draft.cv || p.draft.letter) ? (
          <ul className="mt-1 space-y-1 text-sm">
            {[["CV", p.draft.cv], ["Cover letter", p.draft.letter]].map(([label, doc]) =>
              doc && typeof doc === "object" ? (
                <li key={label as string} className="flex flex-wrap items-center gap-2">
                  <span>
                    {label as string}, version {doc.number}
                    {p.draft?.status !== "approved" && " (not approved yet)"}
                  </span>
                  {doc.pdf_ready && p.draft ? (
                    <a href={pdfPath(p.draft.id, doc.version_id, true)} className="text-brand-700 underline">
                      Download PDF
                    </a>
                  ) : (
                    <span className="text-xs text-slate-500">PDF not ready</span>
                  )}
                </li>
              ) : null,
            )}
          </ul>
        ) : (
          <p className="text-sm text-slate-600">
            No CV or letter made here for this job. Prepare them from the{" "}
            <Link href="/jobs" className="text-brand-700 underline">
              job
            </Link>
            , or use your own.
          </p>
        )}
        {p.draft && (
          <Link href={`/applications/${p.draft.id}`} className="mt-1 inline-block text-sm text-brand-700 underline">
            Open the CV and letter
          </Link>
        )}
      </section>
      <section aria-labelledby="pkg-answers">
        <h3 id="pkg-answers" className="text-sm font-medium">
          Answers for the form
        </h3>
        <p className="text-xs text-slate-500">
          Taken only from your profile. Anything missing stays empty here: add it in{" "}
          <Link href="/profile" className="underline">
            Profile
          </Link>
          .
        </p>
        <dl className="mt-2 divide-y divide-slate-100 text-sm">
          {p.answers.map((a) => (
            <div key={a.key} className="flex flex-wrap items-center gap-2 py-1.5">
              <dt className="w-56 text-slate-600">{a.label}</dt>
              <dd className="flex flex-1 items-center gap-2">
                {a.value ? (
                  <>
                    <span className="break-all">{a.value}</span>
                    <CopyButton text={a.value} label={a.label} />
                  </>
                ) : (
                  <span className="text-slate-400 italic">Not set</span>
                )}
              </dd>
            </div>
          ))}
        </dl>
      </section>
    </Card>
  );
}

// --- submission ---------------------------------------------------------------------------

function SubmissionForm({ app }: { app: ApplicationDetail }) {
  const submit = useSubmit(app.id);
  const upload = useUploadDocument();
  const approved = app.draft?.status === "approved";
  const [usedDraft, setUsedDraft] = useState(approved);
  const [date, setDate] = useState(() => toLocalInput(new Date().toISOString()));
  const [note, setNote] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    let evidence: string | null = null;
    if (file) {
      const doc = await upload.mutateAsync({ file, kind: "evidence", title: `Proof: ${app.job.company}` });
      evidence = doc.id;
    }
    const out = await submit.mutateAsync({
      documents_used: usedDraft ? "approved_draft" : "own",
      submitted_at: fromLocalInput(date),
      evidence_document_id: evidence,
      note: note.trim() || null,
    });
    setWarnings(out.warnings);
  };

  const error = upload.error ?? submit.error;
  return (
    <Card>
      <form className="space-y-3" onSubmit={(e) => void onSubmit(e).catch(() => undefined)} aria-labelledby="submit-title">
        <div>
          <h2 id="submit-title" className="font-medium">
            I applied
          </h2>
          <p className="text-sm text-slate-600">
            Once you have applied on the employer’s site or by email, record it here.
          </p>
        </div>
        <fieldset className="space-y-1 text-sm">
          <legend className="font-medium">Documents you sent</legend>
          <label className="flex items-center gap-2">
            <input type="radio" name="docs" checked={usedDraft} disabled={!approved} onChange={() => setUsedDraft(true)} />
            The CV and letter approved here{!approved && " (none approved yet)"}
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" name="docs" checked={!usedDraft} onChange={() => setUsedDraft(false)} />
            My own documents
          </label>
        </fieldset>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label htmlFor="submitted-at">When</Label>
            <Input id="submitted-at" type="datetime-local" value={date} required onChange={(e) => setDate(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="evidence">Proof (optional): screenshot or PDF</Label>
            <Input
              id="evidence"
              type="file"
              accept="image/png,image/jpeg,application/pdf"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </div>
        </div>
        <div>
          <Label htmlFor="submit-note">Note (optional)</Label>
          <Input id="submit-note" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
        </div>
        <Button type="submit" disabled={submit.isPending || upload.isPending}>
          {upload.isPending ? "Uploading the proof…" : "Mark as submitted"}
        </Button>
        {error && (
          <p role="alert" className="text-sm text-red-700">
            {describeError(error)}
          </p>
        )}
        {warnings.map((w) => (
          <p key={w} role="status" className="text-sm text-amber-800">
            {w}
          </p>
        ))}
      </form>
    </Card>
  );
}

function SubmissionSummary({ app }: { app: ApplicationDetail }) {
  return (
    <Card className="space-y-1 text-sm">
      <h2 className="font-medium">Submitted</h2>
      <p>
        {app.submitted_at && when(app.submitted_at)} ·{" "}
        {app.documents_used === "approved_draft" ? "with the CV and letter approved here" : "with your own documents"}
      </p>
      {app.submission_note && <p className="text-slate-600">{app.submission_note}</p>}
      {app.evidence_document_id && (
        <p>
          Proof saved in{" "}
          <Link href="/documents" className="text-brand-700 underline">
            Documents
          </Link>
          .
        </p>
      )}
    </Card>
  );
}

// --- interviews ---------------------------------------------------------------------------

function Interviews({ app }: { app: ApplicationDetail }) {
  const add = useAddInterview(app.id);
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState("");
  const [kind, setKind] = useState<InterviewKind>("video");
  const [names, setNames] = useState("");
  const [where, setWhere] = useState("");
  const closed = app.status === "closed";

  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="font-medium">Interviews</h2>
        {!closed && (
          <Button size="sm" variant="secondary" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
            Add an interview
          </Button>
        )}
      </div>
      {open && (
        <form
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate(
              {
                scheduled_at: fromLocalInput(at),
                kind,
                location: where.trim() || null,
                interviewers: names
                  .split(",")
                  .map((n) => n.trim())
                  .filter(Boolean)
                  .map((name) => ({ name })),
              },
              { onSuccess: () => { setOpen(false); setAt(""); setNames(""); setWhere(""); } },
            );
          }}
        >
          <div>
            <Label htmlFor="iv-at">Date and time</Label>
            <Input id="iv-at" type="datetime-local" required value={at} onChange={(e) => setAt(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="iv-kind">Type</Label>
            <Select id="iv-kind" value={kind} onChange={(e) => setKind(e.target.value as InterviewKind)}>
              {Object.entries(INTERVIEW_KIND_LABELS).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <Label htmlFor="iv-who">With (names, separated by commas)</Label>
            <Input id="iv-who" value={names} onChange={(e) => setNames(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="iv-where">Where or link</Label>
            <Input id="iv-where" value={where} maxLength={300} onChange={(e) => setWhere(e.target.value)} />
          </div>
          <div className="sm:col-span-2">
            <Button type="submit" size="sm" disabled={add.isPending}>
              Save the interview
            </Button>
            {app.status === "submitted" && (
              <span className="ml-2 text-xs text-slate-500">The application will move to “Interviewing”.</span>
            )}
          </div>
        </form>
      )}
      {add.error && <p role="alert" className="text-sm text-red-700">{describeError(add.error)}</p>}
      {app.interviews.length === 0 ? (
        <p className="text-sm text-slate-600">No interview yet.</p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {app.interviews.map((i) => (
            <InterviewRow key={i.id} interview={i} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function InterviewRow({ interview }: { interview: Interview }) {
  const update = useUpdateInterview();
  const remove = useDeleteInterview();
  const [notes, setNotes] = useState(interview.notes ?? "");
  return (
    <li className="space-y-2 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{when(interview.scheduled_at)}</span>
        <span className="text-slate-600">{INTERVIEW_KIND_LABELS[interview.kind]}</span>
        {interview.interviewers.length > 0 && (
          <span className="text-slate-600">with {interview.interviewers.map((p) => p.name).join(", ")}</span>
        )}
        {interview.location && <span className="text-slate-500">· {interview.location}</span>}
        <div className="ml-auto flex items-center gap-2">
          <Label htmlFor={`outcome-${interview.id}`} className="sr-only">
            Outcome
          </Label>
          <Select
            id={`outcome-${interview.id}`}
            value={interview.outcome}
            onChange={(e) => update.mutate({ id: interview.id, body: { outcome: e.target.value as InterviewOutcome } })}
          >
            {Object.entries(OUTCOME_LABELS).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </Select>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              if (window.confirm("Delete this interview?")) remove.mutate(interview.id);
            }}
          >
            Delete
          </Button>
        </div>
      </div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          update.mutate({ id: interview.id, body: { notes } });
        }}
      >
        <Label htmlFor={`iv-notes-${interview.id}`} className="sr-only">
          Interview notes
        </Label>
        <Textarea
          id={`iv-notes-${interview.id}`}
          rows={2}
          maxLength={5000}
          placeholder="Notes: questions asked, people met, next steps"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
        <Button type="submit" size="sm" variant="secondary" disabled={update.isPending || notes === (interview.notes ?? "")}>
          Save
        </Button>
      </form>
    </li>
  );
}

// --- notes --------------------------------------------------------------------------------

function Notes({ app }: { app: ApplicationDetail }) {
  const add = useAddNote(app.id);
  const [body, setBody] = useState("");
  return (
    <Card className="space-y-3">
      <h2 className="font-medium">Notes</h2>
      <form
        className="space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (body.trim()) add.mutate(body, { onSuccess: () => setBody("") });
        }}
      >
        <Label htmlFor="new-note" className="sr-only">
          New note
        </Label>
        <Textarea id="new-note" rows={2} maxLength={5000} placeholder="Add a note" value={body} onChange={(e) => setBody(e.target.value)} />
        <Button type="submit" size="sm" disabled={add.isPending || !body.trim()}>
          Add note
        </Button>
      </form>
      {add.error && <p role="alert" className="text-sm text-red-700">{describeError(add.error)}</p>}
      <ul className="space-y-2">
        {[...app.notes].reverse().map((n) => (
          <NoteRow key={n.id} note={n} />
        ))}
      </ul>
    </Card>
  );
}

function NoteRow({ note }: { note: Note }) {
  const update = useUpdateNote();
  const remove = useDeleteNote();
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState(note.body);
  return (
    <li className="rounded-md bg-slate-50 p-3 text-sm">
      {editing ? (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            update.mutate({ id: note.id, body }, { onSuccess: () => setEditing(false) });
          }}
        >
          <Label htmlFor={`note-${note.id}`} className="sr-only">
            Edit note
          </Label>
          <Textarea id={`note-${note.id}`} rows={2} maxLength={5000} value={body} onChange={(e) => setBody(e.target.value)} />
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={!body.trim()}>
              Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => { setEditing(false); setBody(note.body); }}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <>
          <p className="whitespace-pre-wrap">{note.body}</p>
          <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
            {when(note.created_at)}
            {note.updated_at !== note.created_at && " (edited)"}
            <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                if (window.confirm("Delete this note?")) remove.mutate(note.id);
              }}
            >
              Delete
            </Button>
          </div>
        </>
      )}
    </li>
  );
}

// --- history ------------------------------------------------------------------------------

function History({ app }: { app: ApplicationDetail }) {
  return (
    <Card>
      <h2 className="font-medium">History</h2>
      <ol className="mt-2 space-y-2 border-l border-slate-200 pl-4 text-sm">
        {[...app.history].reverse().map((e) => (
          <li key={e.id}>
            <span className="font-medium">
              {e.from_status ? `${APP_STATUS_LABELS[e.from_status]} → ` : "Started tracking: "}
              {APP_STATUS_LABELS[e.to_status]}
            </span>
            <span className="text-slate-500">
              {" "}
              · {ACTOR_LABELS[e.actor]} · {when(e.created_at)}
            </span>
            {e.forced && <span className="ml-1 rounded bg-amber-100 px-1 text-xs text-amber-800">corrected</span>}
            {e.reason && <p className="text-slate-600">{e.reason}</p>}
          </li>
        ))}
      </ol>
    </Card>
  );
}
