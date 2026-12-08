import { describe, expect, it } from "vitest";

import { runMessage } from "@/components/documents/ai-extract";
import { onboardingSteps } from "@/components/getting-started";
import { groupSuggestions } from "@/components/knowledge/suggestions-panel";
import { latestRuns, type ExtractionRun } from "@/lib/api/ai";
import type { Suggestion } from "@/lib/api/knowledge";

const suggestion = (id: string, kind: string, parent: string | null = null) =>
  ({ id, kind, parent_suggestion_id: parent, proposed: {}, target_id: null }) as unknown as Suggestion;

const run = (over: Partial<ExtractionRun>): ExtractionRun => ({
  id: "r1",
  document_id: "d1",
  version_id: "v1",
  status: "done",
  proposed_count: 0,
  dropped_count: 0,
  error: null,
  created_at: "2026-12-08T10:00:00Z",
  finished_at: null,
  ...over,
});

describe("groupSuggestions", () => {
  it("puts achievements under their pending experience", () => {
    const groups = groupSuggestions([
      suggestion("e1", "experience"),
      suggestion("a1", "achievement", "e1"),
      suggestion("s1", "skill"),
      suggestion("a2", "achievement", "gone"), // its experience was already accepted
    ]);
    expect(groups.map((g) => [g.parent.id, g.children.map((c) => c.id)])).toEqual([
      ["e1", ["a1"]],
      ["s1", []],
      ["a2", []],
    ]);
  });
});

describe("runMessage", () => {
  it("speaks the user's language", () => {
    expect(runMessage(run({ status: "running" }))).toBe("Reading your CV…");
    expect(runMessage(run({ proposed_count: 1 }))).toBe("Found 1 fact to review.");
    expect(runMessage(run({ proposed_count: 4 }))).toBe("Found 4 facts to review.");
    expect(runMessage(run({}))).toMatch(/Nothing new found/);
    expect(runMessage(run({ status: "failed", error: "budget_exceeded" }))).toBe("This month's AI budget is used up.");
    expect(runMessage(run({ status: "failed", error: "unheard_of" }))).toBe("Something went wrong. Try again.");
  });

  it("keeps the newest run per document (the API lists newest first)", () => {
    const latest = latestRuns([run({ id: "new" }), run({ id: "old" }), run({ id: "other", document_id: "d2" })]);
    expect([...latest.values()].map((r) => r.id)).toEqual(["new", "other"]);
  });
});

describe("onboardingSteps", () => {
  const base = { hasName: false, hasCv: false, facts: 0, pendingSuggestions: 0, hasTargets: false, hasJobSource: false };

  it("starts with everything to do", () => {
    expect(onboardingSteps(base).every((s) => !s.done)).toBe(true);
  });

  it("asks to review suggestions before the facts step counts as done", () => {
    const review = onboardingSteps({ ...base, facts: 3, pendingSuggestions: 2 }).find((s) => s.id === "facts");
    expect(review).toMatchObject({ done: false, label: "Review 2 suggested facts", href: "/experience#suggestions" });
    const done = onboardingSteps({ ...base, facts: 3 }).find((s) => s.id === "facts");
    expect(done?.done).toBe(true);
  });
});
