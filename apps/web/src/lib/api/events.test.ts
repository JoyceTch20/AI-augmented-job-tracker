import { describe, expect, it } from "vitest";

import { invalidationsFor } from "./events";

describe("invalidationsFor", () => {
  it("refreshes runs and approvals when a run changes status", () => {
    expect(invalidationsFor("run.status")).toEqual([["runs"], ["approvals"]]);
  });

  it("ignores unknown events", () => {
    expect(invalidationsFor("something.else")).toEqual([]);
  });
});
