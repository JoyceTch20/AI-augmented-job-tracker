# 06 — Security & Permissions Specification

> Status: Draft · Target: OWASP ASVS 4/5 Level 2 · GDPR

## 1. Threat model (summary)
| Asset | Threats | Main controls |
|---|---|---|
| User professional data & documents | cross-tenant leak, breach, insider access | RLS + app scoping, encryption at rest, least-privilege DB roles, audit |
| OAuth tokens (Gmail, etc.) | theft → mailbox access | envelope encryption, minimal scopes, revocation, no tokens in logs |
| External actions (send/submit) | unauthorised or manipulated execution | central AuthorizationService, hash-bound approvals, single-use, audit |
| LLM pipeline | prompt injection from job posts/pages/emails | quarantined extraction, tool allowlists, schema validation, no tools on untrusted input |
| LaTeX/Playwright sandboxes | RCE, SSRF, file read | isolated containers, no network (LaTeX), egress allowlist (browser), no secrets |
| Accounts | credential stuffing, session hijack | argon2id, rate limits, lockout, httpOnly cookies, CSRF, optional TOTP |
| Uploads | malware, zip bombs, parser exploits | type sniffing, size limits, ClamAV, parsing in worker sandbox |
| Third parties (recruiters, contacts) | unlawful processing | per-user data, provenance, retention, legal review before P2 |

## 2. Authentication
Status markers: ✅ built and tested (Phase 0) · ⏳ planned.

