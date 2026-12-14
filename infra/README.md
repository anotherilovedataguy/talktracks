# Terraform

Creates: required APIs, Cloud SQL Postgres 16 (backups and PITR on, SSL required, deletion protection), service accounts, Secret Manager **containers** (no values), and, when `deploy_workloads=true`, the Cloud Run service, `migrate` and `weekly` jobs and the Cloud Scheduler trigger.

Not validated: `terraform` was not available where this was written, so only HCL syntax was parsed. Run `terraform fmt -check`, `init`, `validate` and `plan` yourself (CI does too) and read the plan before any apply.

Two-step rollout: apply with `deploy_workloads=false`, create the DB user and add a version to every secret, then apply with `true`. See `docs/GO_LIVE_CHECKLIST.md`.

Least privilege: the app identity gets Cloud SQL client, access to its four secrets only, Vertex AI user only when `writer=gemini`, BigQuery job user and table-level viewer only when `data_source=bigquery`. The scheduler identity can only run the weekly job.
