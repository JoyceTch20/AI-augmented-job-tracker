import { describe, expect, it } from "vitest";

import { buildTargetUrl } from "@/app/api/[...path]/route";

import { ApiError, CSRF_HEADER, csrfMiddleware, describeError, readCookie, type FieldError } from "./client";

describe("readCookie", () => {
  it("finds a cookie among others and decodes it", () => {
    expect(readCookie("cp_csrf", "a=1; cp_csrf=abc%3D; b=2")).toBe("abc=");
    expect(readCookie("missing", "a=1")).toBeUndefined();
  });
});

describe("csrfMiddleware", () => {
  const run = (method: string) => {
    document.cookie = "cp_csrf=token-123";
    const request = new Request("https://app.example/api/v1/x", { method });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    return (csrfMiddleware.onRequest as any)({ request }) as Request;
  };

  it("adds the header on unsafe methods", () => {
    expect(run("POST").headers.get(CSRF_HEADER)).toBe("token-123");
    expect(run("DELETE").headers.get(CSRF_HEADER)).toBe("token-123");
  });

  it("does not add it on safe methods", () => {
    expect(run("GET").headers.get(CSRF_HEADER)).toBeNull();
  });
});

describe("BFF proxy target", () => {
  const base = "http://api:8000";
  it("forwards only /api/v1/*", () => {
    expect(buildTargetUrl(["v1", "me"], "?a=1", base)?.toString()).toBe("http://api:8000/api/v1/me?a=1");
    expect(buildTargetUrl(["docs"], "", base)).toBeNull();
  });
  it("rejects traversal segments", () => {
    expect(buildTargetUrl(["v1", "..", "..", "admin"], "", base)).toBeNull();
    expect(buildTargetUrl(["v1", "%2e%2e"], "", base)?.pathname).toBe("/api/v1/%252e%252e");
  });
});

describe("describeError", () => {
  const error = (code: string, errors: FieldError[] = []) =>
    new ApiError({ status: 422, title: "Validation failed", code, errors });

  it("names fields by their form label in plain words", () => {
    const e = error("REQUEST_INVALID", [
      { loc: ["body", "country"], msg: "String should match pattern '^[A-Z]{2}$'", type: "string_pattern_mismatch" },
      { loc: ["body"], msg: "Value error, The end date must not be before the start", type: "value_error" },
    ]);
    expect(describeError(e, { country: "Country" })).toBe(
      "Please check: Country has the wrong format; The end date must not be before the start.",
    );
  });

  it("falls back to the title, and to a generic message for non-API errors", () => {
    expect(describeError(error("QUOTA_EXCEEDED"))).toBe("Validation failed");
    expect(describeError(new Error("boom"))).toBe("Something went wrong. Please retry.");
  });
});
