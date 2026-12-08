"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./client";

export type Job = Schemas["JobOut"];
export type JobSummary = Schemas["JobSummaryOut"];
export type Board = Schemas["BoardOut"];
export type DiscoveryRun = Schemas["DiscoveryRunOut"];
export type JobSource = Schemas["SourceOut"];
export type SourceKind = Schemas["SourceKind"];
export type Decision = Schemas["Decision"];
export type RemoteMode = Schemas["RemoteMode"];

export type JobFilters = {
  decision?: Decision;
  starred?: boolean;
  q?: string;
  source?: SourceKind;
  remote?: RemoteMode;
  include_closed?: boolean;
  sort?: Schemas["PostingSort"];
};

export const jobKeys = {
  all: ["jobs"] as const,
  list: (filters: JobFilters) => ["jobs", "list", filters] as const,
  one: (id: string) => ["jobs", "one", id] as const,
  boards: ["job-boards"] as const,
  sources: ["job-sources"] as const,
  runs: ["discovery-runs"] as const,
};

export const PAGE_SIZE = 50;

export const SOURCE_LABELS: Record<SourceKind, string> = {
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  url: "Link",
  paste: "Pasted",
};

export const REMOTE_LABELS: Record<RemoteMode, string> = {
  onsite: "On site",
  hybrid: "Hybrid",
  remote: "Remote",
  unknown: "Not stated",
};

/** Why a board could not be read, in the user's terms (codes from the API). */
export const SOURCE_ERRORS: Record<string, string> = {
  SOURCE_NOT_FOUND: "This board no longer exists.",
  SOURCE_UNAVAILABLE: "The board did not answer. It will be tried again next time.",
  SOURCE_RESTRICTED: "The site refuses automated reading.",
  ROBOTS_DISALLOWED: "The site's robots.txt does not allow reading this page.",
  PAGE_TOO_LARGE: "The page is too large to read.",
  PAGE_NOT_A_JOB: "No job description was found on this page.",
  URL_NOT_PUBLIC: "This address is not a public website.",
  URL_INVALID: "This address is not valid.",
};

export const sourceError = (code: string | null | undefined) =>
  code ? (SOURCE_ERRORS[code] ?? "The board could not be read.") : null;

export const isRunning = (run: DiscoveryRun | undefined) => run?.status === "running";

/** One line about a finished run, e.g. "3 new, 1 updated, 2 closed (12 read)". */
export function runSummary(run: DiscoveryRun): string {
  if (run.status === "running") return "Searching your boards…";
  if (run.status === "failed") return "The search failed. Try again later.";
  const parts = [`${run.new} new`];
  if (run.updated) parts.push(`${run.updated} updated`);
  if (run.closed) parts.push(`${run.closed} closed`);
  let text = `${parts.join(", ")} (${run.fetched} read`;
  if (run.filtered_out) text += `, ${run.filtered_out} not matching your target roles`;
  text += ")";
  const failed = run.errors.length;
  if (failed) text += `. ${failed} board${failed === 1 ? "" : "s"} could not be read.`;
  return text;
}

/** Query parameters without empty values (the API treats a missing filter as "any"). */
export function feedQuery(filters: JobFilters, offset = 0) {
  const query: Record<string, string | number | boolean> = { limit: PAGE_SIZE, offset };
  for (const [key, value] of Object.entries(filters)) {
    if (value === undefined || value === "" || value === false) continue;
    query[key] = typeof value === "string" ? value.trim() : value;
  }
  return query as JobFilters & { limit: number; offset: number };
}

export function useJobs(filters: JobFilters, offset = 0) {
  return useQuery({
    queryKey: [...jobKeys.list(filters), offset],
    queryFn: async () => unwrap(await api.GET("/api/v1/jobs", { params: { query: feedQuery(filters, offset) } })),
    placeholderData: keepPreviousData,
  });
}

export function useJob(id: string | null) {
  return useQuery({
    queryKey: jobKeys.one(id ?? ""),
    enabled: id !== null,
    queryFn: async () => unwrap(await api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: id ?? "" } } })),
  });
}

