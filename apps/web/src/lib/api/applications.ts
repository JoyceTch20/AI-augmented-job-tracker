"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, ApiError, unwrap, type Schemas } from "./client";

export type Draft = Schemas["DraftOut"];
export type DraftDetail = Schemas["DraftDetailOut"];
export type DraftStatus = Schemas["DraftStatus"];
export type CvVersion = Schemas["CvVersionOut"];
export type LetterVersion = Schemas["LetterVersionOut"];
export type VersionSummary = Schemas["DraftVersionSummaryOut"];
export type DraftIssue = Schemas["DraftIssueOut"];
export type CvContent = Schemas["CvContent"];
export type LetterContent = Schemas["LetterContent"];
export type Line = Schemas["Line"];
export type CvTemplate = Schemas["Template"];
export type DocKind = Schemas["DocKind"];
export type StartOptions = Schemas["DraftStartIn"];

export const draftKeys = {
  all: ["application-drafts"] as const,
  list: (jobId?: string) => ["application-drafts", "list", jobId ?? "all"] as const,
  one: (id: string) => ["application-drafts", "one", id] as const,
  versions: (id: string, kind: DocKind) => ["application-drafts", "versions", id, kind] as const,
  version: (id: string, versionId: string) => ["application-drafts", "version", id, versionId] as const,
  templates: ["cv-templates"] as const,
};

export const STATUS_LABELS: Record<DraftStatus, string> = {
  building: "Being prepared",
  review: "Waiting for your review",
  approved: "Approved",
  failed: "Failed",
  discarded: "Discarded",
};

export const STATUS_TONES = {
  building: "info",
  review: "warn",
  approved: "ok",
  failed: "danger",
  discarded: "neutral",
} as const satisfies Record<DraftStatus, string>;

/** Still changing on the server: the draft is being built or a PDF is being rendered. */
export function isBusy(draft: DraftDetail | undefined): boolean {
  if (!draft) return false;
  if (draft.status === "building") return true;
  return draft.cv?.render_status === "pending" || draft.letter?.render_status === "pending";
}

export function useCvTemplates() {
  return useQuery({
    queryKey: draftKeys.templates,
    staleTime: Infinity,
    queryFn: async () => unwrap(await api.GET("/api/v1/cv-templates")),
  });
}

export function useDrafts(jobId?: string) {
  return useQuery({
    queryKey: draftKeys.list(jobId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/application-drafts", { params: { query: jobId ? { job_id: jobId } : {} } })),
  });
}

export function useDraft(id: string) {
  return useQuery({
    queryKey: draftKeys.one(id),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/application-drafts/{draft_id}", { params: { path: { draft_id: id } } })),
    // A "builder.status" event refreshes it too; polling covers a dropped live connection.
    refetchInterval: (query) => (isBusy(query.state.data) ? 3000 : false),
  });
}

export function useVersions(id: string, kind: DocKind) {
  return useQuery({
    queryKey: draftKeys.versions(id, kind),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/application-drafts/{draft_id}/versions", {
          params: { path: { draft_id: id }, query: { kind } },
        }),
      ),
  });
}

export function useVersion(id: string, versionId: string | null) {
  return useQuery({
    queryKey: draftKeys.version(id, versionId ?? ""),
    enabled: versionId !== null,
    staleTime: Infinity, // versions never change
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/application-drafts/{draft_id}/versions/{version_id}", {
          params: { path: { draft_id: id, version_id: versionId ?? "" } },
        }),
      ),
  });
}

function useDraftMutation<V, R>(fn: (vars: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => void qc.invalidateQueries({ queryKey: draftKeys.all }),
  });
}

export function useStartDraft(jobId: string) {
  return useDraftMutation(async (body: StartOptions) =>
    unwrap(await api.POST("/api/v1/jobs/{job_id}/application-draft", { params: { path: { job_id: jobId } }, body })),
  );
}

export function useSaveCv(id: string) {
  return useDraftMutation(async (content: CvContent) =>
    unwrap(await api.PUT("/api/v1/application-drafts/{draft_id}/cv", { params: { path: { draft_id: id } }, body: { content } })),
  );
}

export function useSaveLetter(id: string) {
  return useDraftMutation(async (content: LetterContent) =>
    unwrap(
      await api.PUT("/api/v1/application-drafts/{draft_id}/letter", { params: { path: { draft_id: id } }, body: { content } }),
    ),
  );
}

export function useApprove(id: string) {
  return useDraftMutation(async (body: Schemas["DraftApproveIn"]) =>
    unwrap(await api.POST("/api/v1/application-drafts/{draft_id}/approve", { params: { path: { draft_id: id } }, body })),
  );
}

