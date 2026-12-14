# Security

This describes what the code does today and what it does not. It is not a compliance statement. No audit, penetration test or certification has been done.

## Reporting a problem
Email the address your organization designates for security reports (set one before launch). Do not open public issues for vulnerabilities.

## What the code enforces
- **Tenant isolation.** Every table carries `tenant_id`; every repository function takes it as its first argument after the session, and a test fails if one does not. Tests prove tenant A cannot read tenant B's runs, items, feedback, config or audit log, or revoke its keys. Lookup by another tenant's id returns 404.
- **Authentication.** API keys (`tt_<prefix>_<secret>`) are shown once and only a SHA-256 hash is stored; comparison is constant-time. OIDC tokens are verified against the provider's JWKS (issuer, audience, expiry required), asymmetric algorithms only; `none` and HMAC algorithms are rejected at start-up and per token. The tenant comes from a token claim and an unknown organization gets 403.
- **Roles.** `admin` and `member`. Config writes, audit log, kill switch, API keys and billing are admin only.
- **Production refuses unsafe settings.** With `ENV=production` the app will not start with auth off, an SQLite database, billing enforcement off, or missing OIDC settings.
- **Secrets.** Read from environment variables only (Secret Manager in the Terraform). Live Stripe keys are refused unless `STRIPE_ALLOW_LIVE=1`. Keys and tokens are not logged. The Terraform creates secret containers only, so no secret value lands in state.
- **Webhooks.** Stripe signatures are verified (HMAC-SHA256, 5-minute tolerance) before the body is parsed; events are idempotent and out-of-order events are ignored. Outbound Slack webhooks are limited to https on known hosts to prevent server-side request forgery.
- **Model safety.** Model output is never trusted: every claim passes the verifier or the item falls back to verified data points. Per-run item and token caps bound cost. Global and per-tenant kill switches stop all output.
- **Transport and browser.** Security headers and a strict Content-Security-Policy (no inline scripts), `Cache-Control: no-store` on `/api`, request IDs, rate limiting (stricter on `/api/run`, plus a per-IP bucket against key guessing), API docs disabled in production.
- **Supply chain.** Dependencies pinned in `constraints.txt`, Dependabot for pip, Docker, Actions and Terraform, non-root container.

## Known limits
- Rate limits are per instance. Use Cloud Armor for a global limit.
- A tenant's Slack webhook URL is stored in the database unencrypted (it is a credential). Restrict database access; consider envelope encryption before storing more sensitive delivery settings.
- The dashboard keeps a pasted credential in `sessionStorage` for the tab. There is no hosted login page, session cookie or CSRF surface yet.
- Customer data is processed in this deployment's database and sent to Vertex AI only when `WRITER=gemini`. Data location, retention and deletion tooling are not built. A customer-deletion command is not implemented.
- No SSO group sync, no per-user audit of reads, no IP allow-listing.
- Stripe, Gemini, Cloud SQL and Terraform paths have not been exercised against live services in development.
