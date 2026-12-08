# Phase 6 report: Gmail connection and outreach drafts

- Date: 2026-12-08
- Branch: `phase-6/gmail-outreach`
- Decision record: [ADR-0017](../adr/0017-gmail-and-outreach-drafts.md)

## What was built

### Backend module `mail`
- **Gmail OAuth** (Google "testing" mode) with PKCE and a short-lived state cookie. It asks
  for `openid email gmail.compose` only. If the consent comes back without `gmail.compose`,
  the connection is refused and the token is revoked. If Google returns no refresh token, the
  connection is refused too.
- **Encrypted tokens.** Tokens are sealed with AES-256-GCM under a per-connection data key.
  That key is wrapped by a master key from `CP_TOKEN_KEYS`, which supports several key ids
  for rotation. The user id and provider are bound as associated data, so a ciphertext copied
  to another row cannot be opened. Tokens never appear in API responses, logs, audit data or
  the export.
- **Refresh and expiry.** The access token is refreshed when it is near expiry. A 401 is
  retried once after a refresh. `invalid_grant` marks the connection *expired* and asks the
  user to reconnect.
- **Disconnect** revokes the token at Google (best effort) and deletes the row. Account
  deletion does the same.
- Without a Google client or `CP_TOKEN_KEYS`, the server reports Gmail as "not configured".
  Everything else still works.

### Backend module `outreach`
- **Channels:** email, follow-up, LinkedIn connection note (300 characters, with a warning
  over 200) and LinkedIn message (8000). Templates exist in English and French and use no AI.
  They use your profile, the job and the application dates.
- **Recipients are never guessed.** Addresses come from the posting (a `mailto` link or an
  address in the text; no-reply addresses are skipped) or are typed by you. The server
  records which of the two it was. Every address is shown as **not verified**, with a warning
  that says where it came from.
- **Checks before any action:**
  - errors block: empty body, too long, invalid recipient, missing subject, header
    injection, documents not ready;
  - warnings are shown: unverified recipient, note over 200 characters, contact details in
    the text that are not in your profile.
- **Gmail actions go through governance:**
  - `email.create_draft` is allowed by default once Gmail is connected, and you can set it to
    "ask".
  - `email.send` **always** needs your approval of the exact email: sender, recipient,
    subject, body, and each attachment by SHA-256. It can never be set to "allow".
  - While the request waits, the message is locked. Approving queues the send. Before
    calling Gmail, the worker checks that the mailbox and the attachments are unchanged.
    Rejecting or withdrawing unlocks the message.
  - Sends are capped at 20 per 24 hours.
- **LinkedIn is copy-only.** You copy the text and open the profile yourself. Nothing is
  automated on LinkedIn.
- **Without Gmail:** you can copy the text, open it in your mail app (`mailto`), download an
  `.eml` file (marked `X-Unsent`, with the PDFs attached), and record "I sent it myself".

### Web
- A **"Reach out"** panel on each application: new message, editor with a character count,
  issues, and actions. "Send with Gmail…" asks for confirmation, then shows the approval
  card for the exact email in place.
- Approval cards show an email as an email: From, To ("not verified"), Subject, Attached and
  the body. The raw payload is under "Exact data".
- A **Gmail card** in Settings → Integrations: connect, disconnect, reconnect, and error
  messages from the OAuth return.

### Data
Migration `0013` adds `mail_connections` and `outreach_messages`. Both tables have row-level
security, and the export and deletion data map covers them.

## Verification

| Check | Result |
|---|---|
| Backend tests (real Postgres, Tectonic) | **646 passed** (67 new: 52 unit, 13 integration, 2 isolation) |
| ruff, ruff format, mypy (`src`) | clean |
| import-linter | 24 contracts kept (4 new) |
| Web tests | **84 passed** (9 new) |
| Web typecheck, lint, production build | pass |
| Browser check (dev, without Gmail) | new message, "no address in the posting" note, editor, issues, copy, `mailto`, `.eml` download (checked as `message/rfc822` with 2 PDFs), "I sent it myself", Gmail card |

The tests cover the following:
- encryption round trip, a ciphertext moved to another row, and key rotation;
- the OAuth state check and the missing-scope refusal;
- refresh, `invalid_grant` and the 401 retry;
- the approval hash covering attachments;
- a single execution, and execution refused when the mailbox or an attachment changed;
- the send cap, locking, and cancelling;
- isolation between users;
- MIME header injection.

## Not verified
- **Real Google calls.** OAuth, Gmail drafts and sends were tested only against an
  in-memory fake and a mocked HTTP transport. This server has no Google client.
- **The Gmail flow in the browser** (connect, then draft, approve and send), for the same
  reason.
- **End-to-end browser tests.** Playwright is still not installed (you skipped it in
  Phase 5).

## Deviations from the plan
- No addresses are read from company websites. That belongs with the research agent in
  Phase 8.
- No `contacts` table yet. The recipient is stored on the message.
- The table is named `mail_connections` instead of `integrations`.
- Drafts come from templates, not an LLM. No Anthropic key is configured yet.

## What I need from you to try real Gmail
1. In the Google Cloud console, create an OAuth client (type "Web application"). Add the
   redirect URI `http://localhost:3000/api/v1/integrations/gmail/callback`.
2. Enable the Gmail API. Keep the consent screen in **Testing** and add your own address as a
   test user.
3. In `apps/api/.env`, set `CP_GOOGLE_CLIENT_ID`, `CP_GOOGLE_CLIENT_SECRET` and
   `CP_TOKEN_KEYS`. Generate the key with the command in `.env.example`.

Do this yourself; never paste these values in chat.
