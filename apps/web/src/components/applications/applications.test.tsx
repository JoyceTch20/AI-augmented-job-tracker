import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DraftView } from "@/components/applications/draft-view";
import {
  diffLines,
  draftKeys,
  isBusy,
  linesOf,
  move,
  removeAt,
  type CvContent,
  type CvVersion,
  type DraftDetail,
  type LetterContent,
  type LetterVersion,
  type Line,
} from "@/lib/api/applications";
import { api } from "@/lib/api/client";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const claim = (text: string, origin: Line["origin"] = "generated"): Line => ({
  text,
  kind: "claim",
  origin,
  sources: [{ kind: "fact", ref: "f-ach" }],
});
const courtesy = (text: string): Line => ({ text, kind: "courtesy", origin: "generated", sources: [] });

const cvContent = (bullets: Line[]): CvContent => ({
  schema_version: 1,
  language: "en",
  template: "classic",
  max_pages: 1,
  identity: { name: "Dana Martin", headline: null, location: "Paris", email: null, phone: null, links: [] },
  summary: null,
  experiences: [
    { fact_id: "f-job", company: "Acme", title: "Data Engineer", location: null, start_ym: "2020-01", end_ym: null, bullets },
  ],
  education: [],
  projects: [],
  skills: [{ label: "Relevant to this role", skills: [{ fact_id: "f-py", name: "Python" }] }],
  languages: [],
  certifications: [],
});

const letterContent = (): LetterContent => ({
  schema_version: 1,
  language: "en",
  sender: { name: "Dana Martin", headline: null, location: null, email: null, phone: null, links: [] },
  company: "Fintechly",
  job_title: "Data Engineer",
  date: "8 December 2026",
  greeting: courtesy("Dear Hiring Team,"),
  paragraphs: [[courtesy("I am applying for the Data Engineer role at Fintechly.")]],
  closing: courtesy("Kind regards,"),
  signature: "Dana Martin",
});

const version = <K extends "cv" | "letter">(kind: K, over: Partial<CvVersion> = {}) =>
  ({
    id: `${kind}-v1`,
    kind,
    number: 1,
    edited: false,
    content: kind === "cv" ? cvContent([claim("Cut pipeline costs by 30%")]) : letterContent(),
    content_sha256: `${kind}-sha`,
    issues: [],
    errors: 0,
    warnings: 0,
    render_status: "ready",
    render_error: null,
    pdf_pages: 1,
    rendered_at: "2026-12-08T10:00:00Z",
    created_at: "2026-12-08T10:00:00Z",
    ...over,
  }) as unknown as K extends "cv" ? CvVersion : LetterVersion;

const draft = (over: Partial<DraftDetail> = {}): DraftDetail => ({
  id: "d1",
  job_id: "j1",
  job_title: "Data Engineer",
  company: "Fintechly",
  language: "en",
  template: "classic",
  max_pages: 1,
  status: "review",
  run_id: "r1",
  error: null,
  approved_cv_version_id: null,
  approved_letter_version_id: null,
  approved_at: null,
  created_at: "2026-12-08T10:00:00Z",
  updated_at: "2026-12-08T10:00:00Z",
  cv: version("cv"),
  letter: version("letter"),
  ...over,
});

function show(d: DraftDetail) {
  const qc = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  qc.setQueryData(draftKeys.one(d.id), d);
  qc.setQueryData(draftKeys.versions(d.id, "cv"), []);
  qc.setQueryData(draftKeys.versions(d.id, "letter"), []);
  render(
    <QueryClientProvider client={qc}>
      <DraftView id={d.id} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  // The preview fetches the PDF bytes; jsdom has no object URLs.
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response("%PDF-1.7", { status: 200, headers: { "content-type": "application/pdf" } })),
  );
  URL.createObjectURL = vi.fn(() => "blob:preview");
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => vi.unstubAllGlobals());

