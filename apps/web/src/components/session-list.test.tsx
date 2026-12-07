import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { UserSession } from "@/lib/api/client";

import { describeUserAgent, SessionList } from "./session-list";

const MAC_CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36";
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1";

const sessions: UserSession[] = [
  { id: "a", current: true, created_at: "2026-12-01T10:00:00Z", last_seen_at: "2026-12-07T10:00:00Z", user_agent: MAC_CHROME },
  { id: "b", current: false, created_at: "2026-12-02T10:00:00Z", last_seen_at: "2026-12-03T10:00:00Z", user_agent: IPHONE },
];

describe("describeUserAgent", () => {
  it("names common browsers and systems", () => {
    expect(describeUserAgent(MAC_CHROME)).toBe("Chrome on macOS");
    expect(describeUserAgent(IPHONE)).toBe("Safari on iOS");
    expect(describeUserAgent(null)).toBe("Unknown device");
  });
});

describe("SessionList", () => {
  it("marks the current device and only offers to sign out the others", () => {
    const onRevoke = vi.fn();
    render(<SessionList sessions={sessions} onRevoke={onRevoke} />);
    expect(screen.getByText("This device")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /sign out/i })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Sign out Safari on iOS" }));
    expect(onRevoke).toHaveBeenCalledWith("b");
  });
});
