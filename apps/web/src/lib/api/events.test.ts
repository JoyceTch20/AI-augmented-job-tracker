import { describe, expect, it } from "vitest";

import { invalidationsFor } from "./events";

describe("invalidationsFor", () => {
  it("refreshes runs and approvals when a run changes status", () => {
    expect(invalidationsFor("run.status")).toEqual([["runs"], ["approvals"]]);
    expect(invalidationsFor("document.status")).toEqual([["documents"]]);
  });

  it("ignores unknown events", () => {
    expect(invalidationsFor("something.else")).toEqual([]);
  });
});
