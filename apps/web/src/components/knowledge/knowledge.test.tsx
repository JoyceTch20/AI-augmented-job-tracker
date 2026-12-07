import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentStatus, textErrorLabel } from "@/components/documents/document-status";
import { FieldForm } from "@/components/knowledge/field-form";
import { actorLabel, changedFields, HistoryList } from "@/components/knowledge/history-list";
import { isConfirmed, ProvenanceBadge } from "@/components/knowledge/provenance-badge";
import type { DocumentVersion } from "@/lib/api/documents";
import { FACT_FIELDS } from "@/lib/forms";

const origin = (provenance: "user_provided" | "document_extracted" | "user_validated", confidence: number | null = null) => ({
  provenance,
  confidence,
  source_document_id: null,
  source_span: null,
  validated_at: null,
});

describe("ProvenanceBadge", () => {
  it("asks the user to check machine-made facts, with the confidence", () => {
    render(<ProvenanceBadge origin={origin("document_extracted", 0.83)} />);
    expect(screen.getByText(/From a document — please check \(83%\)/)).toBeInTheDocument();
  });

  it("treats entered and confirmed facts as the user's", () => {
    expect(isConfirmed(origin("user_provided"))).toBe(true);
    expect(isConfirmed(origin("user_validated", 0.9))).toBe(true);
    expect(isConfirmed(origin("document_extracted"))).toBe(false);
    render(<ProvenanceBadge origin={origin("user_validated", 0.9)} />);
    expect(screen.getByText("Confirmed by you")).toBeInTheDocument();
  });
});

describe("history", () => {
  it("names actors and changed fields", () => {
    expect(actorLabel("user")).toBe("you");
    expect(actorLabel("agent:cv_extractor")).toBe("assistant (cv extractor)");
    expect(changedFields({ a: 1, b: [1], c: null }, { a: 1, b: [2], d: "x" })).toEqual(["b", "d"]);
  });

  it("lists revisions", () => {
    render(
      <HistoryList
        revisions={[
          { id: 2, op: "update", actor: "user", before: { title: "A" }, after: { title: "B" }, reason: null, created_at: "2026-01-02T10:00:00Z" },
          { id: 1, op: "create", actor: "agent:cv_extractor", before: null, after: { title: "A" }, reason: "from CV", created_at: "2026-01-01T10:00:00Z" },
        ]}
      />,
    );
    expect(screen.getByText("Changed")).toBeInTheDocument();
    expect(screen.getByText("Fields: title")).toBeInTheDocument();
    expect(screen.getByText("from CV")).toBeInTheDocument();
  });
});

describe("FieldForm", () => {
  it("submits the converted values", () => {
    const onSubmit = vi.fn();
    render(<FieldForm specs={FACT_FIELDS.skill} submitLabel="Add skill" onSubmit={onSubmit} />);
    fireEvent.change(screen.getByLabelText(/Skill/), { target: { value: " PostgreSQL " } });
    fireEvent.change(screen.getByLabelText("Level (1–5)"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Add skill" }));
    expect(onSubmit).toHaveBeenCalledWith({ name: "PostgreSQL", proficiency: 4, years: null, last_used_ym: null });
  });
});

const version = (over: Partial<DocumentVersion>): DocumentVersion => ({
  id: "v",
  version_no: 1,
  filename: "cv.pdf",
  media_type: "application/pdf",
  size_bytes: 1000,
  sha256: "x",
  scan_status: "clean",
  scanned: true,
  text_status: "done",
  text_chars: 500,
  text_error: null,
  created_at: "2026-01-01T00:00:00Z",
  ...over,
});

describe("DocumentStatus", () => {
  it("shows the security check before anything else", () => {
    const { rerender } = render(<DocumentStatus version={version({ scan_status: "pending", text_status: "pending" })} />);
    expect(screen.getByText("Checking the file…")).toBeInTheDocument();
    rerender(<DocumentStatus version={version({ scan_status: "infected", text_status: "not_applicable" })} />);
    expect(screen.getByText(/malware detected/)).toBeInTheDocument();
    rerender(<DocumentStatus version={version({ scanned: false })} />);
    expect(screen.getByText(/Not virus-scanned/)).toBeInTheDocument();
  });

  it("explains why no text was found", () => {
    render(<DocumentStatus version={version({ text_status: "failed", text_error: "encrypted" })} />);
    expect(screen.getByText(/password-protected/)).toBeInTheDocument();
    expect(textErrorLabel("something-new")).toBe("the text could not be read");
  });
});
