import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApplicationView } from "@/components/tracking/application-view";
import { PipelineBoard, StatsPanel } from "@/components/tracking/pipeline";
import { api } from "@/lib/api/client";
import {
  byStatus,
  daysSince,
  fromLocalInput,
  PIPELINE,
  toLocalInput,
  trackingKeys,
  type Application,
  type ApplicationDetail,
  type Package,
} from "@/lib/api/tracking";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));

const job = { id: "j1", title: "Data Engineer", company: "Fintechly", location: "Paris", apply_url: null, open: true };

const app = (over: Partial<ApplicationDetail> = {}): ApplicationDetail => ({
  id: "a1",
  job,
  status: "ready_to_apply",
  close_reason: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-02T10:00:00Z",
  status_changed_at: "2026-12-02T10:00:00Z",
  submitted_at: null,
  documents_used: null,
  submitted_draft_id: null,
  evidence_document_id: null,
  submission_note: null,
  next_moves: ["closed"],
  can_submit: true,
  draft: {
    id: "d1",
    status: "approved",
    language: "en",
    template: "classic",
    approved_at: "2026-12-02T10:00:00Z",
    cv: { version_id: "cv1", number: 2, pdf_ready: true, pdf_sha256: "a".repeat(64) },
    letter: { version_id: "l1", number: 1, pdf_ready: true, pdf_sha256: "b".repeat(64) },
  },
  history: [
    { id: "e1", from_status: null, to_status: "qualified", actor: "user", forced: false, reason: null, created_at: "2026-12-01T10:00:00Z" },
    { id: "e2", from_status: "awaiting_user_validation", to_status: "ready_to_apply", actor: "agent:builder", forced: false, reason: null, created_at: "2026-12-02T10:00:00Z" },
  ],
  interviews: [],
  notes: [],
  ...over,
});

const pkg = (a: ApplicationDetail): Package => ({
  application: a,
  method: { method: "lever", url: "https://jobs.lever.co/fintechly/1", reason: "The apply link is on Lever (jobs.lever.co)." },
  instructions: ["Open the apply link.", "Submit on the employer's site."],
  draft: a.draft,
  answers: [
    { key: "full_name", label: "Full name", value: "Dana Martin", source: "profile.first_name, profile.last_name" },
    { key: "phone", label: "Phone", value: null, source: "profile.phone" },
  ],
  checklist: [
    { key: "documents", label: "CV and letter approved", done: true },
    { key: "profile", label: "Contact details complete (missing: phone)", done: false },
  ],
});

function show(a: ApplicationDetail) {
  const qc = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  qc.setQueryData(trackingKeys.package(a.id), pkg(a));
  render(
    <QueryClientProvider client={qc}>
      <ApplicationView app={a} />
    </QueryClientProvider>,
  );
}

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) }) as never;

afterEach(() => vi.restoreAllMocks());

describe("helpers", () => {
  it("groups by status in pipeline order", () => {
    const a = app({ status: "submitted" }) as Application;
    const groups = byStatus([a]);
    expect(groups.map(([s]) => s)).toEqual(PIPELINE);
    expect(groups.find(([s]) => s === "submitted")?.[1]).toEqual([a]);
  });

  it("counts whole days and round-trips local times", () => {
    expect(daysSince("2026-12-01T00:00:00Z", new Date("2026-12-04T12:00:00Z"))).toBe(3);
    expect(daysSince("2030-01-01T00:00:00Z", new Date("2026-12-04T12:00:00Z"))).toBe(0);
    const iso = "2026-12-04T09:30:00.000Z";
    expect(fromLocalInput(toLocalInput(iso))).toBe(iso);
  });
});

