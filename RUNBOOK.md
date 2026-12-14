# Runbook

## Stop everything now
- One customer: `POST /api/admin/kill-switch {"enabled": true}` with that customer's admin key. Takes effect on the next run, no deploy.
- Everyone: `gcloud run services update talktrack --update-env-vars KILL_SWITCH=1` and the same for the `talktrack-weekly` job. Runs return `status: disabled` and are audited.
- Pause the schedule: `gcloud scheduler jobs pause talktrack-weekly --location REGION`.

## Health
- `GET /healthz` liveness. `GET /readyz` checks the database (503 when it is down).
- Every response carries `X-Request-ID`; the same id is in the JSON logs and the audit log. Ask the customer for it.
- Logs are JSON on stdout (Cloud Logging). Useful filters: `jsonPayload.status>=500`, `jsonPayload.request_id="..."`.

## Common situations
| Symptom | Likely cause | Action |
|---|---|---|
| Run returns 402 | Subscription inactive or grace over | `GET /api/billing` as admin; check Stripe; webhook delivery log |
| Run `blocked` | Quality gate failed (stale or broken data) | Read `gates` in the run; fix the data; this is the system working |
| Many items fall back | Model drifted or caps hit | Compare `stats` and `cost.capped_items` across runs; switch `WRITER=template`; raise caps only deliberately |
| 429 responses | Rate limit | Per-instance limit; check for a runaway client by `request_id` |
| Customer cannot sign in | Org id not mapped to a tenant, or token role claim | Check `external_org_id` on the tenant; decode the token claims |
| Webhook 400s | Wrong signing secret or clock skew | Compare `STRIPE_WEBHOOK_SECRET` with the endpoint's secret in Stripe |
| `/readyz` 503 | Cloud SQL unreachable or out of connections | Check instance status, connector permissions, `cloudsql.client` role |

## Deploy and migrate
1. Build and push the image, set `image` in tfvars.
2. `gcloud run jobs execute talktrack-migrate --region REGION --wait` before shipping code that changes models.
3. `terraform apply`, then watch `/readyz` and error logs.
4. Roll back by redeploying the previous image tag. Migrations are forward-only in practice: write the next one so the previous code still works.

## Backups
Cloud SQL automated backups and point-in-time recovery are on. Practice a restore into a scratch instance before launch and write down the time it took.

## Rotating secrets
Add a new version to the secret in Secret Manager, redeploy (revisions read `latest` at start). Rotate Stripe keys in the Stripe dashboard first. Revoke a customer API key with `DELETE /api/admin/api-keys/{id}`.

## Incident notes
Record: time, request ids, tenants affected, what the audit log shows, and the fix. Do not paste customer data or credentials into tickets.