- ✅ Email + password: argon2id, 12–1024 characters, timing-equalised for unknown emails. ⏳ HIBP k-anonymity check for breached passwords; ⏳ email verification and password reset (need the mail adapter).
- ✅ Sign in with Google: OpenID Connect authorization code flow with PKCE (S256), `state` and `nonce` ([ADR-0008](adr/0008-sign-in-with-google.md)). The ID token is fully verified (Google's signing keys, issuer, audience, `azp`, expiry, nonce) with PyJWT. Enabled only when `CP_GOOGLE_CLIENT_ID` and `CP_GOOGLE_CLIENT_SECRET` are set.
  - Flow state (state, nonce, PKCE verifier, intent, return path) lives in a `__Host-cp_oauth` cookie: httpOnly, Secure, SameSite=Lax, 10 minutes, single use.
  - **No account linking by email.** A Google identity whose email belongs to an existing account is refused (`ACCOUNT_EXISTS`); otherwise whoever controls that Google account could take over the CareerPilot account. Linking from settings while signed in is ⏳.
  - Unverified Google emails are refused. The return path is restricted to same-site paths (no open redirect).
- ✅ Opaque session token in an httpOnly/Secure/SameSite=Lax cookie; only its SHA-256 is stored. 14-day sliding expiry, 30-day absolute; a new session on every login.
- ✅ CSRF: synchronizer token. A second random token per session (hash stored server-side) is readable by the web app and must come back in `X-CSRF-Token` on unsafe methods.
- ✅ Brute force:
  - An email is locked for 15 minutes after 5 failed logins. This applies to every submitted email, existing or not, so a lockout reveals nothing about which accounts exist.
  - Per-IP limits: 20 logins per 5 minutes, 10 registrations per hour. Counters are in Postgres with hashed keys.
- ✅ Client IP: uvicorn trusts `X-Forwarded-For` only from the internal network (the web BFF), reading the chain right to left. The edge proxy in production must **append** the client address; without one, the header is client-controlled.
- ✅ Re-authentication: password, or a fresh Google round trip that must return the linked identity. It is required to set a permission to "allow" and to sign out all other sessions, and is valid for 10 minutes.
  - Caveat: Google does not reliably return `auth_time`. Without it, Google re-auth proves control of the user's Google session, not a fresh password entry. When `auth_time` is present, it must be under 5 minutes old.
  - ⏳ Also for account deletion and email change, when those are built.
- ✅ Session list and revoke (one, or all others) for the user.
- ⏳ Optional TOTP 2FA (P2).

## 3. Authorization

### 3.1 Roles (RBAC, intentionally small)
`user` (default) and `admin` (operations; **no access to user content** unless a break-glass procedure is used, which is audited and time-limited). Ownership checks cover everything else.

### 3.2 Tenant isolation (defence in depth) [ADR-0007]
1. Repository layer: every query is built from a `UserScope(user_id)` object. Repositories have no "unscoped" methods except in the explicitly named `global_*` repositories (job postings, skills, companies).
2. Postgres RLS: the app connects as role `app_user` (no BYPASSRLS). Each transaction runs `SET LOCAL app.user_id = '<uuid>'`. Policies on all user-owned tables. Workers set it per task.
3. Object storage keys prefixed `u/<user_id>/…`; downloads only via short-lived signed URLs generated after an ownership check.
4. Tests: an automated **cross-tenant test suite** creates two users and asserts that every endpoint returns 404 for the other user's ids.

### 3.3 Action permissions: the central AuthorizationService
Every external side effect goes through:

```python
class AuthorizationService:
    async def authorize(self, ctx: AgentContext, action: Action, payload: BaseModel) -> Decision: ...
    async def execute_approved(self, approval_id: UUID, executor: Callable) -> ExecutionResult: ...
```

**Permission levels:** `read` < `draft` < `write` < `send`.

| Action | Level | Default mode | Can user set `allow` (no per-action approval)? |
|---|---|---|---|
| `job_source.read` | read | allow | yes |
| `gmail.read_job_alerts` (P2) | read | ask once (OAuth consent) | yes |
| `document.generate` | write (internal) | allow | yes |
| `email.create_draft` | draft | allow after integration connected | yes |
| `email.send` | send | **ask each time** | **no** |
| `application.submit` | send | **ask each time** | **no** |
| `linkedin.*` automation | — | **deny (not implemented)** | no |
| `people.search` (P2) | read | ask each time | yes, with daily cap |
| `contact_email.verify` (P2) | read (3rd-party) | ask each time | yes |

Decision algorithm (deterministic, unit-tested exhaustively):
```mermaid
flowchart TD
  A[authorize action, payload] --> B{action known and implemented?}
  B -- no --> D1[Deny]
  B -- yes --> C{integration connected with required scope?}
  C -- no --> D2[Deny: INTEGRATION_REQUIRED]
  C -- yes --> E{effective user mode}
  E -- deny --> D3[Deny: POLICY_DENY]
  E -- "allow or ask" --> F{rate and budget caps ok?}
  F -- no --> D4[Deny: CAP_EXCEEDED]
  F -- yes --> H{quality gates passed?}
  H -- no --> D5[Deny: GATE_FAILED]
  H -- "yes, mode ask (always for send level)" --> G[Create ApprovalRequest<br/>payload + sha256 + preview<br/>→ RequireApproval]
  H -- "yes, mode allow" --> I[Allow → execute → audit]
```
Caps and gates are checked before an approval is requested, so the user is never asked to approve an action that would then be refused. Implemented in `governance/domain/authorization.py`.
**Approval execution guarantees:** approved by the owning user in an authenticated session; `payload_sha256` echoed by the client equals stored hash; executor recomputes hash over the exact payload it will send; single use (`status` transition `approved → executed` in the same transaction as the idempotency key); expiry (24 h default); audit entry with approval id.

## 4. Secrets & credentials
- No secrets in code or Git: `.env` git-ignored, `gitleaks` in pre-commit and CI.
- App secrets from environment / Docker secrets (MVP) → cloud secret manager (prod).
- **OAuth tokens**: envelope encryption. A per-row data key (AES-256-GCM) is wrapped by a master key from `SecretVaultPort` (MVP: key from env via `cryptography`; prod: KMS). `token_key_id` supports rotation.
- We **do not store passwords for third-party job sites** (see ADR-0006).
- Token revocation: on disconnect or account deletion, call the provider revocation endpoint, then delete ciphertext.
- Minimal OAuth scopes. Gmail: `gmail.compose` (drafts + send) only when outreach is enabled; `gmail.readonly` only if alert ingestion is enabled (P2). Note: both are restricted scopes (Google verification + CASA for public launch).

**As built in Phase 6** ([ADR-0017](adr/0017-gmail-and-outreach-drafts.md)): Gmail tokens use AES-256-GCM envelope encryption with a per-connection data key wrapped by a master key from `CP_TOKEN_KEYS` (rotation by key id). User id and provider are associated data, so a ciphertext moved to another row fails. Only `gmail.compose` is requested (plus `openid email`); a consent without it is refused and revoked. Tokens never appear in responses, logs, audit data or the export; disconnecting and deleting the account revoke them at Google. `email.create_draft` and `email.send` are now implemented; `email.send` is capped at 20 per day and can never be set to "allow". The approved payload binds attachments by SHA-256 and the sending mailbox; execution refuses if either changed.

## 5. LLM & prompt-injection defences
1. **Trust labelling:** all external text (job descriptions, web pages, emails, uploaded docs) is wrapped as `UntrustedText` and can only be passed to `LLMPort.extract(schema=…, tools=None)`.
2. **Quarantined extraction:** these calls have **no tools** and a strict output schema. Output is validated by Pydantic plus value constraints (URLs must match the source domain, emails must match regex, enums only).
3. **Privileged calls** (writing CVs/letters) receive only validated, structured data (plus the user's own facts) and still have no external-action tools. External actions are never decided by an LLM: they're orchestrator steps gated by AuthorizationService.
4. **Tool allowlists per agent** enforced by a wrapper that raises on any non-allowlisted tool, independent of the prompt.
5. **Injection scanning** (`scan_untrusted_text`) flags suspicious content for UI display and logging. It's heuristic, not relied on for safety.
6. **Output filters:** generated text is checked for URLs/emails/phone numbers not present in the knowledge base or posting.
7. **As built (Phase 1, CV extraction; ADR-0011):** the CV goes in a delimited block with an instruction to treat it as data; the call has no tools and a JSON-schema output; every item must quote the CV verbatim and items whose quote is not in the text, or whose fields fail validation, are dropped; survivors are suggestions the user accepts or rejects. Consent is required (checked on request and again in the worker) and the per-user monthly budget is enforced from `llm_calls`.
8. **Data sent to LLM providers:** a provider with no training on API data, and a DPA. Prompt/response bodies are not stored by default (only metadata in `llm_calls`); debug capture is opt-in per user and time-limited.

## 6. File handling
As built in Phase 1 ([ADR-0010](adr/0010-document-storage-and-processing.md)):
- **Accepted types**, decided by content (magic bytes), never by name or browser:
  - CV: PDF, DOCX, TEX.
  - Certificate: PDF, PNG, JPEG.
  - Evidence and other: PDF, DOCX, PNG, JPEG.
  - ZIP LaTeX projects are not accepted yet (Phase 4).
- **Limits:** 10 MB per file, read with a bounded read; 200 MB per user. DOCX archives are checked before they are opened: at most 1000 entries, 50 MB uncompressed, ratio 100, no absolute or `..` paths.
- **ClamAV scan before any use.**
  - `pending`, `infected` and `failed` versions cannot be downloaded or parsed. Infected bytes are deleted at once.
  - An unreachable scanner is retried for about 1.5 hours, then the version is marked `failed`, never clean.
  - Production refuses to start without `CP_CLAMAV_HOST`. The dev fallback is labelled "not virus-scanned" in the UI.
- **Storage:**
  - Keys are built from ids only and validated again (no path can leave the root).
  - Files are written atomically with mode 0600.
  - Display names are sanitised: no path, no quotes or control characters.
- **Downloads** stream through the API as attachments with `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox; default-src 'none'` and `Cache-Control: private, no-store`. Baseline security headers never override a route's own.
- **Parsing** (pypdf, python-docx, pylatexenc) runs in a child process of the worker:
  - CPU limit (20 s), plus an address-space limit enforced on Linux (1 GB);
  - wall-clock timeout (30 s);
  - minimal environment.
  - PDFs are read up to 30 pages; encrypted PDFs are refused. LaTeX comments are dropped. Text is capped at 100 000 characters.
- LaTeX compile in `latex-sandbox`: Tectonic with no shell-escape, `--untrusted`, bundle pre-cached, **network disabled** (`network_mode: none`), read-only root FS, tmpfs workdir, 30 s CPU limit, 512 MB memory. Template rendering escapes all content (`\`, `{`, `}`, `$`, `&`, `#`, `^`, `_`, `~`, `%`) via a tested filter.
- Generated content rendered in the UI is sanitised (Markdown → safe HTML, no raw HTML).

## 6b. Outbound fetching of job sources (as built, Phase 2; ADR-0012)
- **Only what the user asked for:** boards they follow, through the ATS's public JSON API, and
  single pages they name. No crawling and no following of links found in pages.
- **Restricted sites** (LinkedIn, Indeed, Glassdoor, Welcome to the Jungle, APEC, Monster) are
  refused before any request; the user pastes the text instead.
- **robots.txt** is honoured for every page read (RFC 9309; unreachable or 5xx means refused).
  401, 403 and 429 answers stop the read.
- **SSRF:**
  - URL checks: http(s) only, no credentials, ports 80 and 443 only, no private names or IP
    literals.
  - Connect-time IP check in the HTTP backend, so DNS rebinding cannot reach internal
    addresses.
  - Redirects checked one by one (at most 3).
  - Size caps and short timeouts.
- **Identifiable user agent;** no proxies and no fingerprint spoofing.
- **Untrusted content:**
  - Descriptions become plain text on the server and are never rendered as HTML.
  - Only http(s) links reach the page, opening with `noopener noreferrer nofollow`.
- **Limits:**
  - 30 imports per hour per user;
  - one manual search per 10 minutes;
  - 50 boards per user, 500 jobs per board.
- **Isolation:**
  - Jobs tables have RLS, and sightings reference postings through a composite key including
    `user_id`.
  - The daily scheduler sees only user ids, through a security-definer function.

## 7. Web automation rules (P2)
- Domain allowlist per ATS; navigation outside it → stop.
- Hard stops: login forms, CAPTCHA/bot-protection markers, `robots.txt` disallow for the path, HTTP 403/429, unknown required fields.
- Respectful rate (1 action/s), identifiable user agent for connectors, no proxy rotation and no fingerprint spoofing.
- Browser sandbox: separate container, egress allowlist, no DB/secret access, ephemeral profile per session.

## 8. Audit logging
- Append-only `audit_log` (DB grants: INSERT/SELECT only; hash chain `prev_hash` for tamper evidence).
- Logged: auth events, permission/policy changes, integration connect/disconnect, approval created/decided/executed, every external action attempt (allowed/denied), data export/deletion, admin access.
- Users see their own audit trail in Settings → Privacy & activity.

## 9. Privacy & GDPR
- Records of processing; privacy policy; DPAs with LLM, email-verification and hosting providers; EU hosting by default.
- Data subject rights: export (JSON + original files), deletion, rectification (all editable).
- Third-party personal data (contacts, P2): legitimate-interest assessment, per-user scope, minimisation, retention, opt-out handling (suppression list).
- Logs: user ids hashed; no CV content, emails or tokens in logs (structlog redaction processor + tests).
- AI processing (Phase 1): explicit, versioned, withdrawable consent before any CV text is sent to the AI provider, and only on the user's click. Operators must check the provider's terms (no training on API data, DPA, retention) before production; the in-app notice states only what the app itself does.

## 10. Security engineering process
- CI: `ruff` security rules (bandit set), `pip-audit`, `pnpm audit`, `gitleaks`, Trivy image scan, CodeQL.
- Dependabot/Renovate.
- Cross-tenant and authorization test suites are **required checks**.
- Pre-launch: external pentest focused on tenant isolation, OAuth flows and approvals.