export function useDraftAction(id: string, action: "reopen" | "discard" | "retry") {
  return useDraftMutation(async () => {
    const opts = { params: { path: { draft_id: id } } };
    if (action === "reopen") return unwrap(await api.POST("/api/v1/application-drafts/{draft_id}/reopen", opts));
    if (action === "discard") return unwrap(await api.POST("/api/v1/application-drafts/{draft_id}/discard", opts));
    return unwrap(await api.POST("/api/v1/application-drafts/{draft_id}/retry", opts));
  });
}

export function pdfPath(draftId: string, versionId: string, download = false): string {
  const base = `/api/v1/application-drafts/${encodeURIComponent(draftId)}/versions/${encodeURIComponent(versionId)}/pdf`;
  return download ? `${base}?download=true` : base;
}

/**
 * The PDF as a same-origin blob: URL. Every response carries X-Frame-Options: DENY, so the PDF
 * route cannot be framed directly; a blob URL of the bytes we fetched can.
 */
export function usePdfBlob(draftId: string, versionId: string | null) {
  const [state, setState] = useState<{ key: string; url: string | null; error: string | null }>({
    key: "",
    url: null,
    error: null,
  });
  useEffect(() => {
    if (!versionId) return;
    let url: string | null = null;
    let cancelled = false;
    fetch(pdfPath(draftId, versionId), { credentials: "same-origin" })
      .then(async (r) => {
        if (!r.ok) throw new ApiError({ status: r.status, title: "PDF unavailable", code: "PDF_UNAVAILABLE" });
        const blob = await r.blob();
        if (blob.type !== "application/pdf") throw new Error("not a PDF");
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setState({ key: versionId, url, error: null });
      })
      .catch(() => {
        if (!cancelled) setState({ key: versionId, url: null, error: "The PDF could not be loaded." });
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [draftId, versionId]);
  // Until the new version's bytes arrive, show nothing rather than the previous PDF.
  return state.key === versionId ? state : { url: null, error: null };
}

// --- content helpers ------------------------------------------------------------------------------

/** Every line of a document with its path, the same paths the API uses in issues. */
export function linesOf(content: CvContent | LetterContent): [string, Line][] {
  const out: [string, Line][] = [];
  if ("experiences" in content) {
    if (content.summary) out.push(["summary", content.summary]);
    content.experiences.forEach((e, i) => e.bullets.forEach((b, j) => out.push([`experiences[${i}].bullets[${j}]`, b])));
    content.projects.forEach((p, i) => p.bullets.forEach((b, j) => out.push([`projects[${i}].bullets[${j}]`, b])));
  } else {
    out.push(["greeting", content.greeting]);
    content.paragraphs.forEach((para, i) => para.forEach((l, j) => out.push([`paragraphs[${i}][${j}]`, l])));
    out.push(["closing", content.closing]);
  }
  return out;
}

export type LineChange = { kind: "added" | "removed" | "changed"; before?: string; after?: string };

/**
 * What changed in the text between two versions, by line text (paths shift when lines move, so
 * text is the stable key). Moves alone are not reported.
 */
export function diffLines(before: CvContent | LetterContent, after: CvContent | LetterContent): LineChange[] {
  const a = linesOf(before).map(([, l]) => l.text);
  const b = linesOf(after).map(([, l]) => l.text);
  const removed = a.filter((t) => !b.includes(t));
  const added = b.filter((t) => !a.includes(t));
  const changes: LineChange[] = [];
  // Pair a removal with an addition at the same position as an edit of that line.
  const paired = Math.min(removed.length, added.length);
  for (let i = 0; i < paired; i++) changes.push({ kind: "changed", before: removed[i], after: added[i] });
  for (const t of removed.slice(paired)) changes.push({ kind: "removed", before: t });
  for (const t of added.slice(paired)) changes.push({ kind: "added", after: t });
  return changes;
}

/** Issues grouped by the path they point at ("" for document-wide ones). */
export function issuesByPath(issues: DraftIssue[]): Map<string, DraftIssue[]> {
  const map = new Map<string, DraftIssue[]>();
  for (const issue of issues) {
    const key = issue.path ?? "";
    map.set(key, [...(map.get(key) ?? []), issue]);
  }
  return map;
}

export function move<T>(list: T[], from: number, to: number): T[] {
  if (to < 0 || to >= list.length || from === to) return list;
  const copy = [...list];
  const [item] = copy.splice(from, 1);
  copy.splice(to, 0, item as T);
  return copy;
}

export function removeAt<T>(list: T[], index: number): T[] {
  return list.filter((_, i) => i !== index);
}
