"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./client";

export type Application = Schemas["ApplicationOut"];
export type ApplicationDetail = Schemas["ApplicationDetailOut"];
export type AppStatus = Schemas["Status"];
export type CloseReason = Schemas["CloseReason"];
export type HistoryEvent = Schemas["EventOut"];
export type Interview = Schemas["InterviewOut"];
export type InterviewIn = Schemas["InterviewIn"];
export type InterviewPatch = Schemas["InterviewPatchIn"];
export type InterviewKind = Schemas["InterviewKind"];
export type InterviewOutcome = Schemas["InterviewOutcome"];
export type Note = Schemas["NoteOut"];
export type Package = Schemas["PackageOut"];
export type Stats = Schemas["StatsOut"];
export type Upcoming = Schemas["UpcomingOut"];
export type SubmissionIn = Schemas["SubmissionIn"];
export type StatusIn = Schemas["StatusIn"];

export const trackingKeys = {
  all: ["applications"] as const,
  list: (filter: string) => ["applications", "list", filter] as const,
  one: (id: string) => ["applications", "one", id] as const,
  package: (id: string) => ["applications", "package", id] as const,
  stats: ["applications", "stats"] as const,
  upcoming: ["applications", "upcoming"] as const,
};

/** Pipeline order, as shown in the board and the funnel. */
export const PIPELINE: AppStatus[] = [
  "qualified",
  "documents_generated",
  "awaiting_user_validation",
  "ready_to_apply",
  "manual_action_required",
  "submitted",
  "interview",
  "offer_received",
  "rejected",
  "closed",
];

export const APP_STATUS_LABELS: Record<AppStatus, string> = {
  qualified: "Shortlisted",
  documents_generated: "Documents being made",
  awaiting_user_validation: "Documents to review",
  ready_to_apply: "Ready to apply",
  manual_action_required: "Needs you",
  submitted: "Applied",
  interview: "Interviewing",
  offer_received: "Offer",
  rejected: "Rejected",
  closed: "Closed",
};

export const APP_STATUS_TONES = {
  qualified: "neutral",
  documents_generated: "info",
  awaiting_user_validation: "warn",
  ready_to_apply: "ok",
  manual_action_required: "warn",
  submitted: "info",
  interview: "info",
  offer_received: "ok",
  rejected: "danger",
  closed: "neutral",
} as const satisfies Record<AppStatus, string>;

export const CLOSE_REASON_LABELS: Record<CloseReason, string> = {
  accepted_offer: "I accepted an offer",
  declined_offer: "I declined the offer",
  withdrew: "I withdrew",
  no_response: "No response",
  not_applying: "Not applying after all",
  other: "Other",
};

export const INTERVIEW_KIND_LABELS: Record<InterviewKind, string> = {
  phone: "Phone",
  video: "Video",
  onsite: "On site",
  technical: "Technical",
  hr: "HR",
  other: "Other",
};

export const OUTCOME_LABELS: Record<InterviewOutcome, string> = {
  pending: "Coming up",
  passed: "Went well",
  failed: "Did not pass",
  cancelled: "Cancelled",
};

export const ACTOR_LABELS: Record<HistoryEvent["actor"], string> = {
  user: "You",
  "agent:builder": "Application builder",
};

export function useApplications(filter: { open?: boolean; status?: AppStatus[]; jobId?: string } = {}) {
  const query = {
    ...(filter.open ? { open: true } : {}),
    ...(filter.status ? { status: filter.status } : {}),
    ...(filter.jobId ? { job_id: filter.jobId } : {}),
  };
  return useQuery({
    queryKey: trackingKeys.list(JSON.stringify(query)),
    queryFn: async () => unwrap(await api.GET("/api/v1/applications", { params: { query } })),
  });
}

export function useApplication(id: string) {
  return useQuery({
    queryKey: trackingKeys.one(id),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/applications/{app_id}", { params: { path: { app_id: id } } })),
  });
}

export function usePackage(id: string, enabled = true) {
  return useQuery({
    queryKey: trackingKeys.package(id),
    enabled,
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/applications/{app_id}/package", { params: { path: { app_id: id } } })),
  });
}

export function useStats() {
  return useQuery({
    queryKey: trackingKeys.stats,
    queryFn: async () => unwrap(await api.GET("/api/v1/applications/stats")),
  });
}

export function useUpcomingInterviews() {
  return useQuery({
    queryKey: trackingKeys.upcoming,
    queryFn: async () => unwrap(await api.GET("/api/v1/interviews/upcoming")),
  });
}

function useTrackingMutation<V, R>(fn: (vars: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => void qc.invalidateQueries({ queryKey: trackingKeys.all }),
  });
}

export function useTrackJob() {
  return useTrackingMutation(async (jobId: string) =>
    unwrap(await api.POST("/api/v1/jobs/{job_id}/application", { params: { path: { job_id: jobId } } })),
  );
}

export function useMoveStatus(id: string) {
  return useTrackingMutation(async (body: StatusIn) =>
    unwrap(await api.POST("/api/v1/applications/{app_id}/status", { params: { path: { app_id: id } }, body })),
  );
}

export function useSubmit(id: string) {
  return useTrackingMutation(async (body: SubmissionIn) =>
    unwrap(
      await api.POST("/api/v1/applications/{app_id}/submission", { params: { path: { app_id: id } }, body }),
    ),
  );
}

export function useAddInterview(id: string) {
  return useTrackingMutation(async (body: InterviewIn) =>
    unwrap(
      await api.POST("/api/v1/applications/{app_id}/interviews", { params: { path: { app_id: id } }, body }),
    ),
  );
}

export function useUpdateInterview() {
  return useTrackingMutation(async ({ id, body }: { id: string; body: InterviewPatch }) =>
    unwrap(await api.PATCH("/api/v1/interviews/{interview_id}", { params: { path: { interview_id: id } }, body })),
  );
}

export function useDeleteInterview() {
  return useTrackingMutation(async (id: string) => {
    const result = await api.DELETE("/api/v1/interviews/{interview_id}", {
      params: { path: { interview_id: id } },
    });
    unwrap(result);
  });
}

export function useAddNote(id: string) {
  return useTrackingMutation(async (body: string) =>
    unwrap(
      await api.POST("/api/v1/applications/{app_id}/notes", { params: { path: { app_id: id } }, body: { body } }),
    ),
  );
}

export function useUpdateNote() {
  return useTrackingMutation(async ({ id, body }: { id: string; body: string }) =>
    unwrap(await api.PATCH("/api/v1/notes/{note_id}", { params: { path: { note_id: id } }, body: { body } })),
  );
}

export function useDeleteNote() {
  return useTrackingMutation(async (id: string) => {
    unwrap(await api.DELETE("/api/v1/notes/{note_id}", { params: { path: { note_id: id } } }));
  });
}

/** Group applications by status, in pipeline order (empty columns included). */
export function byStatus(apps: Application[]): [AppStatus, Application[]][] {
  return PIPELINE.map((s) => [s, apps.filter((a) => a.status === s)]);
}

/** Days since a moment, for "in this stage for N days". */
export function daysSince(iso: string, now: Date = new Date()): number {
  return Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 86_400_000));
}

/** A datetime-local input value (local time) from an ISO string, and back to ISO with offset. */
export function toLocalInput(iso: string): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fromLocalInput(value: string): string {
  return new Date(value).toISOString();
}
