# ADR-0017: Gmail connection and outreach drafts

- Status: Accepted
- Date: 2026-12-08
- Phase: 6
- Refines: FR-07 in [01-prd](../01-prd.md), OutreachAgent in [03-agents §3.6](../03-agents.md),
  secrets and permissions in [06-security](../06-security.md)

## Context
Phase 6 lets you write to recruiters about a job you track: an email, a follow-up, or a
LinkedIn note or message. The hard rules are:

1. **Nothing is sent without your explicit approval of that exact message.**
2. **No LinkedIn automation**, ever: text to copy and a link to open, nothing more.
3. **An address is never presented as verified** unless something verified it. Nothing in
   CareerPilot verifies addresses today.
4. **OAuth tokens are secrets**: encrypted at rest, never logged, revoked on disconnect and
   on account deletion.

Two facts shape the design. First, `gmail.compose` is a restricted scope: Google allows it
only for test users until the app passes verification (risk R6). Many users will have no
Gmail connection. Second, this server has no Google client configured, so the real Gmail
calls cannot be exercised here.

## Decision

### Two modules
- **`mail`** owns the Gmail connection: the OAuth flow, the encrypted tokens, refresh,
  revocation and the two Gmail calls (create a draft, send a message). It knows nothing about
  jobs.
- **`outreach`** owns messages: templates, your edits, checks, and the hand-off to
  governance and `mail`. It reaches tracking, jobs, the builder and the profile only through
  ports.

### Connecting Gmail
- A separate authorization-code flow with PKCE and a state cookie, like sign-in. It asks for
  `gmail.compose` only (drafts and sending, no reading), plus `openid email` so we can show
  which mailbox is connected. It uses `access_type=offline` and `prompt=consent`.
- The callback refuses the connection if Google did not grant `gmail.compose`.
- Enabled only when the Google client and an encryption key are configured. Otherwise the
  settings page says "not set up" and outreach still works without it (below).

### Tokens: envelope encryption
- Each connection gets a random 256-bit data key. The tokens (JSON) are encrypted with
  AES-256-GCM under that key, and the data key is wrapped with AES-256-GCM under a master key
  from `CP_TOKEN_KEYS` (`id:base64`, comma separated, first is current). Both encryptions bind
  the user id and provider as associated data, so a ciphertext copied to another row fails to
  decrypt.
- `token_key_id` names the master key, so keys can be rotated.
- Tokens never leave `mail.infrastructure`: not in API responses, logs, audit data or the
  export.
- An expired access token is refreshed. A refused refresh (`invalid_grant`) marks the
  connection `expired`, and you reconnect.
- Disconnecting, and deleting your account, revoke the token at Google (best effort, logged
  on failure) and then delete the row.

### Messages
- Channels: `email`, `follow_up` (an email after you applied), `linkedin_note` and
  `linkedin_message`.
- **Templates, not a model.** English and French, filled from your profile, the job and the
  application (title, company, date you applied). Missing facts are left out, never invented.
  You edit freely.
- **Recipients** are an address you type or one found in the job posting (a `mailto:` apply
  link or an address in the description). Each carries its source, and the interface says
  "Found in the job posting" or "Entered by you", and "not verified". Addresses are never
  guessed from name patterns.
- **LinkedIn:** copy the text, open the profile link you entered (`linkedin.com/in/...`
  only). Nothing is automated.
- **Without Gmail**, every email can be copied, opened as a `mailto:` link, or downloaded as
  a `.eml` file with the approved CV and letter attached. You can then mark it "sent
  yourself".

### Checks (before any approval is requested)
- Errors block: a missing or malformed recipient, a line break in a header, an empty
  subject or body, over the channel's length limit (LinkedIn note: 300 characters).
- Warnings are shown and do not block: a LinkedIn note over 200 characters (the free-account
  limit), links, emails or phone numbers that are not in your profile or the posting, and
  the recipient being unverified.

### Sending through governance
- **Create a Gmail draft** is `email.create_draft` (draft level). By default it is allowed
  once Gmail is connected; you may set it to "ask each time".
- **Send** is `email.send` (send level). It **always** asks: governance refuses `allow` for
  send-level actions.
- The approval payload is the exact message: from, to, subject, body, and each attachment's
  file name and SHA-256. The message is locked while it waits.
- When you approve, a worker job runs `execute_approved` (at most once). The executor
  rebuilds the email from the payload. It refuses if an attachment no longer matches its
  hash, or if the connected mailbox is not the one named in `from`. It then calls Gmail.
- Rejecting, or cancelling, unlocks the message. An expired approval also unlocks it.
- Cap: 20 sends per user per 24 hours (governance `CAP_EXCEEDED`).
- Every step is audited.

## Consequences
- The real Gmail calls (OAuth exchange, refresh, revoke, drafts, send) are tested against a
  fake HTTP transport only, until someone runs them with a Google client and a test user.
- Outreach is useful without Gmail, which matters while the scope is unverified.
- No model writes messages. They read as templates until you edit them.
- **Deviation:** the roadmap's "generic recruiting email from the company site" is limited
  to addresses in the job posting. Reading company websites for addresses is people
  intelligence (Phase 8, after legal review).
- **Deviation:** no `contacts` table yet. The recipient lives on the message; contacts come
  with Phase 8.
