# ADR-0008: Sign in with Google without email-based account linking
**Status:** Accepted · **Date:** 2026-12-07

## Context
Google sign-in lowers the barrier to entry, and is required before Gmail integration (Phase 5). The usual pitfalls are account takeover through email-based linking, login CSRF, code interception, token replay, and open redirects through the return URL.

## Decision
- OpenID Connect authorization code flow with PKCE (S256), `state` and `nonce`, run server-side by the API. The browser reaches the API through the web BFF, so the redirect URI is on the web origin (`/api/v1/auth/google/callback`).
- The ID token is verified even though it comes directly from Google's token endpoint: signature against Google's published keys (cached for an hour, refreshed on an unknown key id at most once a minute), issuer, audience, `azp`, expiry with 60 s leeway, and nonce. Implemented with PyJWT and httpx behind the `OidcProvider` port, so the flow is tested end to end with a fake provider, and the verifier against locally signed tokens.
- Users are matched by the provider's `sub`, never by email. On first sign-in an account is created only when no account uses the email. A collision is refused (`ACCOUNT_EXISTS`), and nothing is linked.
- Unverified provider emails are refused.
- Flow state lives in a `__Host-` cookie (httpOnly, Secure, SameSite=Lax, 10 minutes), deleted on use. The `state` comparison binds the callback to the browser that started it.
- The return path is restricted to same-site absolute paths, by the same rule on both API and web.
- Re-authentication through Google is a fresh round trip that must return the identity already linked to the current user. If Google returns `auth_time`, it must be under 5 minutes old.
- Disabled unless both `CP_GOOGLE_CLIENT_ID` and `CP_GOOGLE_CLIENT_SECRET` are set.

## Alternatives
- **Link to an existing account when the Google email matches.** Rejected: whoever controls the email at Google (an expired domain, a recycled workspace account) would get the CareerPilot account and its stored integrations.
- **Authlib.** Viable, but the flow is short and its Starlette integration wants a session middleware. A small, fully tested adapter keeps the dependency surface and the session model ours.
- **Flow state in a database table.** Gives server-side single use. The `__Host-` cookie already cannot be planted by a subdomain, and the authorization code is single use at Google. Revisit if we add providers without PKCE.

## Consequences
- A person who registered with a password cannot use Google until account linking from settings exists (re-auth first, then link). This is an explicit follow-up.
- Google-only accounts have no password. Their re-auth is only as strong as their Google session, because Google does not reliably honour `max_age` or return `auth_time`. Adding a password, and later TOTP, are the remedies; see 06-security §2.
- Session cookies (`cp_session`, `cp_csrf`) do not use the `__Host-` prefix yet. Switching is a small change on API and web, planned with the production deployment work.
