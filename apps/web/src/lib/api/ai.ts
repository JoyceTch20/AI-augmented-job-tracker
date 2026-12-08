"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./client";

export type AiStatus = Schemas["AiStatusOut"];
export type ExtractionRun = Schemas["ExtractionRunOut"];

export const aiKeys = {
  status: ["ai-status"] as const,
  runs: ["extraction-runs"] as const,
};

/** Why a run failed, in the user's terms. */
export const RUN_ERRORS: Record<string, string> = {
  no_consent: "You withdrew your agreement before it ran.",
  budget_exceeded: "This month's AI budget is used up.",
  refused: "The AI declined to read this document.",
  too_long: "The CV is too long to read in one go.",
  invalid_output: "The AI's answer could not be used. Try again.",
  provider_unavailable: "The AI service is unavailable. Try again later.",
  not_configured: "AI features are not set up on this server.",
  text_unavailable: "The document's text is no longer available.",
  stale: "It stopped before finishing. Try again.",
  internal: "Something went wrong. Try again.",
};

export const isActive = (run: ExtractionRun | undefined) => run?.status === "queued" || run?.status === "running";

export function useAiStatus() {
  return useQuery({ queryKey: aiKeys.status, queryFn: async () => unwrap(await api.GET("/api/v1/ai/status")) });
}

export function useConsent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (a: { agree: boolean; noticeVersion: string }) =>
      a.agree
        ? unwrap(await api.PUT("/api/v1/ai/consent", { body: { notice_version: a.noticeVersion } }))
        : unwrap(await api.DELETE("/api/v1/ai/consent")),
    onSuccess: (status) => qc.setQueryData(aiKeys.status, status),
  });
}

export function useExtractionRuns() {
  return useQuery({
    queryKey: aiKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/extraction-runs", { params: { query: { limit: 50 } } })),
    // Live updates arrive over SSE; poll slowly as a fallback while one is in flight.
    refetchInterval: (query) => (query.state.data?.some(isActive) ? 5000 : false),
  });
}

/** The newest run for each document. */
export function latestRuns(runs: ExtractionRun[] | undefined): Map<string, ExtractionRun> {
  const latest = new Map<string, ExtractionRun>();
  for (const run of runs ?? []) if (!latest.has(run.document_id)) latest.set(run.document_id, run);
  return latest;
}

export function useStartExtraction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (documentId: string) =>
      unwrap(await api.POST("/api/v1/documents/{document_id}/extract", { params: { path: { document_id: documentId } } })),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: aiKeys.runs });
      void qc.invalidateQueries({ queryKey: aiKeys.status });
    },
  });
}
