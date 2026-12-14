# Architecture

```
            browser / API client / scheduler
                       |
                Cloud Run service  ──────────────  Cloud Run jobs (migrate, weekly run)
   middleware: request id, rate limit, security headers, JSON logs
   auth (API key | OIDC)  →  Principal(tenant, role)
                       |
        service.execute_run:  kill switch → entitlement → tenant config → pipeline → persist → audit
                       |
 pipeline: gates → insights (deterministic) → playbooks → writer (template | Gemini) → verifier → fallback
                       |
   Cloud SQL Postgres (tenants, users, api_keys, runs, items, insights, feedback, audit_log,
                       tenant_config, subscriptions, stripe_events)
   Secret Manager (database url, Stripe keys)     Stripe (checkout + webhooks)     Vertex AI (optional)
```

## Principles
1. **Verifier first.** The model only phrases records the code computed. A draft that fails verification is replaced by verified data points. Nothing unverified is delivered.
2. **Tenant isolation by construction.** Repository functions require `tenant_id`; auth derives it from the credential, never from a request body.
3. **Config is data.** Thresholds and playbook overrides are per tenant, validated against bounds, and stored as append-only versions. Runs record the config version and the playbook version carries `+t<version>`.
4. **Everything is stamped and audited.** Run id, snapshot id, playbook version, writer, model, config version; audit rows for runs, denials, config changes, key issue/revoke, kill switch, checkout.
5. **Cost is capped.** Items per run and tokens per run (worst case charged before each model call, reconciled with usage).

## Data model (summary)
`tenants` own everything. `runs` hold the full result JSON plus markdown; `items` and `insights` are queryable copies. `feedback` is unique per (item, user): used / wrong / already_knew with a note. `tenant_config` rows are never updated. `subscriptions` mirror Stripe state; `stripe_events` gives webhook idempotency.

## Billing flow
Admin → `POST /api/billing/checkout` (seats) → Stripe Checkout (price id from env) → Stripe webhooks → `subscriptions`. Runs are allowed while `trialing`/`active`, and for `BILLING_GRACE_DAYS` after the first failed payment.

## Phase-1 boundaries
One data source per deployment; per-instance rate limits; no hosted login page; delivery is a Slack/email interface with an HTTP Slack sender and an injected email sender (no mail provider chosen); seat counts recorded, not enforced.
