import { describe, expect, it } from "vitest";

import { authRedirect, safeNextPath } from "./auth-paths";

describe("safeNextPath", () => {
  it.each([
    ["/settings/permissions", "/settings/permissions"],
    ["//evil.example", "/dashboard"],
    ["https://evil.example", "/dashboard"],
    ["/\\evil.example", "/dashboard"],
    ["/a?next=https://evil.example", "/dashboard"],
    [null, "/dashboard"],
  ])("%s -> %s", (raw, expected) => {
    expect(safeNextPath(raw)).toBe(expected);
  });
});

describe("authRedirect", () => {
  it("sends signed-out visitors of app pages to login, remembering where they were going", () => {
    expect(authRedirect("/settings/sessions", false)).toBe("/login?next=%2Fsettings%2Fsessions");
    expect(authRedirect("/dashboard", false)).toBe("/login");
  });

  it("sends signed-in visitors away from login and register", () => {
    expect(authRedirect("/login", true)).toBe("/dashboard");
    expect(authRedirect("/register", true)).toBe("/dashboard");
  });

  it("lets everything else through", () => {
    expect(authRedirect("/dashboard", true)).toBeNull();
    expect(authRedirect("/login", false)).toBeNull();
    expect(authRedirect("/dashboardx", false)).toBeNull();
  });
});
