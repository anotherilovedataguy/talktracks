# Go-live checklist

Items marked **Owner** need a person with the right account or authority. Nothing here is legal advice, and nothing in the code makes you compliant with any law or standard.

## 0. Before anything else
- [ ] **Owner:** confirm you may sell this. If it grew out of AutoZone work, read your employment and IP agreement and get written clearance. Do not use AutoZone data or code in the product.
- [ ] **Owner:** decide the pricing model (per TSM seat is built; price, currency, trial, annual vs monthly are yours).
- [ ] **Owner:** decide the data model per customer: they send you data (you host it) or you deploy into their cloud. Phase 1 supports one data source per deployment.

## 1. Cloud project
- [ ] **Owner:** create a GCP project and billing account; create a GCS bucket for Terraform state (versioned).
- [ ] Push the image to Artifact Registry (`docker build`, `docker push`).
- [ ] `terraform -chdir=infra init -backend-config="bucket=<bucket>"`, `plan`, `apply` with `deploy_workloads=false`. This creates APIs, Cloud SQL, service accounts and empty secrets.
- [ ] Create the DB user (password never in Terraform): `gcloud sql users create talktrack_app --instance talktrack-pg --password "$(openssl rand -base64 24)"` and keep the password only in the next step.
- [ ] Store the URL: `postgresql+psycopg://talktrack_app:PASSWORD@/talktrack?host=/cloudsql/<sql_connection_name output>` as a version of `talktrack-database-url`.

## 2. Authentication
- [ ] **Owner:** choose a provider with organizations/roles (Clerk, Auth0, WorkOS, Cognito, Entra). Create an API/audience and an organization per customer.
- [ ] Put issuer, audience and JWKS URL in tfvars. The token must carry an organization id claim (`OIDC_TENANT_CLAIM`, default `org_id`) and a role claim (`OIDC_ROLE_CLAIM`, default `role`; admin values: admin, org:admin, owner, org_admin).
- [ ] Create each tenant: `talktrack create-tenant --slug acme --name "Acme" --org-id <org id>`.
- [ ] Decide whether customers also get API keys (`talktrack create-api-key`).
- [ ] Phase 2: a hosted sign-in page (today the dashboard takes a pasted token or key).

## 3. Stripe (test mode first)
- [ ] **Owner:** create a Stripe account, verify the business, stay in **test mode**.
- [ ] Create a Product with a recurring per-seat Price. Store the price id in `talktrack-stripe-price-id-seat`.
- [ ] Store the test secret key in `talktrack-stripe-secret-key`.
- [ ] Add a webhook endpoint `https://<your domain>/api/billing/webhook` for: `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.payment_failed`. Store its signing secret in `talktrack-stripe-webhook-secret`.
- [ ] Run the migrate job, then `deploy_workloads=true`. Complete a test checkout with a Stripe test card; confirm `GET /api/billing` shows `active` and a run succeeds; cancel and confirm runs get 402.
- [ ] **Owner:** only then switch to live keys and set `stripe_allow_live=true`. Configure tax, invoices and the customer portal in Stripe as your advisers direct.

## 4. Domain and exposure
- [ ] **Owner:** register a domain; map it to Cloud Run (or a load balancer with Cloud Armor for a global rate limit). Set `app_base_url`.
- [ ] Set `public_access=true` only after auth is verified end to end. Confirm unauthenticated `/api/*` returns 401.

## 5. Model and data
- [ ] Run with `WRITER=template` on real data; read every item. Then Gemini in shadow mode; compare fallback rate. The Gemini adapter has not been run against a live endpoint in development.
- [ ] Pin the exact Gemini model version. Set `max_items_per_run` and `max_tokens_per_run` to values you will pay for.
- [ ] Keep `delivery_enabled=false` until the first customer approves their Slack/email settings.

## 6. Legal and trust (Owner, with qualified advisers)
- [ ] Terms of service, privacy policy, data processing terms with each customer, subprocessor list (Google Cloud, Stripe, your auth provider).
- [ ] Decide data retention and deletion promises; a customer-deletion tool is not built yet.
- [ ] Decide whether you need a security review, penetration test or certifications your buyers ask for.
- [ ] Security contact address in `SECURITY.md`.

## 7. Operate
- [ ] Practice a Cloud SQL restore. Set alerts on 5xx rate, `/readyz`, job failures and Stripe webhook failures.
- [ ] Walk through `RUNBOOK.md` with whoever is on call.
