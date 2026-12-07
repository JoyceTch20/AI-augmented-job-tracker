"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Approval, type PolicyMode } from "./client";

export const keys = {
  me: ["me"] as const,
  approvals: (status?: string) => ["approvals", status ?? "all"] as const,
  permissions: ["permissions"] as const,
  audit: ["audit"] as const,
  runs: ["runs"] as const,
  sessions: ["sessions"] as const,
  providers: ["providers"] as const,
};

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async () => unwrap(await api.GET("/api/v1/me")),
    retry: false,
  });
}

export function useApprovals(status?: "pending") {
  return useQuery({
    queryKey: keys.approvals(status),
    queryFn: async () => unwrap(await api.GET("/api/v1/approvals", { params: { query: { status } } })),
  });
}

export function useDecideApproval() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { approval: Approval; decision: "approve" | "reject"; note?: string }) =>
      unwrap(
        await api.POST("/api/v1/approvals/{approval_id}/decision", {
          params: { path: { approval_id: args.approval.id } },
          // Echo the hash of exactly what was displayed: the API refuses on mismatch.
          body: { decision: args.decision, payload_sha256: args.approval.payload_sha256, note: args.note ?? null },
        }),
      ),
    onSettled: () => qc.invalidateQueries({ queryKey: ["approvals"] }),
  });
}

export function usePermissions() {
  return useQuery({
    queryKey: keys.permissions,
    queryFn: async () => unwrap(await api.GET("/api/v1/settings/permissions")),
  });
}

type Guard = <T>(action: () => Promise<T>) => Promise<T>;
const unguarded: Guard = (action) => action();

/** `guard` handles REAUTH_REQUIRED (see components/reauth): allowing an action needs it. */
export function useUpdatePermission(guard: Guard = unguarded) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { action: string; mode: PolicyMode }) =>
      guard(async () =>
        unwrap(
          await api.PUT("/api/v1/settings/permissions/{action}", {
            params: { path: { action: args.action } },
            body: { mode: args.mode },
          }),
        ),
      ),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.permissions }),
  });
}

export function useAuditTrail() {
  return useQuery({
    queryKey: keys.audit,
    queryFn: async () => unwrap(await api.GET("/api/v1/me/audit", { params: { query: { limit: 100 } } })),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const res = await api.POST("/api/v1/auth/logout");
      if (!res.response.ok) unwrap(res);
    },
    onSettled: () => qc.clear(),
  });
}

export function useProviders() {
  return useQuery({
    queryKey: keys.providers,
    queryFn: async () => unwrap(await api.GET("/api/v1/auth/providers")).providers,
    staleTime: 5 * 60_000,
  });
}

export function useRuns() {
  return useQuery({
    queryKey: keys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/runs")),
  });
}

export function useStartDemoRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (message: string) =>
      unwrap(await api.POST("/api/v1/runs", { body: { workflow: "demo_approval", input: { message } } })),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.runs }),
  });
}

export function useCancelRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (runId: string) =>
      unwrap(await api.POST("/api/v1/runs/{run_id}/cancel", { params: { path: { run_id: runId } } })),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.runs }),
  });
}

export function useSessions() {
  return useQuery({
    queryKey: keys.sessions,
    queryFn: async () => unwrap(await api.GET("/api/v1/me/sessions")),
  });
}

export function useRevokeSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (sessionId: string) => {
      const res = await api.DELETE("/api/v1/me/sessions/{session_id}", {
        params: { path: { session_id: sessionId } },
      });
      if (!res.response.ok) unwrap(res);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: keys.sessions }),
  });
}

export async function revokeOtherSessions() {
  return unwrap(await api.POST("/api/v1/me/sessions/revoke-others")).revoked;
}

export async function reauthWithPassword(password: string) {
  const res = await api.POST("/api/v1/auth/reauth", { body: { password } });
  if (!res.response.ok) unwrap(res);
}
