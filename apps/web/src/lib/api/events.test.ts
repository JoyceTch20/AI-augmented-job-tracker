import { describe, expect, it } from "vitest";

import { invalidationsFor } from "./events";

describe("invalidationsFor", () => {
  it("refreshes runs and approvals when a run changes status", () => {
    expect(invalidationsFor("run.status")).toEqual([["runs"], ["approvals"]]);
    expect(invalidationsFor("document.status")).toEqual([["documents"]]);
    expect(invalidationsFor("extraction.status")).toEqual([["extraction-runs"], ["suggestions"], ["ai-status"]]);
    expect(invalidationsFor("discovery.status")).toEqual([["discovery-runs"], ["jobs"], ["job-boards"]]);
    expect(invalidationsFor("matching.status")).toEqual([["jobs"], ["matches"]]);
    expect(invalidationsFor("builder.status")).toEqual([["application-drafts"], ["applications"]]);
    expect(invalidationsFor("tracking.status")).toEqual([["applications"]]);
  });

  it("ignores unknown events", () => {
    expect(invalidationsFor("something.else")).toEqual([]);
  });
});