export function useUpdateJob() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (a: { id: string; decision?: Decision; starred?: boolean }) =>
      unwrap(
        await api.PATCH("/api/v1/jobs/{job_id}", {
          params: { path: { job_id: a.id } },
          body: { decision: a.decision ?? null, starred: a.starred ?? null },
        }),
      ),
    onSuccess: (job) => qc.setQueryData(jobKeys.one(job.id), job),
    onSettled: () => void qc.invalidateQueries({ queryKey: [...jobKeys.all, "list"] }),
  });
}

export function useImportUrl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (url: string) => unwrap(await api.POST("/api/v1/jobs/import-url", { body: { url } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: jobKeys.all }),
  });
}

export type PastedJob = { title: string; company: string; text: string; location?: string; url?: string };

export function useImportText() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (job: PastedJob) =>
      unwrap(
        await api.POST("/api/v1/jobs/import-text", {
          body: {
            title: job.title.trim(),
            company: job.company.trim(),
            text: job.text,
            location: job.location?.trim() || null,
            url: job.url?.trim() || null,
          },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: jobKeys.all }),
  });
}

export function useJobSources() {
  return useQuery({
    queryKey: jobKeys.sources,
    queryFn: async () => unwrap(await api.GET("/api/v1/job-sources")),
    staleTime: Infinity,
  });
}

export function useBoards() {
  return useQuery({ queryKey: jobKeys.boards, queryFn: async () => unwrap(await api.GET("/api/v1/job-boards")) });
}

export function useFollowBoard() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (a: { kind: SourceKind; token: string }) =>
      unwrap(await api.POST("/api/v1/job-boards", { body: { kind: a.kind, token: a.token.trim() } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: jobKeys.boards }),
  });
}

export function useSetBoardEnabled() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (a: { id: string; enabled: boolean }) =>
      unwrap(
        await api.PATCH("/api/v1/job-boards/{board_id}", {
          params: { path: { board_id: a.id } },
          body: { enabled: a.enabled },
        }),
      ),
    onSettled: () => void qc.invalidateQueries({ queryKey: jobKeys.boards }),
  });
}

export function useUnfollowBoard() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(await api.DELETE("/api/v1/job-boards/{board_id}", { params: { path: { board_id: id } } })),
    onSettled: () => void qc.invalidateQueries({ queryKey: jobKeys.boards }),
  });
}

export function useDiscoveryRuns() {
  return useQuery({
    queryKey: jobKeys.runs,
    queryFn: async () => unwrap(await api.GET("/api/v1/discovery/runs", { params: { query: { limit: 10 } } })),
    // Live updates arrive over SSE; poll slowly as a fallback while a search is running.
    refetchInterval: (query) => (query.state.data?.some(isRunning) ? 5000 : false),
  });
}

export function useStartDiscovery() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/discovery/runs")),
    onSettled: () => void qc.invalidateQueries({ queryKey: jobKeys.runs }),
  });
}

export type BoardKind = Extract<SourceKind, "greenhouse" | "lever" | "ashby">;
export const BOARD_KINDS: BoardKind[] = ["greenhouse", "lever", "ashby"];

const BOARD_HOSTS: [RegExp, BoardKind][] = [
  [/^(?:job-)?boards(?:\.eu)?\.greenhouse\.io$/, "greenhouse"],
  [/^jobs(?:\.eu)?\.lever\.co$/, "lever"],
  [/^jobs\.ashbyhq\.com$/, "ashby"],
];
const TOKEN = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;

/**
 * Read what the user typed: a board's address ("https://jobs.lever.co/acme") gives both the
 * kind and the name; a bare name ("acme") keeps the kind they chose. Null when it is neither.
 */
export function parseBoardInput(input: string, kind: BoardKind): { kind: BoardKind; token: string } | null {
  const text = input.trim();
  if (TOKEN.test(text) && !text.includes(".")) return { kind, token: text };
  let url: URL;
  try {
    url = new URL(/^https?:\/\//i.test(text) ? text : `https://${text}`);
  } catch {
    return null;
  }
  const match = BOARD_HOSTS.find(([host]) => host.test(url.hostname.toLowerCase()));
  const first = url.pathname.split("/").filter(Boolean)[0] ?? "";
  // Greenhouse's embedded board: boards.greenhouse.io/embed/job_board?for=acme
  const token = first === "embed" ? (url.searchParams.get("for") ?? "") : first;
  if (!match || !TOKEN.test(token)) return null;
  return { kind: match[1], token };
}

/** Links shown to the user are http(s) only (the API filters them too). */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}
