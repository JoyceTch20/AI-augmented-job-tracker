import { describe, expect, it } from "vitest";

import { jobMeta } from "@/components/jobs/job-feed";
import {
  feedQuery,
  parseBoardInput,
  runSummary,
  safeHref,
  sourceError,
  type DiscoveryRun,
  type JobSummary,
} from "@/lib/api/jobs";

const run = (over: Partial<DiscoveryRun>): DiscoveryRun => ({
  id: "r1",
  trigger: "manual",
  status: "done",
  boards: 2,
  fetched: 12,
  new: 3,
  updated: 0,
  filtered_out: 0,
  closed: 0,
  errors: [],
  created_at: "2026-12-08T10:00:00Z",
  finished_at: "2026-12-08T10:00:05Z",
  ...over,
});

describe("parseBoardInput", () => {
  it("reads board addresses of each kind", () => {
    expect(parseBoardInput("https://boards.greenhouse.io/acme", "lever")).toEqual({ kind: "greenhouse", token: "acme" });
    expect(parseBoardInput("job-boards.eu.greenhouse.io/acme/jobs/123", "lever")).toEqual({
      kind: "greenhouse",
      token: "acme",
    });
    expect(parseBoardInput("https://boards.greenhouse.io/embed/job_board?for=acme", "lever")).toEqual({
      kind: "greenhouse",
      token: "acme",
    });
    expect(parseBoardInput("https://jobs.lever.co/globex/abc-123", "greenhouse")).toEqual({
      kind: "lever",
      token: "globex",
    });
    expect(parseBoardInput("jobs.ashbyhq.com/initech", "greenhouse")).toEqual({ kind: "ashby", token: "initech" });
  });

  it("keeps the chosen kind for a bare name", () => {
    expect(parseBoardInput("  acme ", "ashby")).toEqual({ kind: "ashby", token: "acme" });
  });

  it("refuses other sites and odd names", () => {
    expect(parseBoardInput("https://www.linkedin.com/company/acme", "greenhouse")).toBeNull();
    expect(parseBoardInput("https://evil.example/boards.greenhouse.io/acme", "greenhouse")).toBeNull();
    expect(parseBoardInput("../etc", "greenhouse")).toBeNull();
    expect(parseBoardInput("https://boards.greenhouse.io/", "greenhouse")).toBeNull();
    expect(parseBoardInput("", "greenhouse")).toBeNull();
  });
});

describe("safeHref", () => {
  it("only lets http(s) links through", () => {
    expect(safeHref("https://jobs.lever.co/acme/1")).toBe("https://jobs.lever.co/acme/1");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,hi")).toBeNull();
    expect(safeHref("not a url")).toBeNull();
    expect(safeHref(null)).toBeNull();
  });
});

describe("runSummary", () => {
  it("says what a search found", () => {
    expect(runSummary(run({ status: "running" }))).toBe("Searching your boards…");
    expect(runSummary(run({}))).toBe("3 new (12 read)");
    expect(runSummary(run({ updated: 2, closed: 1, filtered_out: 5 }))).toBe(
      "3 new, 2 updated, 1 closed (12 read, 5 not matching your target roles)",
    );
    expect(runSummary(run({ errors: [{ board: "lever:x", code: "SOURCE_UNAVAILABLE" }] }))).toBe(
      "3 new (12 read). 1 board could not be read.",
    );
    expect(runSummary(run({ status: "failed" }))).toMatch(/failed/);
  });
});

describe("sourceError", () => {
  it("explains known codes and falls back for others", () => {
    expect(sourceError("SOURCE_NOT_FOUND")).toBe("This board no longer exists.");
    expect(sourceError("WHATEVER")).toBe("The board could not be read.");
    expect(sourceError(null)).toBeNull();
  });
});

describe("feedQuery", () => {
  it("drops empty filters and pages", () => {
    expect(feedQuery({ decision: "new", q: "  data ", starred: false, source: undefined }, 50)).toEqual({
      decision: "new",
      q: "data",
      limit: 50,
      offset: 50,
    });
  });
});

describe("jobMeta", () => {
  it("lists company, place, mode and where it was seen", () => {
    const job = {
      company: "Acme",
      location: "Paris",
      remote: "hybrid",
      employment_type: null,
      sources: [{ source: "greenhouse" }, { source: "url" }, { source: "greenhouse" }],
    } as unknown as JobSummary;
    expect(jobMeta(job)).toBe("Acme · Paris · Hybrid · Greenhouse, Link");
  });
});
