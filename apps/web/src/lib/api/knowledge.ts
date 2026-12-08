"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { FACT_SLUGS, type FactKind } from "@/lib/forms";

import { api, request, unwrap, type Schemas } from "./client";

export type Knowledge = Schemas["KnowledgeOut"];
export type Origin = Schemas["OriginOut"];
export type Provenance = Schemas["Provenance"];
export type Revision = Schemas["RevisionOut"];
export type Suggestion = Schemas["SuggestionOut"];
export type Profile = Schemas["ProfileFields"];
export type Preferences = Schemas["PreferenceFields"];

/** Any fact as listed by the API: its kind's fields live in `data`. */
export type Fact = {
  id: string;
  kind: FactKind;
  data: Record<string, unknown>;
  origin: Origin;
  created_at: string;
  updated_at: string;
};

export const knowledgeKeys = {
  profile: ["profile"] as const,
  preferences: ["preferences"] as const,
  facts: ["facts"] as const,
  history: (entity: string, id?: string) => ["history", entity, id ?? ""] as const,
  suggestions: ["suggestions"] as const,
};

export function useProfile() {
  return useQuery({
    queryKey: knowledgeKeys.profile,
    queryFn: async () => unwrap(await api.GET("/api/v1/profile")),
  });
}

export function useSaveProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: Profile) => unwrap(await api.PUT("/api/v1/profile", { body })),
    onSuccess: (data) => qc.setQueryData(knowledgeKeys.profile, data),
    onSettled: () => qc.invalidateQueries({ queryKey: knowledgeKeys.history("profile") }),
  });
}

export function usePreferences() {
  return useQuery({
    queryKey: knowledgeKeys.preferences,
    queryFn: async () => unwrap(await api.GET("/api/v1/preferences")),
  });
}

export function useSavePreferences() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: Preferences) => unwrap(await api.PUT("/api/v1/preferences", { body })),
    onSuccess: (data) => qc.setQueryData(knowledgeKeys.preferences, data),
    onSettled: () => qc.invalidateQueries({ queryKey: knowledgeKeys.history("preferences") }),
  });
}

/** Facts grouped by kind, as returned by GET /facts. */
export type FactGroups = Record<FactKind, Fact[]>;

export function useFacts() {
  return useQuery({
    queryKey: knowledgeKeys.facts,
    queryFn: async () => {
      const k = unwrap(await api.GET("/api/v1/facts"));
      const groups: FactGroups = {
        experience: k.experiences as Fact[],
        achievement: k.achievements as Fact[],
        education: k.education as Fact[],
        project: k.projects as Fact[],
        skill: k.skills as Fact[],
        certification: k.certifications as Fact[],
        language: k.languages as Fact[],
      };
      return groups;
    },
  });
}

function useFactMutation<A>(fn: (args: A) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: knowledgeKeys.facts });
      void qc.invalidateQueries({ queryKey: ["history"] });
      void qc.invalidateQueries({ queryKey: knowledgeKeys.suggestions });
    },
  });
}

const factPath = (kind: FactKind, id?: string) => `/api/v1/facts/${FACT_SLUGS[kind]}${id ? `/${id}` : ""}`;

export function useCreateFact() {
  return useFactMutation((a: { kind: FactKind; data: Record<string, unknown> }) =>
    request<Fact>("POST", factPath(a.kind), a.data),
  );
}

export function useUpdateFact() {
  return useFactMutation((a: { kind: FactKind; id: string; data: Record<string, unknown> }) =>
    request<Fact>("PUT", factPath(a.kind, a.id), a.data),
  );
}

export function useValidateFact() {
  return useFactMutation((a: { kind: FactKind; id: string }) =>
    request<Fact>("POST", `${factPath(a.kind, a.id)}/validate`),
  );
}

export function useDeleteFact() {
  return useFactMutation((a: { kind: FactKind; id: string }) => request<void>("DELETE", factPath(a.kind, a.id)));
}

export function useHistory(entity: "fact" | "profile" | "preferences", id: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: knowledgeKeys.history(entity, id),
    enabled,
    queryFn: () =>
      request<Revision[]>("GET", entity === "fact" ? `/api/v1/facts/${id}/history` : `/api/v1/${entity}/history`),
  });
}

export function useSuggestions() {
  return useQuery({
    queryKey: knowledgeKeys.suggestions,
    queryFn: async () => unwrap(await api.GET("/api/v1/suggestions", { params: { query: { status: "pending" } } })),
  });
}

export function useDecideSuggestion() {
  return useFactMutation(async (a: { id: string; decision: "accept" | "reject"; data?: Record<string, unknown> }) =>
    a.decision === "accept"
      ? unwrap(
          await api.POST("/api/v1/suggestions/{suggestion_id}/accept", {
            params: { path: { suggestion_id: a.id } },
            body: a.data ? { data: a.data } : {},
          }),
        )
      : unwrap(await api.POST("/api/v1/suggestions/{suggestion_id}/reject", { params: { path: { suggestion_id: a.id } } })),
  );
}