describe("content helpers", () => {
  it("names lines with the API's paths", () => {
    expect(linesOf(cvContent([claim("a"), claim("b")])).map(([p]) => p)).toEqual([
      "experiences[0].bullets[0]",
      "experiences[0].bullets[1]",
    ]);
    expect(linesOf(letterContent()).map(([p]) => p)).toEqual(["greeting", "paragraphs[0][0]", "closing"]);
  });

  it("reports text changes, not moves", () => {
    const before = cvContent([claim("a"), claim("b"), claim("c")]);
    expect(diffLines(before, cvContent([claim("c"), claim("a"), claim("b")]))).toEqual([]);
    expect(diffLines(before, cvContent([claim("a"), claim("B!"), claim("c")]))).toEqual([
      { kind: "changed", before: "b", after: "B!" },
    ]);
    expect(diffLines(before, cvContent([claim("a")]))).toEqual([
      { kind: "removed", before: "b" },
      { kind: "removed", before: "c" },
    ]);
  });

  it("moves and removes items without touching the original", () => {
    const list = [1, 2, 3];
    expect(move(list, 0, 2)).toEqual([2, 3, 1]);
    expect(move(list, 0, -1)).toBe(list);
    expect(removeAt(list, 1)).toEqual([1, 3]);
    expect(list).toEqual([1, 2, 3]);
  });

  it("knows when the server is still working", () => {
    expect(isBusy(draft({ status: "building", cv: null, letter: null }))).toBe(true);
    expect(isBusy(draft({ cv: version("cv", { render_status: "pending" }) }))).toBe(true);
    expect(isBusy(draft())).toBe(false);
  });
});

describe("draft review", () => {
  it("blocks approval while there are errors and shows them on the line", async () => {
    show(
      draft({
        cv: version("cv", {
          errors: 1,
          issues: [
            {
              code: "unsupported_number",
              severity: "error",
              path: "experiences[0].bullets[0]",
              message: "“30” is not in your background.",
            },
          ],
        }),
      }),
    );
    expect(screen.getByRole("button", { name: "Approve CV and letter" })).toBeDisabled();
    expect(screen.getByText("Fix 1 problem before approving.")).toBeInTheDocument();
    expect(screen.getByText(/Error: “30” is not in your background/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTitle("CV preview")).toHaveAttribute("src", "blob:preview"));
  });

  it("needs warnings acknowledged, then approves the hashes it shows", async () => {
    const post = vi
      .spyOn(api, "POST")
      .mockResolvedValue({ data: draft({ status: "approved" }), response: new Response(null, { status: 200 }) } as never);
    show(draft({ letter: version("letter", { warnings: 1 }) }));
    const approve = screen.getByRole("button", { name: "Approve CV and letter" });
    expect(approve).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(approve).toBeEnabled();
    fireEvent.click(approve);
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0]?.[1]).toMatchObject({
      body: { cv_sha256: "cv-sha", letter_sha256: "letter-sha", acknowledge_warnings: true },
    });
    post.mockRestore();
  });

  it("hides old issues once the text is edited, until it is saved", () => {
    show(
      draft({
        cv: version("cv", {
          warnings: 1,
          issues: [{ code: "unsupported_term", severity: "warning", path: "experiences[0].bullets[0]", message: "Check this." }],
        }),
      }),
    );
    expect(screen.getByText(/Warning: Check this/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Data Engineer at Acme, point 1"), { target: { value: "Cut pipeline costs" } });
    expect(screen.queryByText(/Warning: Check this/)).not.toBeInTheDocument();
    expect(screen.getByText(/Unsaved changes/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save as new version" })).toBeEnabled();
  });

  it("freezes an approved draft", () => {
    show(draft({ status: "approved", approved_at: "2026-12-08T11:00:00Z" }));
    expect(screen.queryByRole("button", { name: "Approve CV and letter" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Data Engineer at Acme, point 1")).toHaveAttribute("readonly");
    expect(screen.getByText(/Nothing has been sent/)).toBeInTheDocument();
  });
});
