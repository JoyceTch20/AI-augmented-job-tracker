"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ApprovalCard } from "@/components/approval-card";
import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { describeError } from "@/lib/api/client";
import { useDecideApproval } from "@/lib/api/hooks";
import {
  CHANNEL_LABELS,
  MESSAGE_STATUS_LABELS,
  MESSAGE_STATUS_TONES,
  SOURCE_LABELS,
  downloadEml,
  isEmail,
  isLocked,
  isSent,
  useApproval,
  useCreateMessage,
  useDeleteMessage,
  useEditMessage,
  useGmail,
  useMessage,
  useMessageAction,
  useMessages,
  useRecipients,
  type Channel,
  type Gmail,
  type MessageDetail,
} from "@/lib/api/outreach";

const LIMITS: Record<Channel, number> = {
  email: 20_000,
  follow_up: 20_000,
  linkedin_note: 300,
  linkedin_message: 8_000,
};
const LINKEDIN = /^https:\/\/([a-z]{2,3}\.)?linkedin\.com\/in\/[A-Za-z0-9_%-]{1,100}\/?$/;

export function OutreachPanel({ appId }: { appId: string }) {
  const messages = useMessages(appId);
  const gmail = useGmail();
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  return (
    <Card className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h2 className="font-medium">Reach out</h2>
          <p className="text-sm text-slate-600">
            Write to a recruiter about this job. Nothing is sent without your approval of the exact email, and
            LinkedIn messages are only copied for you to send yourself.
          </p>
        </div>
        {!creating && (
          <Button size="sm" variant="secondary" onClick={() => setCreating(true)}>
            New message
          </Button>
        )}
      </div>

      {creating && (
        <NewMessage
          appId={appId}
          onCancel={() => setCreating(false)}
          onCreated={(id) => {
            setCreating(false);
            setOpen(id);
          }}
        />
      )}

      {messages.error && <p className="text-sm text-red-700">{describeError(messages.error)}</p>}
      {messages.data && messages.data.length === 0 && !creating && (
        <p className="text-sm text-slate-500">No messages yet.</p>
      )}
      <ul className="space-y-2">
        {messages.data?.map((m) => (
          <li key={m.id} className="rounded-md border border-slate-200">
            <button
              type="button"
              className="flex w-full flex-wrap items-center gap-2 px-3 py-2 text-left text-sm"
              aria-expanded={open === m.id}
              onClick={() => setOpen(open === m.id ? null : m.id)}
            >
              <span className="font-medium">{CHANNEL_LABELS[m.channel]}</span>
              <span className="text-slate-600">
                {m.recipient_email ?? m.recipient_name ?? (m.linkedin_url ? "LinkedIn profile" : "No recipient yet")}
              </span>
              <Badge tone={MESSAGE_STATUS_TONES[m.status]}>{MESSAGE_STATUS_LABELS[m.status]}</Badge>
              <span className="ml-auto text-xs text-slate-500">{new Date(m.updated_at).toLocaleDateString()}</span>
            </button>
            {open === m.id && (
              <div className="border-t border-slate-200 p-3">
                <MessageEditor id={m.id} gmail={gmail.data} onDeleted={() => setOpen(null)} />
              </div>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function NewMessage({
  appId,
  onCancel,
  onCreated,
}: {
  appId: string;
  onCancel: () => void;
  onCreated: (id: string) => void;
}) {
  const recipients = useRecipients(appId);
  const create = useCreateMessage(appId);
  const [channel, setChannel] = useState<Channel>("email");
  const [language, setLanguage] = useState<"en" | "fr">("en");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [profile, setProfile] = useState("");

  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate(
      {
        channel,
        language,
        recipient_email: isEmail(channel) ? email || null : null,
        recipient_name: name || null,
        linkedin_url: isEmail(channel) ? null : profile || null,
      },
      { onSuccess: (m) => onCreated(m.id) },
    );
  }

  return (
    <form onSubmit={submit} className="grid gap-3 rounded-md bg-slate-50 p-3 sm:grid-cols-2">
      <div className="space-y-1">
        <Label htmlFor="o-channel">Kind of message</Label>
        <Select id="o-channel" value={channel} onChange={(e) => setChannel(e.target.value as Channel)}>
          {(Object.keys(CHANNEL_LABELS) as Channel[]).map((c) => (
            <option key={c} value={c}>
              {CHANNEL_LABELS[c]}
            </option>
          ))}
        </Select>
      </div>
      <div className="space-y-1">
        <Label htmlFor="o-language">Language</Label>
        <Select id="o-language" value={language} onChange={(e) => setLanguage(e.target.value as "en" | "fr")}>
          <option value="en">English</option>
          <option value="fr">French</option>
        </Select>
      </div>
      {isEmail(channel) ? (
        <div className="space-y-1 sm:col-span-2">
          <Label htmlFor="o-email">To (email address)</Label>
          <Input
            id="o-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="name@company.com"
            list="o-found"
          />
          <datalist id="o-found">
            {recipients.data?.map((r) => (
              <option key={r.email} value={r.email} />
            ))}
          </datalist>
          {recipients.data && recipients.data.length > 0 ? (
            <p className="text-xs text-slate-500">
              Found in the job posting:{" "}
              {recipients.data.map((r, i) => (
                <span key={r.email}>
                  {i > 0 && ", "}
                  <button type="button" className="underline" onClick={() => setEmail(r.email)}>
                    {r.email}
                  </button>
                </span>
              ))}
              . Not verified.
            </p>
          ) : (
            <p className="text-xs text-slate-500">
              The posting lists no address. CareerPilot never guesses one: type it if you know it.
            </p>
          )}
        </div>
      ) : (
        <div className="space-y-1 sm:col-span-2">
          <Label htmlFor="o-profile">Their LinkedIn profile (optional)</Label>
          <Input
            id="o-profile"
            type="url"
            value={profile}
            onChange={(e) => setProfile(e.target.value)}
            placeholder="https://www.linkedin.com/in/name"
          />
        </div>
      )}
      <div className="space-y-1 sm:col-span-2">
        <Label htmlFor="o-name">Their name (optional)</Label>
        <Input id="o-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />
      </div>
      {create.error && <p className="text-sm text-red-700 sm:col-span-2">{describeError(create.error)}</p>}
      <div className="flex gap-2 sm:col-span-2">
        <Button type="submit" size="sm" disabled={create.isPending}>
          Write a first draft
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

type Draft = {
  subject: string;
  body: string;
  recipient_email: string;
  recipient_name: string;
  linkedin_url: string;
  attach_documents: boolean;
};

function draftOf(m: MessageDetail): Draft {
  return {
    subject: m.subject ?? "",
    body: m.body,
    recipient_email: m.recipient_email ?? "",
    recipient_name: m.recipient_name ?? "",
    linkedin_url: m.linkedin_url ?? "",
    attach_documents: m.attach_documents,
  };
}

export function MessageEditor({
  id,
  gmail,
  onDeleted,
}: {
  id: string;
  gmail: Gmail | undefined;
  onDeleted: () => void;
}) {
  const message = useMessage(id);
  const edit = useEditMessage(id);
  const act = useMessageAction(id);
  const remove = useDeleteMessage();
  // Your edits, tied to the version they started from: a newer server version replaces them.
  const [edits, setEdits] = useState<{ version: string; draft: Draft } | null>(null);
  const [confirmSend, setConfirmSend] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const m = message.data;

  if (message.error) return <p className="text-sm text-red-700">{describeError(message.error)}</p>;
  if (!m) return <p className="text-sm text-slate-500">Loading…</p>;
  const draft = edits && edits.version === m.updated_at ? edits.draft : draftOf(m);

  const email = isEmail(m.channel);
  const editable = !isLocked(m.status) && !isSent(m.status);
  const saved = draftOf(m);
  const dirty = JSON.stringify(saved) !== JSON.stringify(draft);
  const errors = m.issues.filter((i) => i.severity === "error");
  const warnings = m.issues.filter((i) => i.severity === "warning");
  const canGmail = Boolean(gmail?.connected) && email && editable && !dirty && errors.length === 0;
  const error = edit.error ?? act.error ?? remove.error;
  const set = (patch: Partial<Draft>) => setEdits({ version: m.updated_at, draft: { ...draft, ...patch } });

  function save() {
    edit.mutate({
      subject: email ? draft.subject : null,
      body: draft.body,
      recipient_email: email ? draft.recipient_email : null,
      recipient_name: draft.recipient_name,
      linkedin_url: email ? null : draft.linkedin_url,
      attach_documents: email ? draft.attach_documents : null,
    });
  }

  async function copy() {
    if (!m) return;
    const text = email ? `${m.subject ?? ""}\n\n${m.body}` : m.body;
    await navigator.clipboard?.writeText(text);
    act.mutate("copied");
    setNote("Copied. Paste it where you send it.");
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge tone={MESSAGE_STATUS_TONES[m.status]}>{MESSAGE_STATUS_LABELS[m.status]}</Badge>
        {m.recipient_email && (
          <>
            <span>{m.recipient_email}</span>
            {m.recipient_source && <span className="text-xs text-slate-500">{SOURCE_LABELS[m.recipient_source]}</span>}
            <Badge tone="warn">Not verified</Badge>
          </>
        )}
        {m.sent_at && <span className="text-xs text-slate-500">sent {new Date(m.sent_at).toLocaleString()}</span>}
        {m.copied_at && !m.sent_at && (
          <span className="text-xs text-slate-500">copied {new Date(m.copied_at).toLocaleString()}</span>
        )}
      </div>

      {m.status === "failed" && m.last_error && (
        <p className="rounded-md bg-red-50 p-2 text-sm text-red-800">
          Not sent ({m.last_error}). Nothing left CareerPilot. You can edit and try again.
        </p>
      )}

      {email && (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor={`to-${id}`}>To</Label>
            <Input
              id={`to-${id}`}
              type="email"
              value={draft.recipient_email}
              disabled={!editable}
              onChange={(e) => set({ recipient_email: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`name-${id}`}>Their name</Label>
            <Input
              id={`name-${id}`}
              value={draft.recipient_name}
              disabled={!editable}
              onChange={(e) => set({ recipient_name: e.target.value })}
            />
          </div>
          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor={`subject-${id}`}>Subject</Label>
            <Input
              id={`subject-${id}`}
              value={draft.subject}
              disabled={!editable}
              maxLength={300}
              onChange={(e) => set({ subject: e.target.value })}
            />
          </div>
        </div>
      )}
      {!email && (
        <div className="space-y-1">
          <Label htmlFor={`li-${id}`}>Their LinkedIn profile</Label>
          <Input
            id={`li-${id}`}
            type="url"
            value={draft.linkedin_url}
            disabled={!editable}
            onChange={(e) => set({ linkedin_url: e.target.value })}
            placeholder="https://www.linkedin.com/in/name"
          />
        </div>
      )}
      <div className="space-y-1">
        <Label htmlFor={`body-${id}`}>Message</Label>
        <Textarea
          id={`body-${id}`}
          value={draft.body}
          disabled={!editable}
          rows={email ? 12 : 5}
          onChange={(e) => set({ body: e.target.value })}
        />
        <p
          className={`text-xs ${draft.body.length > LIMITS[m.channel] ? "text-red-700" : "text-slate-500"}`}
          aria-live="polite"
        >
          {draft.body.length} / {LIMITS[m.channel]} characters
        </p>
      </div>
      {email && (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={draft.attach_documents}
            disabled={!editable}
            onChange={(e) => set({ attach_documents: e.target.checked })}
          />
          Attach the approved CV and letter
          {m.attachments.length > 0 && <span className="text-xs text-slate-500">({m.attachments.join(", ")})</span>}
        </label>
      )}

      {dirty && <p className="text-xs text-slate-500">Unsaved changes. The checks below are for the saved version.</p>}
      {(errors.length > 0 || warnings.length > 0) && (
        <ul className="space-y-1 text-sm">
          {errors.map((i) => (
            <li key={i.code} className="rounded bg-red-50 px-2 py-1 text-red-800">
              {i.message}
            </li>
          ))}
          {warnings.map((i) => (
            <li key={i.code} className="rounded bg-amber-50 px-2 py-1 text-amber-900">
              {i.message}
            </li>
          ))}
        </ul>
      )}

      {error && <p className="text-sm text-red-700">{describeError(error)}</p>}
      {note && <p className="text-sm text-slate-600">{note}</p>}

      <div className="flex flex-wrap gap-2">
        {editable && dirty && (
          <Button size="sm" onClick={save} disabled={edit.isPending}>
            Save
          </Button>
        )}
        {!dirty && (
          <Button size="sm" variant="secondary" onClick={() => void copy()}>
            Copy text
          </Button>
        )}
        {!email && m.linkedin_url && LINKEDIN.test(m.linkedin_url) && (
          <a
            className="inline-flex h-8 items-center rounded-md px-3 text-sm text-brand-700 underline"
            href={m.linkedin_url}
            target="_blank"
            rel="noopener noreferrer"
          >
            Open their profile
          </a>
        )}
        {email && !dirty && m.mailto?.startsWith("mailto:") && errors.length === 0 && editable && (
          <a className="inline-flex h-8 items-center rounded-md px-3 text-sm text-brand-700 underline" href={m.mailto}>
            Open in my mail app
          </a>
        )}
        {email && !dirty && errors.length === 0 && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => void downloadEml(id).catch((e: unknown) => setNote(describeError(e)))}
          >
            Download .eml
          </Button>
        )}
        {canGmail && (
          <Button size="sm" variant="secondary" onClick={() => act.mutate("gmail-draft")} disabled={act.isPending}>
            Create a Gmail draft
          </Button>
        )}
        {canGmail && !confirmSend && (
          <Button size="sm" variant="secondary" onClick={() => setConfirmSend(true)}>
            Send with Gmail…
          </Button>
        )}
        {editable && !dirty && (
          <Button size="sm" variant="ghost" onClick={() => act.mutate("sent-manually")} disabled={act.isPending}>
            I sent it myself
          </Button>
        )}
        {!isLocked(m.status) && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => remove.mutate(id, { onSuccess: onDeleted })}
            disabled={remove.isPending}
          >
            Delete
          </Button>
        )}
      </div>

      {confirmSend && editable && (
        <div className="flex flex-wrap items-center gap-2 rounded-md bg-amber-50 p-3 text-sm">
          <span>
            You will see the exact email and approve it before anything is sent from {gmail?.account_email}.
          </span>
          <Button
            size="sm"
            onClick={() => act.mutate("send-request", { onSettled: () => setConfirmSend(false) })}
            disabled={act.isPending}
          >
            Review and approve
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirmSend(false)}>
            Cancel
          </Button>
        </div>
      )}

      {email && editable && !gmail?.connected && (
        <p className="text-xs text-slate-500">
          {gmail?.enabled ? (
            <>
              <Link className="underline" href="/settings/integrations">
                Connect Gmail
              </Link>{" "}
              to put this in your Gmail drafts or send it after your approval.
            </>
          ) : (
            "Gmail is not set up on this server: copy the text, open it in your mail app, or download it."
          )}
        </p>
      )}

      {m.status === "awaiting_approval" && m.approval_id && (
        <PendingApproval approvalId={m.approval_id} onWithdraw={() => act.mutate("cancel")} busy={act.isPending} />
      )}
    </div>
  );
}

function PendingApproval({ approvalId, onWithdraw, busy }: { approvalId: string; onWithdraw: () => void; busy: boolean }) {
  const approval = useApproval(approvalId);
  const decide = useDecideApproval();
  if (!approval.data) return null;
  const expired = approval.data.status === "expired";
  return (
    <div className="space-y-2">
      {expired ? (
        <p className="text-sm text-slate-600">The approval request expired. Withdraw it to edit the message again.</p>
      ) : (
        <ApprovalCard
          approval={approval.data}
          busy={decide.isPending}
          onDecide={(decision) => decide.mutate({ approval: approval.data, decision })}
        />
      )}
      {decide.error && <p className="text-sm text-red-700">{describeError(decide.error)}</p>}
      <Button size="sm" variant="ghost" onClick={onWithdraw} disabled={busy}>
        Withdraw the request and edit
      </Button>
    </div>
  );
}
