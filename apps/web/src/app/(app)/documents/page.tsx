"use client";

import { useRef, useState, type FormEvent } from "react";

import { AiPanel, ExtractAction } from "@/components/documents/ai-extract";
import { DocumentStatus } from "@/components/documents/document-status";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { describeError } from "@/lib/api/client";
import {
  ACCEPT,
  downloadUrl,
  formatBytes,
  MAX_FILE_BYTES,
  useDeleteDocument,
  useDocuments,
  useDocumentText,
  useUploadDocument,
  type DocumentItem,
  type DocumentKind,
} from "@/lib/api/documents";

const KINDS: { value: DocumentKind; label: string; hint: string }[] = [
  { value: "cv", label: "CV", hint: "PDF, Word (.docx) or LaTeX (.tex)" },
  { value: "certificate", label: "Certificate or diploma", hint: "PDF or image" },
  { value: "evidence", label: "Proof of a project or achievement", hint: "PDF, Word or image" },
  { value: "other", label: "Other", hint: "PDF, Word or image" },
];

export default function DocumentsPage() {
  const documents = useDocuments();
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Documents</h1>
        <p className="text-sm text-slate-600">
          Your CVs, certificates and proofs. Each file is checked before use and only you can open it. Up to 10 MB per
          file and 200 MB in total.
        </p>
      </div>
      <Card>
        <UploadForm />
      </Card>
      <AiPanel />
      {documents.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {documents.data?.length === 0 && <p className="text-sm text-slate-500">No documents yet.</p>}
      <ul className="space-y-3">
        {documents.data?.map((d) => (
          <li key={d.id}>
            <DocumentCard document={d} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function tooLarge(file: File | undefined): string | null {
  return file && file.size > MAX_FILE_BYTES ? `This file is ${formatBytes(file.size)}: the limit is 10 MB.` : null;
}

function UploadForm() {
  const upload = useUploadDocument();
  const [kind, setKind] = useState<DocumentKind>("cv");
  const [title, setTitle] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const file = fileInput.current?.files?.[0];
    const problem = file ? tooLarge(file) : "Choose a file first.";
    setLocalError(problem);
    if (problem || !file) return;
    upload.mutate(
      { file, kind, title: title.trim() || undefined },
      {
        onSuccess: () => {
          setTitle("");
          if (fileInput.current) fileInput.current.value = "";
        },
      },
    );
  };

  return (
    <form onSubmit={submit} className="space-y-4">
      <h2 className="text-lg font-semibold">Add a document</h2>
      <div className="grid gap-4 sm:grid-cols-3">
        <div className="space-y-1">
          <Label htmlFor="doc-kind">Type</Label>
          <Select id="doc-kind" value={kind} onChange={(e) => setKind(e.target.value as DocumentKind)}>
            {KINDS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </Select>
          <p className="text-xs text-slate-500">{KINDS.find((k) => k.value === kind)?.hint}</p>
        </div>
        <div className="space-y-1">
          <Label htmlFor="doc-title">Name (optional)</Label>
          <Input id="doc-title" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="doc-file">File</Label>
          <input
            id="doc-file"
            ref={fileInput}
            type="file"
            accept={ACCEPT[kind]}
            className="block w-full text-sm file:mr-3 file:rounded-md file:border file:border-slate-300 file:bg-white file:px-3 file:py-2"
          />
        </div>
      </div>
      {(localError || upload.error) && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {localError ?? describeError(upload.error)}
        </p>
      )}
      <Button type="submit" disabled={upload.isPending}>
        {upload.isPending ? "Uploading…" : "Upload"}
      </Button>
    </form>
  );
}

function DocumentCard({ document: d }: { document: DocumentItem }) {
  const [showText, setShowText] = useState(false);
  const [showVersions, setShowVersions] = useState(false);
  const remove = useDeleteDocument();
  const newVersion = useUploadDocument();
  const versionInput = useRef<HTMLInputElement>(null);
  const v = d.current;
  const text = useDocumentText(d.id, v?.id ?? "", showText && !!v);
  const usable = v?.scan_status === "clean";

  const onNewVersion = () => {
    const file = versionInput.current?.files?.[0];
    if (!file || tooLarge(file)) return;
    newVersion.mutate({ file, kind: d.kind, documentId: d.id }, { onSettled: () => versionInput.current && (versionInput.current.value = "") });
  };

  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className="font-medium break-words">{d.title}</p>
          {v && (
            <p className="text-sm text-slate-600">
              {KINDS.find((k) => k.value === d.kind)?.label} · {v.filename} · {formatBytes(v.size_bytes)} · version {v.version_no} ·{" "}
              {new Date(v.created_at).toLocaleDateString()}
            </p>
          )}
          {v && <DocumentStatus version={v} />}
        </div>
        <div className="flex flex-wrap gap-1">
          {v && usable && (
            <a
              href={downloadUrl(d.id, v.id)}
              className="inline-flex h-8 items-center rounded-md px-3 text-sm font-medium text-slate-700 hover:bg-slate-100"
            >
              Download
            </a>
          )}
          {v?.text_status === "done" && (
            <Button size="sm" variant="ghost" onClick={() => setShowText((s) => !s)} aria-expanded={showText}>
              {showText ? "Hide text" : "View text"}
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => versionInput.current?.click()} disabled={newVersion.isPending}>
            {newVersion.isPending ? "Uploading…" : "New version"}
          </Button>
          <input
            ref={versionInput}
            type="file"
            accept={ACCEPT[d.kind]}
            className="hidden"
            aria-label={`New version of ${d.title}`}
            onChange={onNewVersion}
          />
          <Button
            size="sm"
            variant="ghost"
            className="text-red-700"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm(`Delete “${d.title}” and all its versions? This cannot be undone.`)) remove.mutate(d.id);
            }}
          >
            Delete
          </Button>
        </div>
      </div>
      <ExtractAction document={d} />
      {(newVersion.error || remove.error) && (
        <p role="alert" className="text-sm text-red-700">
          {describeError(newVersion.error ?? remove.error)}
        </p>
      )}
      {showText && (
        <div className="max-h-96 overflow-auto rounded-md bg-slate-50 p-3 text-sm whitespace-pre-wrap text-slate-800">
          {text.isPending ? "Loading…" : text.isError ? describeError(text.error) : text.data}
        </div>
      )}
      {d.versions.length > 1 && (
        <div>
          <Button size="sm" variant="ghost" onClick={() => setShowVersions((s) => !s)} aria-expanded={showVersions}>
            {showVersions ? "Hide earlier versions" : `Earlier versions (${d.versions.length - 1})`}
          </Button>
          {showVersions && (
            <ul className="mt-2 space-y-2 text-sm">
              {d.versions
                .filter((old) => old.id !== v?.id)
                .map((old) => (
                  <li key={old.id} className="flex flex-wrap items-center gap-2">
                    <span>
                      Version {old.version_no} · {old.filename} · {new Date(old.created_at).toLocaleDateString()}
                    </span>
                    <DocumentStatus version={old} />
                    {old.scan_status === "clean" && (
                      <a className="text-brand-700 underline" href={downloadUrl(d.id, old.id)}>
                        Download
                      </a>
                    )}
                  </li>
                ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}
