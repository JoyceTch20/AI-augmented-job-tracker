import { Badge } from "@/components/ui/card";
import type { DocumentVersion } from "@/lib/api/documents";

const TEXT_ERRORS: Record<string, string> = {
  encrypted: "the PDF is password-protected",
  no_text: "no text found — is it a scanned image?",
  unreadable: "the file could not be read",
  timeout: "reading took too long",
  unsupported: "this format has no text to read",
};

export function textErrorLabel(reason: string | null): string {
  return (reason && TEXT_ERRORS[reason]) ?? "the text could not be read";
}

/** Security check first (nothing is usable before it), then text extraction. */
export function DocumentStatus({ version }: { version: DocumentVersion }) {
  switch (version.scan_status) {
    case "pending":
      return <Badge tone="info">Checking the file…</Badge>;
    case "infected":
      return <Badge tone="danger">Blocked: malware detected, the file was deleted</Badge>;
    case "failed":
      return <Badge tone="danger">Could not be checked: unavailable until uploaded again</Badge>;
  }
  return (
    <span className="flex flex-wrap gap-1">
      {version.scanned ? <Badge tone="ok">Checked</Badge> : <Badge tone="warn">Not virus-scanned (development)</Badge>}
      {version.text_status === "pending" && <Badge tone="info">Reading text…</Badge>}
      {version.text_status === "done" && <Badge tone="ok">Text ready</Badge>}
      {version.text_status === "failed" && <Badge tone="warn">No text: {textErrorLabel(version.text_error)}</Badge>}
    </span>
  );
}
