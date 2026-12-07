import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { Policy } from "@/lib/api/client";

import { PermissionsTable } from "./permissions-table";

const policies: Policy[] = [
  {
    action: "email.send", description: "Send an email on your behalf", level: "send", mode: "ask_each_time",
    user_can_allow: false, implemented: false, required_integration: "gmail",
  },
  {
    action: "people.search", description: "Search contacts", level: "read", mode: "ask_each_time",
    user_can_allow: true, implemented: false, required_integration: null,
  },
];

describe("PermissionsTable", () => {
  it("never offers automatic mode for send-level actions", () => {
    render(<PermissionsTable policies={policies} onChange={() => {}} />);
    const send = screen.getByLabelText("Permission for email.send");
    const allow = send.querySelector('option[value="allow"]') as HTMLOptionElement;
    expect(allow.disabled).toBe(true);
    const search = screen.getByLabelText("Permission for people.search");
    expect((search.querySelector('option[value="allow"]') as HTMLOptionElement).disabled).toBe(false);
  });

  it("reports changes", () => {
    const onChange = vi.fn();
    render(<PermissionsTable policies={policies} onChange={onChange} />);
    fireEvent.change(screen.getByLabelText("Permission for people.search"), { target: { value: "deny" } });
    expect(onChange).toHaveBeenCalledWith("people.search", "deny");
  });
});
