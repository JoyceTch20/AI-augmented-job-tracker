# ADR-0010: Uploaded documents on a local volume, scanned and parsed in isolation
**Status:** Accepted · **Date:** 2026-12-07

## Context
Users upload CVs, certificates and proofs. These are untrusted files. They are personal data, and they are parsed by libraries with a history of memory and CPU blow-ups. The architecture assumed S3-compatible storage (MinIO locally) and signed download URLs.

## Decision
- **Storage port, filesystem adapter.**
  - Files live under `CP_STORAGE_DIR`: a Docker volume shared by the api and the worker.
  - Keys are built from ids only (`users/{user}/documents/{doc}/{version}/{part}`). They are validated again in the adapter so a key can never leave the root.
  - Writes are atomic (temporary file, then rename), with mode 0600.
  - An S3 adapter can replace it behind the same port when we run more than one host.
- **Acceptance by content.**
  - The type is sniffed from magic bytes, never taken from the name or the browser.
  - Allowed types depend on the document kind: a CV is PDF, DOCX or TEX; a certificate is PDF or an image.
  - Limits: 10 MB per file, 200 MB per user.
  - DOCX archives are checked before anything opens them: entry count, total size, compression ratio, and paths.
  - Display names are sanitised.
- **Nothing is usable before a clean scan.**
  - ClamAV (`clamd` INSTREAM over the internal network) runs in the worker.
  - Download and text are refused while a version is `pending`, and forever when it is `infected` or `failed`. Infected bytes are deleted at once; the row stays as a visible record.
  - A scanner that cannot be reached is retried for about 1.5 hours (the file stays `pending`), then the version is marked `failed`. It is never let through.
  - Without ClamAV the dev build uses a no-op scanner, labelled `none`, and the UI says "not virus-scanned". Production refuses to start without `CP_CLAMAV_HOST`.
- **Downloads go through the API**, not signed URLs.
  - The response is an attachment with `nosniff`, `Content-Security-Policy: sandbox` and `no-store`, so the browser never renders an uploaded file in our origin.
  - The BFF forwards it.
- **Text extraction runs in a child process** (`extract_child`).
  - The child sets its own CPU limit (and an address-space limit, enforced on Linux) before reading input. The parent adds a wall-clock timeout.
  - They exchange only bytes and JSON.
  - Failures have user-facing reasons: `encrypted`, `no_text`, `unreadable`, `timeout`.
  - LaTeX comments are dropped before conversion, because they often hold private notes.

## Alternatives
- **MinIO now.** Another service to run and secure, with no benefit on a single host. The port keeps the move cheap.
- **Signed URLs.** They need a separate origin or bucket to be safe against stored XSS. Streaming through the API with sandbox headers is simpler at this scale.
- **Parsing in the worker process.** One malicious PDF could exhaust the worker's memory or hang all jobs.

## Consequences
- Back up the documents volume with the database. Deleting a user must delete their storage prefix (Phase 9 retention work).
- Not verified here: the Compose ClamAV service (Docker was not available). The address-space limit is not enforced on macOS; the CPU limit and timeout are, and are tested.
- The quota check is not serialised: two simultaneous uploads can together pass 200 MB by at most one file. Acceptable for now.