describe("pipeline", () => {
  it("shows a card per application in its column, and hides closed by default", () => {
    const apps = [
      app({ id: "a1", status: "submitted" }),
      app({ id: "a2", status: "closed", job: { ...job, title: "Analyst", company: "Bankly" } }),
    ] as Application[];
    const { rerender } = render(<PipelineBoard apps={apps} showClosed={false} />);
    const applied = screen.getByRole("listitem", { name: "Applied: 1" });
    expect(within(applied).getByRole("link", { name: /Data Engineer/ })).toHaveAttribute("href", "/pipeline/a1");
    expect(screen.queryByText("Bankly")).not.toBeInTheDocument();
    rerender(<PipelineBoard apps={apps} showClosed />);
    expect(screen.getByRole("listitem", { name: "Closed: 1" })).toBeInTheDocument();
  });

  it("explains the response rate with its counts", () => {
    render(
      <StatsPanel
        stats={{
          total: 3,
          open: 2,
          by_status: [],
          funnel: [
            { status: "qualified", count: 3 },
            { status: "submitted", count: 2 },
          ],
          submitted: 2,
          responded: 1,
          response_rate: 0.5,
          time_in_stage: [{ status: "submitted", median_days: 6.5, samples: 1 }],
        }}
      />,
    );
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 applications sent got an answer/)).toBeInTheDocument();
    expect(screen.getByText(/6.5 d/)).toBeInTheDocument();
  });
});

describe("application page", () => {
  it("shows the package: checklist, method, PDFs and answers, with missing ones not guessed", () => {
    show(app());
    expect(screen.getByText("CV and letter approved")).toBeInTheDocument();
    expect(screen.getByText(/missing: phone/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the application page" })).toHaveAttribute(
      "href",
      "https://jobs.lever.co/fintechly/1",
    );
    const downloads = screen.getAllByRole("link", { name: "Download PDF" });
    expect(downloads[0]).toHaveAttribute("href", "/api/v1/application-drafts/d1/versions/cv1/pdf?download=true");
    expect(screen.getByText("Dana Martin")).toBeInTheDocument();
    expect(screen.getByText("Not set")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy Full name" })).toBeInTheDocument();
  });

  it("marks as submitted with the approved documents by default", async () => {
    const post = vi.spyOn(api, "POST").mockResolvedValue(ok({ application: app({ status: "submitted" }), warnings: [] }));
    show(app());
    expect(screen.getByLabelText(/The CV and letter approved here/)).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Mark as submitted" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0]?.[0]).toBe("/api/v1/applications/{app_id}/submission");
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      params: { path: { app_id: "a1" } },
      body: { documents_used: "approved_draft", evidence_document_id: null, note: null },
    });
  });

  it("cannot pick the approved documents when none are approved", () => {
    show(app({ status: "qualified", draft: null }));
    expect(screen.getByLabelText(/none approved yet/)).toBeDisabled();
    expect(screen.getByLabelText("My own documents")).toBeChecked();
    expect(screen.getByText(/No CV or letter made here/)).toBeInTheDocument();
  });

  it("closes only with a reason", async () => {
    const post = vi.spyOn(api, "POST").mockResolvedValue(ok(app({ status: "closed" })));
    show(app());
    fireEvent.click(screen.getByRole("button", { name: "Close…" }));
    fireEvent.change(screen.getByLabelText("Why is it closed?"), { target: { value: "no_response" } });
    fireEvent.click(screen.getByRole("button", { name: "Close the application" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { status: "closed", close_reason: "no_response", force: false },
    });
  });

  it("corrects a status with a written reason, marked as forced", async () => {
    const post = vi.spyOn(api, "POST").mockResolvedValue(ok(app()));
    show(app({ status: "rejected", next_moves: ["closed"], can_submit: false }));
    fireEvent.click(screen.getByRole("button", { name: "Correct the status…" }));
    fireEvent.change(screen.getByLabelText("Set the status to"), { target: { value: "interview" } });
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: "They called back" } });
    fireEvent.click(screen.getByRole("button", { name: "Change status" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { status: "interview", force: true, reason: "They called back" },
    });
  });

  it("shows who moved the application, newest first", () => {
    show(app());
    const items = screen.getAllByRole("listitem").filter((li) => li.textContent?.includes("→") || li.textContent?.includes("Started tracking"));
    expect(items[0]).toHaveTextContent("Documents to review → Ready to apply");
    expect(items[0]).toHaveTextContent("Application builder");
    expect(items[1]).toHaveTextContent("Started tracking: Shortlisted");
  });

  it("adds a note", async () => {
    const post = vi.spyOn(api, "POST").mockResolvedValue(ok({ id: "n1" }));
    show(app());
    fireEvent.change(screen.getByLabelText("New note"), { target: { value: "Ask about remote days" } });
    fireEvent.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0]?.[1]).toMatchObject({ body: { body: "Ask about remote days" } });
  });
});
