"use client";

import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { describeError } from "@/lib/api/client";
import { useImportText, useImportUrl, type Job } from "@/lib/api/jobs";

const MIN_TEXT = 50;

/** Add one job: from a link (read once, respecting robots.txt) or by pasting its text. */
export function ImportPanel({ onImported }: { onImported: (job: Job) => void }) {
  const [mode, setMode] = useState<"link" | "paste">("link");
  return (
    <Card className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Add a job</h2>
        <div role="tablist" aria-label="How to add a job" className="flex gap-1">
          {(["link", "paste"] as const).map((m) => (
            <Button
              key={m}
              role="tab"
              aria-selected={mode === m}
              size="sm"
              variant={mode === m ? "secondary" : "ghost"}
              onClick={() => setMode(m)}
            >
              {m === "link" ? "From a link" : "Paste the text"}
            </Button>
          ))}
        </div>
      </div>
      {mode === "link" ? <LinkForm onImported={onImported} /> : <PasteForm onImported={onImported} />}
    </Card>
  );
}

function Outcome({ created, error }: { created: boolean | undefined; error: unknown }) {
  if (error) {
    return (
      <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
        {describeError(error)}
      </p>
    );
  }
  if (created === undefined) return null;
  return (
    <p role="status" className="rounded-md bg-emerald-50 p-3 text-sm text-emerald-800">
      {created ? "Job added." : "You already had this job: it is shown below."}
    </p>
  );
}

function LinkForm({ onImported }: { onImported: (job: Job) => void }) {
  const importUrl = useImportUrl();
  const [url, setUrl] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    importUrl.mutate(url.trim(), {
      onSuccess: (result) => {
        setUrl("");
        onImported(result.job);
      },
    });
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="space-y-1">
        <Label htmlFor="job-url">Job page address</Label>
        <Input
          id="job-url"
          type="url"
          required
          maxLength={2000}
          value={url}
          placeholder="https://jobs.lever.co/acme/…"
          onChange={(e) => setUrl(e.target.value)}
        />
        <p className="text-xs text-slate-500">
          Company career pages and Greenhouse, Lever or Ashby links work best. Sites that forbid automated reading
          (LinkedIn, Indeed and similar) are not read: paste the text instead.
        </p>
      </div>
      <Outcome created={importUrl.data?.created} error={importUrl.error} />
      <Button type="submit" disabled={importUrl.isPending || !url.trim()}>
        {importUrl.isPending ? "Reading…" : "Add"}
      </Button>
    </form>
  );
}

function PasteForm({ onImported }: { onImported: (job: Job) => void }) {
  const importText = useImportText();
  const [form, setForm] = useState({ title: "", company: "", location: "", url: "", text: "" });
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));
  const short = form.text.trim().length < MIN_TEXT;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (short) return;
    importText.mutate(form, {
      onSuccess: (result) => {
        setForm({ title: "", company: "", location: "", url: "", text: "" });
        onImported(result.job);
      },
    });
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor="paste-title">Job title</Label>
          <Input id="paste-title" required maxLength={300} value={form.title} onChange={set("title")} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="paste-company">Company</Label>
          <Input id="paste-company" required maxLength={200} value={form.company} onChange={set("company")} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="paste-location">Location (optional)</Label>
          <Input id="paste-location" maxLength={200} value={form.location} onChange={set("location")} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="paste-url">Where you found it (optional)</Label>
          <Input id="paste-url" type="url" maxLength={2000} value={form.url} onChange={set("url")} />
        </div>
      </div>
      <div className="space-y-1">
        <Label htmlFor="paste-text">Job description</Label>
        <Textarea id="paste-text" required rows={8} maxLength={50000} value={form.text} onChange={set("text")} />
        {form.text && short && (
          <p className="text-xs text-slate-500">Paste the full description (at least {MIN_TEXT} characters).</p>
        )}
      </div>
      <Outcome created={importText.data?.created} error={importText.error} />
      <Button type="submit" disabled={importText.isPending || short}>
        Add
      </Button>
    </form>
  );
}
