"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { api, unwrap, type Schemas } from "./client";
import { jobKeys } from "./jobs";

export type Match = Schemas["MatchOut"];
export type MatchDimension = Schemas["MatchDimensionOut"];
export type SkillMatch = Schemas["SkillMatchOut"];
export type EligibilityFlag = Schemas["EligibilityFlagOut"];
export type MatchingConfig = Schemas["MatchingConfigOut"];
export type Preset = Schemas["MatchingConfigIn"]["preset"];
export type PostingSort = Schemas["PostingSort"];

export const matchKeys = {
  one: (jobId: string) => ["matches", jobId] as const,
  all: ["matches"] as const,
  config: ["matching-config"] as const,
};

export type ConfidenceLabel = Match["confidence_label"];

export const CONFIDENCE_TEXT: Record<ConfidenceLabel, string> = {
  high: "based on most of what the job asks",
  medium: "some of what the job asks is unknown",
  low: "much of what the job asks is unknown",
};

/** Badge tone for a compatibility score: it describes fit with your profile, never hiring odds. */
export function scoreTone(score: number | null | undefined): "ok" | "info" | "neutral" | "warn" {
  if (score === null || score === undefined) return "neutral";
  if (score >= 75) return "ok";
  if (score >= 50) return "info";
  return "warn";
}

/** "78% compatible" / "78% compatible (low confidence)" / null when not scored. */
export function scoreText(score: number | null | undefined, confidence?: number | null): string | null {
  if (score === null || score === undefined) return null;
  const low = confidence !== null && confidence !== undefined && confidence < 0.5;
  return `${Math.round(score)}% compatible${low ? " (low confidence)" : ""}`;
}

export const SKILL_STATUS_LABELS: Record<SkillMatch["status"], string> = {
  matched: "You have it",
  transferable: "Close",
  missing: "Missing",
};

/** Skills grouped for display: required first, then preferred; matched, close, missing in each. */
export function groupSkills(skills: SkillMatch[]) {
  const order: SkillMatch["status"][] = ["matched", "transferable", "missing"];
  const sort = (list: SkillMatch[]) =>
    [...list].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status) || a.requirement.localeCompare(b.requirement));
  return {
    required: sort(skills.filter((s) => s.importance === "required")),
    preferred: sort(skills.filter((s) => s.importance === "preferred")),
  };
}

export function useMatch(jobId: string | null) {
  return useQuery({
    queryKey: matchKeys.one(jobId ?? ""),
    enabled: jobId !== null,
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/jobs/{job_id}/match", { params: { path: { job_id: jobId ?? "" } } })),
  });
}

export function useMatchingConfig() {
  return useQuery({
    queryKey: matchKeys.config,
    queryFn: async () => unwrap(await api.GET("/api/v1/matching/config")),
  });
}

export function useSetPreset() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (preset: Preset) => unwrap(await api.PUT("/api/v1/matching/config", { body: { preset } })),
    onSuccess: (config) => qc.setQueryData(matchKeys.config, config),
    // Scores are recomputed in the background; the open breakdown is recomputed on read.
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: matchKeys.all });
      void qc.invalidateQueries({ queryKey: jobKeys.all });
    },
  });
}

export function useRefreshScores() {
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/matching/refresh")),
  });
}

/**
 * Ask once per visit for out-of-date scores to be recomputed (the profile may have changed since).
 * The work runs in the background; a "matching.status" event refreshes the feed when it is done.
 */
export function useRefreshScoresOnMount() {
  const refresh = useRefreshScores();
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    refresh.mutate();
  }, [refresh]);
  return refresh;
}
