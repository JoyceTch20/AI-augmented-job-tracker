"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, request, unwrap, type Schemas } from "./client";

export type DocumentItem = Schemas["DocumentOut"];
export type DocumentVersion = Schemas["VersionOut"];
export type DocumentKind = Schemas["DocumentKind"];

export const documentKeys = {
  all: ["documents"] as const,
  text: (versionId: string) => ["documents", "text", versionId] as const,
};

/** Upload limits, mirrored from the API (which enforces them). */
export const MAX_FILE_BYTES = 10 * 1024 * 1024;
export const ACCEPT: Record<DocumentKind, string> = {
  cv: ".pdf,.docx,.tex",
  certificate: ".pdf,.png,.jpg,.jpeg",
  evidence: ".pdf,.docx,.png,.jpg,.jpeg",
  other: ".pdf,.docx,.png,.jpg,.jpeg",
};

/** True while the worker still has something to do for this version. */
export function isProcessing(v: DocumentVersion | null | undefined): boolean {
  return !!v && (v.scan_status === "pending" || (v.scan_status === "clean" && v.text_status === "pending"));
}

export function useDocuments() {
  return useQuery({
    queryKey: documentKeys.all,
    queryFn: async () => unwrap(await api.GET("/api/v1/documents")),
    // Live updates arrive over SSE; poll slowly as a fallback while something is processing.
    refetchInterval: (query) => (query.state.data?.some((d) => isProcessing(d.current)) ? 5000 : false),
  });
}

export function useUploadDocument() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (a: { file: File; kind: DocumentKind; title?: string; documentId?: string }) => {
      const form = new FormData();
      form.set("file", a.file);
      if (a.documentId) return request<DocumentItem>("POST", `/api/v1/documents/${a.documentId}/versions`, form);
      form.set("kind", a.kind);
      if (a.title) form.set("title", a.title);
      return request<DocumentItem>("POST", "/api/v1/documents", form);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: documentKeys.all }),
  });
}

export function useDeleteDocument() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<void>("DELETE", `/api/v1/documents/${id}`),
    onSettled: () => qc.invalidateQueries({ queryKey: documentKeys.all }),
  });
}

export function useDocumentText(documentId: string, versionId: string, enabled: boolean) {
  return useQuery({
    queryKey: documentKeys.text(versionId),
    enabled,
    staleTime: Infinity, // a version's text never changes
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/documents/{document_id}/versions/{version_id}/text", {
          params: { path: { document_id: documentId, version_id: versionId } },
        }),
      ).text,
  });
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export const downloadUrl = (documentId: string, versionId: string) =>
  `/api/v1/documents/${documentId}/versions/${versionId}/content`;
