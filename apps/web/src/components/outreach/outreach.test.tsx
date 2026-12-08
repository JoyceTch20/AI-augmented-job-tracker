import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApprovalCard } from "@/components/approval-card";
import { MessageEditor } from "@/components/outreach/outreach-panel";
import { api, type Approval } from "@/lib/api/client";
import { invalidationsFor } from "@/lib/api/events";
import { outreachKeys, type Gmail, type MessageDetail } from "@/lib/api/outreach";

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) }) as never;

const message = (over: Partial<MessageDetail> = {}): MessageDetail => ({
  id: "m1",
  application_id: "a1",
  channel: "email",
  language: "en",
  status: "draft",
  subject: "Application: Data Engineer",
  body: "Hello Sam,\n\nI am writing about the Data Engineer position at Fintechly.",
  recipient_email: "talent@fintechly.example",
  recipient_name: "Sam",
  recipient_source: "posting",
  recipient_verified: false,
  linkedin_url: null,
  attach_documents: true,
  approval_id: null,
  sent_at: null,
  copied_at: null,
  last_error: null,
  created_at: "2026-12-08T10:00:00Z",
  updated_at: "2026-12-08T10:00:00Z",
  issues: [
    {
      code: "RECIPIENT_UNVERIFIED",
      severity: "warning",
      field: "recipient_email",
      message: "This address was found in the job posting. Nothing has verified that it reaches a person.",
    },
  ],
  attachments: ["CV - Dana Martin.pdf", "Cover letter - Dana Martin.pdf"],
  mailto: "mailto:talent@fintechly.example?subject=Application",
  approval_status: null,
  char_count: 70,
  ...over,
});

const connected: Gmail = {
  enabled: true,
  connected: true,
  status: "connected",
  account_email: "dana@gmail.com",
  connected_at: "2026-12-08T09:00:00Z",
  last_used_at: null,
  last_error: null,
};

function show(m: MessageDetail, gmail?: Gmail, approval?: Approval) {
  const qc = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  qc.setQueryData(outreachKeys.one(m.id), m);
  if (approval) qc.setQueryData(["approvals", "one", approval.id], approval);
  render(
    <QueryClientProvider client={qc}>
      <MessageEditor id={m.id} gmail={gmail} onDeleted={() => undefined} />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe("message editor", () => {
  it("labels the recipient as not verified and offers no Gmail without a connection", () => {
    show(message());
    expect(screen.getByText("Not verified")).toBeTruthy();
    expect(screen.getByText("Found in the job posting")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Gmail/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Open in my mail app" }).getAttribute("href")).toMatch(/^mailto:/);
    expect(screen.getByText(/Gmail is not set up on this server/)).toBeTruthy();
  });

  it("asks for an approval before sending, and sends nothing itself", async () => {
    const post = vi.spyOn(api, "POST").mockResolvedValue(ok(message({ status: "awaiting_approval" })));
    show(message(), connected);
    fireEvent.click(screen.getByRole("button", { name: "Send with Gmail…" }));
    expect(screen.getByText(/approve it before anything is sent from dana@gmail.com/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review and approve" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0]?.[0]).toBe("/api/v1/outreach/{message_id}/send-request");
  });

  it("hides sending while there are errors or unsaved edits", () => {
    show(
      message({ issues: [{ code: "SUBJECT_REQUIRED", severity: "error", field: "subject", message: "Add a subject." }] }),
      connected,
    );
    expect(screen.getByText("Add a subject.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send with Gmail…" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Download .eml" })).toBeNull();
  });

  it("an edit must be saved before anything else", () => {
    show(message(), connected);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Changed" } });
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send with Gmail…" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy text" })).toBeNull();
  });

  it("locks the message while it waits and shows the exact email to approve", () => {
    const approval: Approval = {
      id: "ap1",
      action: "email.send",
      status: "pending",
      payload: {
        from: "dana@gmail.com",
        to: "talent@fintechly.example",
        subject: "Application: Data Engineer",
        body: "Hello Sam, exact body",
        attachments: [{ filename: "CV - Dana Martin.pdf", sha256: "a".repeat(64) }],
      },
      payload_sha256: "f".repeat(64),
      preview: { kind: "email", summary: "Send this email to talent@fintechly.example" },
      created_at: "2026-12-08T10:00:00Z",
      expires_at: "2026-12-09T10:00:00Z",
      decided_at: null,
      executed_at: null,
      decision_note: null,
    };
    show(message({ status: "awaiting_approval", approval_id: "ap1" }), connected, approval);
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).disabled).toBe(true);
    expect(screen.getByText("Send this email to talent@fintechly.example")).toBeTruthy();
    expect(screen.getByText("Hello Sam, exact body")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
    expect(screen.getByRole("button", { name: "Withdraw the request and edit" })).toBeTruthy();
  });

  it("LinkedIn messages are copy-only, with a char count against the note limit", () => {
    show(
      message({
        channel: "linkedin_note",
        subject: null,
        recipient_email: null,
        recipient_source: null,
        attach_documents: false,
        attachments: [],
        mailto: null,
        issues: [],
        linkedin_url: "https://www.linkedin.com/in/sam",
        body: "Hello Sam",
      }),
      connected,
    );
    expect(screen.getByText("9 / 300 characters")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open their profile" }).getAttribute("rel")).toContain("noopener");
    expect(screen.queryByRole("button", { name: /Gmail/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Copy text" })).toBeTruthy();
  });

  it("does not link a profile that is not on linkedin.com/in", () => {
    show(
      message({
        channel: "linkedin_message",
        subject: null,
        recipient_email: null,
        recipient_source: null,
        issues: [],
        linkedin_url: "javascript:alert(1)",
      }),
    );
    expect(screen.queryByRole("link", { name: "Open their profile" })).toBeNull();
  });
});

describe("approval card", () => {
  it("shows other actions as raw data", () => {
    render(
      <ApprovalCard
        approval={{
          id: "x",
          action: "demo.echo",
          status: "pending",
          payload: { message: "hi" },
          payload_sha256: "e".repeat(64),
          preview: {},
          created_at: "2026-12-08T10:00:00Z",
          expires_at: "2026-12-09T10:00:00Z",
          decided_at: null,
          executed_at: null,
          decision_note: null,
        }}
        onDecide={() => undefined}
      />,
    );
    expect(screen.getByText("Exactly what will be executed")).toBeTruthy();
  });
});

describe("live events", () => {
  it("outreach events refresh messages and approvals", () => {
    expect(invalidationsFor("outreach.status")).toEqual([["outreach"], ["approvals"]]);
  });
});
